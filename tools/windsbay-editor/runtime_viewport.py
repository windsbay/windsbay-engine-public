"""On-demand native D3D11 frames and projected editor handles."""

import base64
import copy
from dataclasses import dataclass, replace
import json
import math
from pathlib import Path
import queue
import struct
import subprocess
import tempfile
import threading
import tkinter as tk
import zlib

from project_model import EXTENSION, MANIFEST, SCENE, ProjectError, rooted_files
from services import launch, require_native_frame


_CAPTURE_TICK = 12
_CAPTURE_DRAIN_TICKS = 2
_CAPTURE_TIMEOUT_TICK = 24


@dataclass(frozen=True)
class ViewCamera:
    x: float = -4.25
    y: float = 4.35
    z: float = 5.2
    pitch: float = 0.41
    yaw: float = 2.62
    distance: float = 5.0

    def target(self):
        # Distance is horizontal. Orbit and dolly share the same 3D focus point.
        return (self.x + self.distance * math.sin(self.yaw),
                self.y - self.distance * math.tan(self.pitch),
                self.z + self.distance * math.cos(self.yaw))

    def orbit(self, radians):
        return replace(self, yaw=self.yaw + radians).aim_at(self.target())

    def zoom(self, steps):
        distance = min(45.0, max(1.0, self.distance * 0.82 ** steps))
        if distance == self.distance:
            return self
        return replace(self, distance=distance).aim_at(self.target())

    def aim_at(self, point):
        """Center a model while keeping the existing orbit radius and orientation."""
        x, y, z = point
        distance = self.distance
        return replace(
            self, x=x-distance*math.sin(self.yaw), y=y+distance*math.tan(self.pitch),
            z=z-distance*math.cos(self.yaw),
        )

    def project(self, point, size):
        x, y, z = (point[0] - self.x, point[1] - self.y, point[2] - self.z)
        si, co = math.sin(self.yaw), math.cos(self.yaw)
        sp, cp = math.sin(self.pitch), math.cos(self.pitch)
        horizontal = x * co - z * si
        front = x * si + z * co
        vertical = y * cp + front * sp
        depth = front * cp - y * sp
        if depth <= 0.05:
            return None
        width, height = size
        focal = width / (2 * math.tan(0.5))
        return width / 2 + focal * horizontal / depth, height / 2 - focal * vertical / depth

    def ground_point(self, x, y, size, height=0.64):
        width, frame_height = size
        if not (0 <= x < width and 0 <= y < frame_height):
            return None
        focal = width / (2 * math.tan(0.5))
        horizontal = (x - width / 2) / focal
        vertical = (frame_height / 2 - y) / focal
        si, co = math.sin(self.yaw), math.cos(self.yaw)
        sp, cp = math.sin(self.pitch), math.cos(self.pitch)
        dy = vertical * cp - sp
        if dy >= -0.01:
            return None
        depth = (height - self.y) / dy
        front = cp + vertical * sp
        return (self.x + depth * (front * si + horizontal * co), height,
                self.z + depth * (front * co - horizontal * si))


def frame_inputs_stamp(root, release, launcher):
    """Fast cache hint only; never block capture if inputs cannot be stamped."""
    from itertools import chain, islice

    def stamp(path):
        info = path.lstat()
        return (path, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino,
                info.st_mode, getattr(info, "st_file_attributes", 0))

    try:
        # Keep the 2D→3D switch bounded even in projects with very large asset libraries.
        assets = tuple(islice(chain(rooted_files(root / "program"), rooted_files(root / "resource")), 1025))
        if len(assets) > 1024:
            return None
        release, launcher = Path(release).absolute(), Path(launcher).absolute()
        fixed = [root / name for name in (MANIFEST, SCENE, "engine.ini")]
        if (root / EXTENSION).exists():
            fixed.append(root / EXTENSION)
        fixed.extend(release / name for name in ("engine.exe", "fmod.dll", "mimalloc.dll",
                                                "mimalloc-redirect.dll"))
        fixed.extend((launcher, Path(__file__).with_name("prepare_launch.ps1")))
        return tuple(stamp(path) for path in chain(fixed, assets))
    except (OSError, ProjectError):
        return None


