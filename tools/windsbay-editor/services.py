"""Use the existing project launcher and deterministic exporter."""

from contextlib import ExitStack, contextmanager
from copy import copy
import hashlib
import json
import os
import re
import struct
from pathlib import Path
import shutil
import subprocess
import tempfile

from project_model import SCENE, Project, ProjectError, existing, locked_project, require_plain
from project_export import export_project
from scene_bindings import scene_uses_mask50
from scene_preflight import require_preflight, scene_preflight


HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "template"


_MASK50 = b"WB_D3D11_MASK50"
_NATIVE_MARKERS = (b"WB_D3D11_BACKEND", b"WB_D3D11_GAME", b"WB_D3D11_FRAME")
_AUTHORED_SUN = b"WB_D3D11_AUTHORED_SUN"
_AUTHORED_POINT = b"WB_D3D11_AUTHORED_POINT"
_PAIR_CHECKPOINT = b"WindsBayReadPairCheckpoint"
_CHECKPOINT_DECLARATION = re.compile(rb'(?m)^[ \t]*#libriary[ \t]+"WINDSBAY_PAIR_CHECKPOINT_SCRIPT_LIBRARY"[ \t]*\r?$')
_NATIVE_FRAME = re.compile(r"WB_D3D11_FRAME draws=([1-9]\d*)\s+[^\r\n]*\bdx9_loaded=0\b")
_NATIVE_DRIVER = re.compile(r"WB_D3D11_GAME driver=(hardware|warp)\s+feature=(0x[0-9a-f]+)\b", re.I)
_DX9_FRAME = re.compile(r"WB_D3D11_FRAME[^\r\n]*\bdx9_loaded=[1-9]\d*\b")
_BACKEND_INI = re.compile(r"(?mi)^[ \t]*render_backend[ \t]*=[^\r\n]*(?:\r?\n|$)")


def defaults():
    # Packaged runtime or explicit CLI options only; never discover legacy backups.
    return HERE.parent / "runtime", HERE.parent / "launcher" / "Start WindsBay Project.ps1"


def require_native_runtime(executable, *, authored_sun=False, authored_point=False, pair_checkpoint=False, mask50=False):
    """Check release compatibility before starting a process; not a signature check."""
    executable = Path(executable)
    if not executable.is_file():
        raise ProjectError("Не найден Windows x64 runtime Direct3D 11 (engine.exe). Укажи --release.")
    require_plain(executable)
    with executable.open("rb") as file:
        header = file.read(64)
        offset = struct.unpack_from("<I", header, 60)[0] if len(header) == 64 else 0
        if header.startswith(b"MZ") and 64 <= offset <= 64 * 1024:
            file.seek(offset)
            native_header = file.read(6) == b"PE\0\0\x64\x86"
        else:
            native_header = False
        if native_header:
            pending = set(_NATIVE_MARKERS)
            if authored_sun:
                pending.add(_AUTHORED_SUN)
            if authored_point:
                pending.add(_AUTHORED_POINT)
            if pair_checkpoint:
                pending.add(_PAIR_CHECKPOINT)
            if mask50:
                pending.add(_MASK50)
            overlap = max(map(len, pending)) - 1
            tail = b""
            file.seek(0)
            for block in iter(lambda: file.read(1024 * 1024), b""):
                data = tail + block
                pending = {marker for marker in pending if marker not in data}
                if not pending:
                    return executable
                tail = data[-overlap:]
            if mask50 and _MASK50 in pending and not pending.intersection(_NATIVE_MARKERS):
                raise ProjectError("This D3D11 runtime does not support WindsBayMask50; choose a current runtime.")
            if pair_checkpoint and _PAIR_CHECKPOINT in pending and not pending.intersection(_NATIVE_MARKERS):
                raise ProjectError("This D3D11 runtime does not support native pair checkpoints; choose a current runtime.")
            if authored_point and _AUTHORED_POINT in pending and not pending.intersection(_NATIVE_MARKERS):
                raise ProjectError("This D3D11 runtime does not support authored point light; choose a current runtime.")
            if authored_sun and pending == {_AUTHORED_SUN}:
                raise ProjectError("This D3D11 runtime does not support authored sun direction; choose a current runtime.")
    raise ProjectError("Несовместимый runtime: нужен Windows x64 WindsBay с Direct3D 11. DX9 не запускается.")


def scene_uses_authored_sun(root):
    from scene_lighting import read_lighting
    return "sunDirection" in (read_lighting(root) or {})


def scene_uses_authored_point(root):
    from scene_lighting import read_lighting
    light = read_lighting(root)
    if light is not None:
        return "pointLight" in light
    # Guard explicit standalone project INI settings as well as future authored files.
    path = root / "engine.ini"
    require_plain(path)
    for line in path.read_bytes().removeprefix(b"\xef\xbb\xbf").splitlines():
        if line.lstrip().startswith(b"["):
            break
        if re.match(rb"^[ \t]*d3d11_point_light[ \t]*=", line, re.I):
            return True
    return False


def scene_uses_pair_checkpoint(project):
    if project.extension is None:
        return False
    file = project.root / "program" / project.extension["script"]
    require_plain(project.root / "program", directory=True)
    require_plain(file)
    # This gate applies to the stock direct extension declaration; it is not
    # a general C-script dependency resolver or a runtime signature check.
    return _CHECKPOINT_DECLARATION.search(file.read_bytes()) is not None


def runtime_readiness(release, launcher):
    """Check inputs without starting an executable or claiming actual GPU support."""
    release, launcher = Path(release).absolute(), Path(launcher).absolute()
    issues = []
    exe = release / "engine.exe"
    if os.name != "nt":
        issues.append("Для запуска runtime требуется Windows.")
    try:
        require_native_runtime(exe)
    except (OSError, ProjectError) as error:
        issues.append(str(error))
    for file in ("fmod.dll", "mimalloc.dll", "mimalloc-redirect.dll"):
        if not (release / file).is_file():
            issues.append(f"В runtime отсутствует {file}.")
    if not launcher.is_file():
        issues.append("Не найден Start WindsBay Project.ps1 (--launcher).")
    shell = shutil.which("pwsh")
    if not shell:
        issues.append("PowerShell 7.4+ не найден.")
    return {"ready": not issues, "backend": "D3D11", "defaultDriver": "hardware",
            "driverVerified": False, "executable": str(exe), "launcher": str(launcher),
            "issues": issues}


def configure_native_backend(config_path, adapter="hardware"):
    # Only called on prepared copies, never the source scene or installed game.
    original = config_path.read_text(encoding="utf-8-sig")
    if adapter not in ("hardware", "warp"):
        raise ValueError(f"Unknown D3D11 adapter: {adapter}")
    backend = "d3d11_warp" if adapter == "warp" else "d3d11"
    config_path.write_text(f"render_backend = {backend}\n" + _BACKEND_INI.sub("", original),
                           encoding="utf-8")


def require_native_frame(profile, expected_driver=None):
    try:
        log = (Path(profile) / "Logs/system.log").read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError as error:
        raise ProjectError("Диагностика не записала журнал Direct3D 11.") from error
    frames = _NATIVE_FRAME.findall(log)
    if not frames or _DX9_FRAME.search(log):
        raise ProjectError("Диагностика не подтвердила кадр Direct3D 11 без DX9.")
    drivers = {(name.lower(), feature.lower()) for name, feature in _NATIVE_DRIVER.findall(log)}
    if len(drivers) != 1:
        raise ProjectError("Журнал Direct3D 11 не подтверждает однозначный режим аппаратного ускорения.")
    (driver, feature), = drivers
    if expected_driver is not None and driver != expected_driver:
        raise ProjectError(f"Запрошен режим Direct3D 11 {expected_driver}, но запустился {driver}.")
    return {"backend": "D3D11", "driver": driver, "featureLevel": feature,
            "draws": int(frames[-1]), "dx9Loaded": False}


def outside(project, output):
    output = Path(output).absolute()
    if output.resolve().is_relative_to(project.root):
        raise ProjectError("Выбери каталог результата вне исходного проекта")
    return output


def launch(project, release, launcher, instance, diagnostic=False, *, adapter="hardware"):
    return _launch(project, release, launcher, instance, diagnostic, adapter=adapter)