def model_center(root, model_name):
    try:
        with (root / "resource/models" / f"{model_name}.gm").open("rb") as model:
            header = model.read(72)
    except OSError:
        return None
    if len(header) != 72 or struct.unpack_from("<I", header)[0] != 825110581:
        return None
    center = struct.unpack_from("<3f", header, 56)
    return center if all(math.isfinite(value) for value in center) else None


def object_center(root, item, centers=None):
    if centers is None:
        center = model_center(root, item.model)
    else:
        if item.model not in centers:
            centers[item.model] = model_center(root, item.model)
        center = centers[item.model]
    if center is None:
        return item.x, item.y, item.z
    x, y, z = center
    angle = math.radians(item.yaw)
    sine, cosine = math.sin(angle), math.cos(angle)
    scale = getattr(item, "scale", 1.0)
    return (item.x + scale * (x * cosine + z * sine), item.y + scale * y,
            item.z + scale * (z * cosine - x * sine))


class ViewProject:
    def __init__(self, project, camera, size):
        self.project = copy.copy(project)
        self.root = project.root
        self.camera = camera
        self.size = size

    def materialize(self, target):
        self.project.materialize(target)
        script = "wb_viewport_frame.c"
        path = target / "program" / script
        values = ", ".join(f"{n:.8f}" for n in
                           (self.camera.x, self.camera.y, self.camera.z, self.camera.pitch, self.camera.yaw))
        # D3D11 Finish writes the readback synchronously (blocking Map + local stream).
        # Leave two full ticks after requesting it without altering the captured frame.
        ready_exit_tick = _CAPTURE_TICK + _CAPTURE_DRAIN_TICKS
        with path.open("x", encoding="ascii", newline="\n") as file:
            file.write(f'''#include "editor_world.c"
int wbViewportTick;
int wbViewportEndTick;
void WBViewportDraw()
{{
    wbViewportTick++;
    if (wbViewportTick == {_CAPTURE_TICK})
    {{
        if (WindsBayCaptureFrame() != 0)
        {{
            wbViewportEndTick = {ready_exit_tick};
            Trace("WB_VIEWPORT_FRAME");
        }}
    }}
    if (wbViewportTick == wbViewportEndTick)
    {{
        Trace("WB_VIEWPORT_END ticks=" + wbViewportTick);
        ExitProgram();
    }}
}}
void Main()
{{
    wbViewportEndTick = {_CAPTURE_TIMEOUT_TICK};
    Trace("WB_VIEWPORT_START");
    if (EditorStart() == 0)
    {{
        Trace("WB_VIEWPORT_SCENE_FAILED");
        ExitProgram();
        return;
    }}
    if (WindsBaySetView({values}) == 0)
    {{
        Trace("WB_VIEWPORT_CAMERA_FAILED");
        ExitProgram();
        return;
    }}
    Trace("WB_VIEWPORT_READY");
    SetEventHandler("frame", "WBViewportDraw", 0);
}}
''')
        manifest_path = target / "windsbay.project.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        manifest["diagnosticEntry"] = script
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        config_path = target / "engine.ini"
        keys = {"screen_x": self.size[0], "screen_y": self.size[1], "full_screen": 0,
                "run_in_background": 1, "screenshot_format": "png", "max_fps": 60}
        config = config_path.read_text(encoding="utf-8-sig").splitlines()
        config = [line for line in config if line.partition("=")[0].strip().lower() not in keys]
        config_path.write_text("\n".join(f"{key} = {value}" for key, value in keys.items()) +
                               "\n" + "\n".join(config) + "\n", encoding="utf-8")


def native_frame_png(data, size):
    # The native capture writes packed RGB P6; translate losslessly for Tk's PNG decoder.
    header = f"P6\n{size[0]} {size[1]}\n255\n".encode("ascii")
    stride = 3 * size[0]
    if not data.startswith(header) or len(data) != len(header) + stride * size[1]:
        raise ProjectError("Некорректный RGB-кадр D3D11.")
    rgb = data[len(header):]
    scanlines = b"".join(b"\0" + rgb[offset:offset+stride]
                         for offset in range(0, len(rgb), stride))

    def chunk(tag, payload):
        return (struct.pack(">I", len(payload)) + tag + payload +
                struct.pack(">I", zlib.crc32(tag + payload)))

    ihdr = struct.pack(">IIBBBBB", *size, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
            chunk(b"IDAT", zlib.compress(scanlines, level=1)) + chunk(b"IEND", b""))