def _launch(project, release, launcher, instance, diagnostic, *, adapter, saved_preview=False, pair=None,
            alternate_project_plan=None, catalog=None, bsp_preview=None, capture_evidence=False):
    if adapter not in ("hardware", "warp") or not diagnostic and adapter != "hardware":
        raise ProjectError("WARP доступен только в явно запрошенной диагностике D3D11.")
    if os.name != "nt":
        raise ProjectError("Запуск Direct3D 11 доступен на Windows.")
    # Use the same read-only resource gate as export, against the exact
    # authored selection before a staging directory or runtime is created.
    require_preflight(scene_preflight(project), operation="запуском")
    if scene_uses_pair_checkpoint(project):
        raise ProjectError("Native pair checkpoints require a paired export and ordinary restored launcher.")
    instance = outside(project, instance)
    launcher = Path(launcher).absolute()
    release = Path(release).absolute()
    authored_sun = scene_uses_authored_sun(project.root)
    authored_point = scene_uses_authored_point(project.root)
    mask50 = scene_uses_mask50(project)
    origin = require_native_runtime(release / "engine.exe", authored_sun=authored_sun, authored_point=authored_point, mask50=mask50)
    if not launcher.is_file():
        raise ProjectError("Не найден Start WindsBay Project.ps1. Укажи --launcher.")
    shell = shutil.which("pwsh")
    if not shell:
        raise ProjectError("PowerShell 7.4+ не найден")
    preview_parent = None
    stage_parent = instance if saved_preview else instance.parent
    require_plain(stage_parent, directory=True)
    with tempfile.TemporaryDirectory(prefix="windsbay-preview-", dir=stage_parent) as temp:
        stage = Path(temp) / "project"
        project.materialize(stage)
        if bsp_preview is not None:
            from scene_bsp import require_planar_bsp_preview
            staged_report = require_planar_bsp_preview(Project(stage), [x["object"] for x in bsp_preview])
            if staged_report != bsp_preview:
                raise ProjectError("Staged BSP preview differs from the checked collision providers; reopen and retry.")
        # Recheck the detached descriptor, not just the editable source if it
        # changed while materializing. Never start an older renderer silently.
        if scene_uses_authored_sun(stage) and not authored_sun:
            require_native_runtime(origin, authored_sun=True)
            authored_sun = True
        if scene_uses_authored_point(stage) and not authored_point:
            require_native_runtime(origin, authored_point=True)
            authored_point = True
        if not mask50 and scene_uses_mask50(Project(stage)):
            require_native_runtime(origin, mask50=True)
            mask50 = True
        alternate_sha = None
        if pair is not None or alternate_project_plan is not None:
            # Preview exactly the snapshot validated before staging, not a
            # second read from a file the author could now be updating.
            from scene_pair import materialize_pair
            staged = Project(stage)
            if staged.scene_data() != project.scene_data() or scene_uses_pair_checkpoint(staged):
                raise ProjectError("The staged pair no longer matches the reviewed static scene.")
            if alternate_project_plan is not None:
                from scene_pair_project import materialize_alternate_project
                alternate_sha = materialize_alternate_project(stage, alternate_project_plan)
            else:
                alternate_sha = materialize_pair(stage, pair)
        catalog_shas = None
        if catalog is not None:
            from scene_catalog import materialize_catalog, require_catalog_revision
            if Project(stage).scene_data() != project.scene_data():
                raise ProjectError("The staged primary no longer matches the saved catalog preview.")
            catalog_shas = materialize_catalog(stage, catalog)
            require_catalog_revision(project, catalog)
        if saved_preview:
            # No preview profile is allocated if a selected scene failed validation.
            preview_parent = Path(tempfile.mkdtemp(prefix=f"{project.id}-preview-", dir=stage_parent))
            instance = preview_parent / "runtime"
        command = [
            shell, "-NoLogo", "-NoProfile", "-File", str(HERE / "prepare_launch.ps1"),
            "-Launcher", str(launcher), "-Release", str(release),
            "-Project", str(stage), "-Instance", str(instance),
        ]
        if diagnostic:
            command.append("-Diagnostic")
        prepared = subprocess.run(
            command, capture_output=True, encoding="utf-8", errors="replace", timeout=45,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if prepared.returncode:
            detail = (prepared.stderr or prepared.stdout).strip()
            raise ProjectError(f"Ошибка запуска проекта:\n{detail}")
        details = json.loads(prepared.stdout)
    scene = Path(details["SceneDirectory"])
    executable = Path(details["Executable"])
    # The launcher may copy the binary. Verify the actual target before starting.
    if executable.resolve() != origin.resolve():
        require_native_runtime(executable, authored_sun=authored_sun, authored_point=authored_point, mask50=mask50)
    ini = scene / "engine.ini"
    configure_native_backend(ini, adapter)
    if capture_evidence:
        content = ini.read_text(encoding="utf-8")
        content = re.sub(r"(?mi)^[ \t]*diagnostic_script_capture[ \t]*=[^\r\n]*(?:\r?\n|$)", "", content)
        ini.write_text("diagnostic_script_capture = 1\n" + content, encoding="utf-8")
    temp_dir = str(scene / "temp")
    environment = {**os.environ, "WINDSBAY_PROFILE_DIR": details["ProfileDirectory"],
                   "TEMP": temp_dir, "TMP": temp_dir}
    # Diagnostics run hidden, normal preview opens only on an explicit action.
    environment.pop("WINDSBAY_DIAGNOSTIC_HIDDEN_WINDOW", None)
    flags = 0
    if diagnostic:
        environment["WINDSBAY_DIAGNOSTIC_HIDDEN_WINDOW"] = "1"
        flags = subprocess.CREATE_NO_WINDOW
    process = subprocess.Popen([details["Executable"]], cwd=scene, env=environment,
                               creationflags=flags)
    if preview_parent is not None:
        details["PreviewDirectory"] = str(preview_parent)
    if bsp_preview is not None:
        details["BSPPreview"] = {"scope": "stock-planar-base-gm", "placements": bsp_preview,
                                 "runtimeOwnershipVerified": False}
    if alternate_sha is not None:
        details["AlternateSceneSHA256"] = alternate_sha
    if catalog_shas is not None:
        details["CatalogSnapshotSHA256"] = catalog_shas
    return process, details


def launch_saved_preview(project, release, launcher, parent, diagnostic=False, *, adapter="hardware",
                         alternate_scene=None, alternate_project=None, catalog_scenes=None, require_bsp=(),
                         capture_evidence=False):
    if not diagnostic and adapter != "hardware":
        raise ProjectError("WARP доступен только в явно запрошенной диагностике D3D11.")
    if project.dirty:
        raise ProjectError("Сохрани сцену перед 3D-просмотром.")
    saved = Project(project.root)
    if saved.saved_data != project.saved_data:
        raise ProjectError("Файл сцены изменился вне редактора. Открой проект заново.")
    bsp_preview = None
    if require_bsp:
        if alternate_scene is not None or alternate_project is not None or catalog_scenes is not None:
            raise ProjectError("BSP preview requirements apply to one saved stock scene, not a pair or catalog.")
        from scene_bsp import require_planar_bsp_preview
        from placement_fork import _stock_source
        _stock_source(saved)
        bsp_preview = require_planar_bsp_preview(saved, require_bsp)
    pair = plan = None
    if alternate_scene is not None and alternate_project is not None:
        raise ProjectError("Choose an alternate snapshot or alternate project, not both.")
    catalog = None
    if catalog_scenes is not None:
        if alternate_scene is not None or alternate_project is not None:
            raise ProjectError("Choose a pair or a static catalog, not both.")
        if scene_uses_pair_checkpoint(saved):
            raise ProjectError("Native pair checkpoints cannot be used with a scene catalog.")
        from scene_catalog import read_catalog
        catalog = read_catalog(saved, catalog_scenes)
    if alternate_scene is not None or alternate_project is not None:
        if scene_uses_pair_checkpoint(saved):
            raise ProjectError("Native pair checkpoints require a paired export and ordinary restored launcher.")
        if alternate_project is not None:
            from scene_pair_project import read_alternate_project
            plan = read_alternate_project(saved, alternate_project, parent)
        else:
            from scene_pair import read_alternate
            pair = read_alternate(saved, alternate_scene)
    process, details = _launch(saved, release, launcher, parent, diagnostic,
                               adapter=adapter, saved_preview=True, pair=pair, alternate_project_plan=plan,
                               catalog=catalog, bsp_preview=bsp_preview, capture_evidence=capture_evidence)
    details["SavedSceneSHA256"] = (hashlib.sha256(saved.saved_data).hexdigest()
                                   if saved.saved_data is not None else None)
    return process, details


def _require_export_revision(project):
    """Check the editor's saved base, independently of its intended draft."""
    path = project.root / SCENE
    present = existing(path)
    expected = project.saved_data
    if present:
        require_plain(path)
    if ((expected is not None) != present
            or (present and (path.stat().st_size != len(expected)
                            or path.read_bytes() != expected))):
        raise ProjectError("Scene changed on disk; reopen it and review your changes before exporting.")


@contextmanager
def _export_publication(project, plan=None, catalog=None):
    # Hold the same short lock as Save only across recheck + publish, never
    # while building the archive. Non-cooperating writers are not locked out.
    roots = (project.root,) if plan is None else sorted((project.root, plan.root))
    with ExitStack() as locks:
        for root in roots:
            locks.enter_context(locked_project(root))
        _require_export_revision(project)
        if plan is not None:
            from scene_pair_project import require_alternate_export_revision
            require_alternate_export_revision(plan)
        if catalog is not None:
            from scene_catalog import require_catalog_revision
            require_catalog_revision(project, catalog)
        yield


def export(project, release, launcher, destination, *, alternate_scene=None, alternate_project=None,
           catalog_scenes=None):
    # Explicitly exporting an unsaved draft remains valid. Freeze the reviewed
    # object sequence and never save it as a side effect of packaging.
    project = copy(project)
    project.objects = list(project.objects)
    _require_export_revision(project)
    require_preflight(scene_preflight(project))
    pair = plan = None
    if alternate_scene is not None and alternate_project is not None:
        raise ProjectError("Choose an alternate snapshot or alternate project, not both.")
    checkpoint = scene_uses_pair_checkpoint(project)
    catalog = None
    if catalog_scenes is not None:
        if alternate_scene is not None or alternate_project is not None:
            raise ProjectError("Choose a pair or a static catalog, not both.")
        if checkpoint:
            raise ProjectError("Native pair checkpoints cannot be used with a scene catalog.")
        from scene_catalog import read_catalog
        catalog = read_catalog(project, catalog_scenes)
    if checkpoint and (alternate_scene is None or len(project.id) > 64):
        raise ProjectError("Native pair checkpoints require a paired export and a project ID of at most 64 characters.")
    if alternate_project is not None:
        from scene_pair_project import read_alternate_project
        plan = read_alternate_project(project, alternate_project, destination)
    elif alternate_scene is not None:
        from scene_pair import read_alternate
        pair = read_alternate(project, alternate_scene)
    authored_sun = scene_uses_authored_sun(project.root)
    authored_point = scene_uses_authored_point(project.root)
    mask50 = scene_uses_mask50(project)
    release_executable = require_native_runtime(Path(release) / "engine.exe", authored_sun=authored_sun,
                                                authored_point=authored_point, pair_checkpoint=checkpoint, mask50=mask50)
    destination = outside(project, destination)
    require_plain(destination.parent, directory=True)
    with tempfile.TemporaryDirectory(prefix="windsbay-export-", dir=destination.parent) as temp:
        stage = Path(temp) / "project"
        project.materialize(stage)
        staged = Project(stage)
        if staged.editable != project.editable or staged.scene_data() != project.scene_data():
            raise ProjectError("The staged scene differs from the reviewed export.")
        staged_checkpoint = scene_uses_pair_checkpoint(staged)
        if staged_checkpoint and (pair is None or len(project.id) > 64):
            raise ProjectError("Native pair checkpoints require a paired export and a project ID of at most 64 characters.")
        staged_sun = scene_uses_authored_sun(stage)
        staged_point = scene_uses_authored_point(stage)
        staged_mask = scene_uses_mask50(staged)
        if ((staged_sun and not authored_sun) or (staged_point and not authored_point)
                or (staged_checkpoint and not checkpoint) or (staged_mask and not mask50)):
            require_native_runtime(release_executable, authored_sun=staged_sun,
                                   authored_point=staged_point, pair_checkpoint=staged_checkpoint, mask50=staged_mask)
        if plan is not None:
            from scene_pair_project import materialize_alternate_project
            materialize_alternate_project(stage, plan)
        elif pair is not None:
            from scene_pair import materialize_pair
            materialize_pair(stage, pair)
        if catalog is not None:
            from scene_catalog import materialize_catalog
            materialize_catalog(stage, catalog)
        configure_native_backend(stage / "engine.ini")
        return export_project(stage, Path(release), Path(launcher), destination, guarded=True,
                              publication=(lambda: _export_publication(project, catalog=catalog)) if catalog is not None
                              else ((lambda: _export_publication(project, plan)) if plan is not None
                                    else (lambda: _export_publication(project))))