class PreviewFailure(ProjectError):
    """Stable stage for tests; a short explanation goes to the editor status."""

    labels = {"prepare": "подготовка", "startup": "запуск runtime", "scene": "загрузка сцены",
              "camera": "камера", "capture": "захват", "finish": "завершение", "renderer": "Direct3D 11"}

    def __init__(self, stage, detail):
        self.stage = stage
        message = " ".join(str(detail).split())
        if len(message) > 400:
            message = message[:397] + "…"
        super().__init__(f"Предпросмотр ({self.labels[stage]}): {message}")


def preview_log(profile):
    try:
        # Keep bounded diagnostics if a failed scene writes an unexpectedly long log.
        with (profile / "Logs/compile.log").open("rb") as file:
            length = file.seek(0, 2)
            file.seek(max(0, length - 64 * 1024))
            return file.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def log_has_marker(journal, marker):
    return any(line.rstrip().endswith(marker) for line in journal.splitlines())


def preview_stage(journal):
    # Later progress stays authoritative if the bounded log tail omits startup lines.
    if log_has_marker(journal, "WB_VIEWPORT_CAMERA_FAILED"):
        return "camera"
    if log_has_marker(journal, "WB_VIEWPORT_FRAME"):
        return "finish"
    if log_has_marker(journal, "WB_VIEWPORT_READY"):
        return "capture"
    if log_has_marker(journal, "WB_VIEWPORT_START") or log_has_marker(journal, "WB_VIEWPORT_SCENE_FAILED"):
        return "scene"
    return "startup"


def stop_preview(process):
    try:
        if process.poll() is None:
            process.terminate()
            process.wait(5)
    except (OSError, subprocess.SubprocessError):
        return " Процесс не подтвердил остановку."
    return ""


def render_frame(project, release, launcher, camera, size):
    # A locked Windows temp file must not replace the original diagnostic failure.
    with tempfile.TemporaryDirectory(prefix="wb-viewport-", dir=project.root.parent,
                                     ignore_cleanup_errors=True) as temp:
        try:
            process, details = launch(ViewProject(project, camera, size), release, launcher,
                                      Path(temp) / "runtime", True)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            detail = "Истекло время подготовки среды." if isinstance(error, subprocess.TimeoutExpired) else error
            raise PreviewFailure("prepare", detail) from error
        profile = Path(details["ProfileDirectory"])
        try:
            exit_code = process.wait(24)
        except subprocess.TimeoutExpired as error:
            journal = preview_log(profile)
            detail = "Среда не завершила операцию за 24 сек." + stop_preview(process)
            raise PreviewFailure(preview_stage(journal), detail) from error
        except (OSError, subprocess.SubprocessError) as error:
            detail = str(error) + stop_preview(process)
            raise PreviewFailure(preview_stage(preview_log(profile)), detail) from error

        journal = preview_log(profile)
        stage = preview_stage(journal)
        if exit_code:
            raise PreviewFailure(stage, f"Движок завершился с кодом {exit_code}.")
        if stage != "finish":
            scene_failure = next((line.split("WB_EDITOR_FAILED ", 1)[1] for line in reversed(journal.splitlines())
                                  if "WB_EDITOR_FAILED " in line), "")
            details = {"startup": "Нет подтверждения запуска сценария.",
                       "scene": "Движок не закончил загрузку сцены.",
                       "camera": "Движок отклонил позицию камеры.",
                       "capture": "Движок не принял запрос кадра."}
            raise PreviewFailure(stage, f"{details[stage]} {scene_failure}")
        end = f"WB_VIEWPORT_END ticks={_CAPTURE_TICK + _CAPTURE_DRAIN_TICKS}"
        if not log_has_marker(journal, end):
            raise PreviewFailure("finish", "Нет отметки штатного завершения захвата.")
        frames = list((profile / "Screenshots").glob("*.ppm"))
        if len(frames) != 1:
            raise PreviewFailure("capture", f"Ожидался один кадр RGB; получено: {len(frames)}.")
        try:
            evidence = require_native_frame(profile, "hardware")
        except (OSError, ValueError) as error:
            raise PreviewFailure("renderer", error) from error
        try:
            return native_frame_png(frames[0].read_bytes(), size), evidence
        except (OSError, ValueError) as error:
            raise PreviewFailure("capture", error) from error


class RuntimeViewport:
    def __init__(self, editor):
        self.editor = editor
        self.active = False
        self.busy = False
        self.camera = ViewCamera()
        self.image = None
        self.scene_key = None
        self.projected = None
        self.handles = {}
        self.orbit_x = None
        self.results = queue.SimpleQueue()
        self.generation = 0
        self.pending_zoom = 0
        self.last_frame_renderer = None
        self.frame_stamp = None

    def invalidate(self, reset=False):
        self.frame_stamp = None
        self.last_frame_renderer = None
        self.pending_zoom = 0
        self.generation += 1
        self.image = None
        self.scene_key = None
        self.projected = None
        self.handles = {}
        self.orbit_x = None
        if reset:
            self.active = False
            self.camera = ViewCamera()

    def key(self):
        project = self.editor.project
        return (self.generation, project.root, tuple(project.objects)) if project and project.editable else None

    def frame_dimensions(self):
        canvas = self.editor.canvas
        return (min(960, max(320, canvas.winfo_width() - 4)),
                min(600, max(200, canvas.winfo_height() - 4)))

    def toggle(self):
        if self.active:
            self.active = False
            self.pending_zoom = 0
            self.editor.draw()
            return
        self.activate()

    def activate(self, *, reuse=True):
        self.active = True
        editor = self.editor
        try:
            if (reuse and not self.busy and self.image is not None and self.scene_key == self.key()
                    and self.frame_camera == self.camera and self.frame_size == self.frame_dimensions()
                    and self.frame_stamp is not None and self.frame_stamp ==
                    frame_inputs_stamp(editor.current().root, editor.release, editor.launcher)):
                editor.status.set("Показан готовый кадр Direct3D 11.")
                editor.draw()
                return
            self.refresh()
        except Exception:
            self.active = False
            raise

    def wheel(self, event):
        if not self.active:
            return None
        delta = event.delta
        if delta:
            steps = (1 if delta > 0 else -1) * min(6, max(1, abs(delta) // 120))
            # Queue detents instead of starting another runtime during an active capture.
            self.pending_zoom = min(12, max(-12, self.pending_zoom + steps))
            self.apply_pending_zoom()
        return "break"

    def apply_pending_zoom(self):
        if self.busy or not self.active or not self.pending_zoom:
            return
        steps, self.pending_zoom = self.pending_zoom, 0
        old_camera = self.camera
        self.camera = self.camera.zoom(steps)
        if self.camera == old_camera:
            return
        try:
            self.refresh()
        except Exception as error:
            self.camera = old_camera
            self.editor.status.set(str(error))

    def focus(self, item):
        if self.busy:
            raise ProjectError("Дождись завершения построения 3D-кадра.")
        old_camera = self.camera
        self.camera = self.camera.aim_at(object_center(self.editor.current().root, item))
        try:
            self.refresh()
        except Exception:
            self.camera = old_camera
            raise

    def refresh(self):
        editor = self.editor
        project = editor.current()
        if not project.editable or not (project.root / "program/editor_world.c").is_file():
            raise ProjectError("Встроенный 3D-вид доступен для редактируемых сцен шаблона.")
        if self.busy:
            return
        if editor.preview_process is not None and editor.preview_process.poll() is None:
            raise ProjectError("Закрой отдельное 3D-окно перед обновлением встроенного вида.")
        size = self.frame_dimensions()
        snapshot = copy.copy(project)
        key, camera = self.key(), self.camera
        self.frame_stamp = None
        self.busy = True
        editor.status.set("Движок строит кадр 3D-вида…")
        self.draw()

        def capture():
            try:
                # Note the inputs before capture. Any later external changes prevent reuse.
                stamp = frame_inputs_stamp(snapshot.root, editor.release, editor.launcher)
                data, renderer = render_frame(snapshot, editor.release, editor.launcher, camera, size)
                self.results.put((key, camera, size, (data, renderer, stamp), None))
            except Exception as error:
                self.results.put((key, camera, size, None, error))

        threading.Thread(target=capture, daemon=True).start()
        editor.root.after(70, self.poll)

    def poll(self):
        try:
            key, camera, size, data, error = self.results.get_nowait()
        except queue.Empty:
            self.editor.root.after(70, self.poll)
            return
        self.busy = False
        # A late frame or error from a different scene must not replace the current one.
        if self.key() != key:
            self.pending_zoom = 0
            return
        if error is None and self.active:
            pixels, renderer, stamp = data
            try:
                photo = tk.PhotoImage(master=self.editor.root, data=base64.b64encode(pixels))
            except tk.TclError as decode_error:
                error = PreviewFailure("capture", f"Редактор не смог открыть кадр: {decode_error}")
            else:
                self.scene_key = key
                self.projected = None
                self.frame_camera = camera
                self.frame_size = size
                self.last_frame_renderer, self.frame_stamp = renderer, stamp
                self.image = photo
                self.editor.status.set(f"Кадр D3D11 ({renderer['driver']}) обновлён.")
        if error is not None:
            self.pending_zoom = 0
            same_frame = self.image is not None and self.scene_key == key
            if same_frame:
                self.camera = self.frame_camera
            suffix = " Показан предыдущий корректный кадр." if same_frame and isinstance(error, PreviewFailure) else ""
            self.editor.status.set(str(error) + suffix)
        self.editor.draw()
        if error is None:
            self.apply_pending_zoom()

    def projected_handles(self):
        # Projection belongs to the accepted frame, not the current selection
        # or canvas size. Resize only changes frame offsets and clipping.
        if self.projected is None:
            project = self.editor.project
            centers = {}
            rows = []
            for item in project.objects:
                center = self.frame_camera.project(object_center(project.root, item, centers), self.frame_size)
                if center is not None:
                    rows.append((item.id, center))
            self.projected = tuple(rows)
        return self.projected

    def draw(self):
        canvas = self.editor.canvas
        canvas.delete("all")
        self.handles = {}
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if self.image is None or self.scene_key != self.key():
            message = f"Кадр D3D11 подготавливается…" if self.busy else "Обнови 3D-кадр после изменений"
            canvas.create_text(width / 2, height / 2, text=message, fill="#e7eef1")
            return
        frame_width, frame_height = self.frame_size
        left, top = (width - frame_width) / 2, (height - frame_height) / 2
        canvas.create_image(left, top, anchor="nw", image=self.image)
        for object_id, center in self.projected_handles():
            x, y = center[0] + left, center[1] + top
            if 5 < x < width - 5 and 5 < y < height - 5:
                self.handles[object_id] = (x, y)
                color = "#77d6c6" if self.editor.selection == object_id else "#f8f2d4"
                canvas.create_oval(x-6, y-6, x+6, y+6, outline="#18232e", width=2, fill=color)

    def pick(self, event):
        if not self.busy and self.handles:
            name, point = min(self.handles.items(), key=lambda item: math.dist((event.x, event.y), item[1]))
            if math.dist((event.x, event.y), point) <= 11:
                editor = self.editor
                editor.selection = name
                editor.sync_outliner_selection(reveal=True)
                editor.update_properties()
                editor.draw()

    def drop_position(self, x, y):
        if self.busy or self.image is None or self.scene_key != self.key():
            return None
        width, height = self.frame_size
        left = (self.editor.canvas.winfo_width() - width) / 2
        top = (self.editor.canvas.winfo_height() - height) / 2
        return self.frame_camera.ground_point(x - left, y - top, self.frame_size)

    def start_orbit(self, event):
        if self.active and not self.busy:
            self.orbit_x = event.x

    def end_orbit(self, event):
        if not self.active or self.orbit_x is None:
            return
        delta = event.x - self.orbit_x
        self.orbit_x = None
        if abs(delta) >= 4:
            self.camera = self.camera.orbit(-delta * 0.009)
            self.refresh()
