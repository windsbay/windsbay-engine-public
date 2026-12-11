"""Project-local identity with a separate editor profile for unsaved scene recovery."""

from copy import copy
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import tempfile

from project_model import SCENE, ProjectError, exact_fields, json_bytes, parse_object, read_json, require_plain, replace_bytes


def location_id(project):
    return hashlib.sha256(os.path.normcase(str(project.root)).encode("utf-8")).hexdigest()


def base_hash(project):
    return hashlib.sha256(project.saved_data).hexdigest()


@dataclass(frozen=True)
class RecoveryDraft:
    snapshot_sha256: str
    base_sha256: str
    objects: tuple
    selection: str | None

    def report(self):
        return {"recoverable": True, "snapshotSHA256": self.snapshot_sha256,
                "savedSceneSHA256": self.base_sha256, "objectCount": len(self.objects),
                "selection": self.selection}


def _candidate(project, objects):
    # Preflight reads the authored project and the recovered in-memory scene;
    # never make rejected draft objects visible to the editor or disk.
    from scene_preflight import require_preflight, scene_preflight

    candidate = copy(project)
    candidate.objects = list(objects)
    require_preflight(scene_preflight(candidate))
    return candidate


class SessionRecovery:
    def __init__(self, path=None):
        default = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "WindsBay" / "Editor"
        self.root = Path(path or os.environ.get("WINDSBAY_EDITOR_PROFILE") or default).absolute()

    def path(self, project):
        return self.root / ("recovery-" + location_id(project) + ".json")

    def snapshot(self, project, selection):
        # WB-RM-1802: never touch the scene file. A crash can leave only the last atomic recovery version.
        if not project.editable or not project.dirty:
            return False
        path = self.path(project)
        self.root.mkdir(parents=True, exist_ok=True)
        require_plain(self.root, directory=True)
        data = {"version": 1, "project": project.id, "base": base_hash(project),
                "scene": project.scene_data(), "selection": selection}
        content = json_bytes(data)
        if os.path.lexists(path):
            require_plain(path)
            if path.stat().st_size == len(content) and path.read_bytes() == content:
                return False
        replace_bytes(path, content)
        return True

    def forget(self, project):
        path = self.path(project)
        if not os.path.lexists(path):
            return
        require_plain(self.root, directory=True)
        require_plain(path)
        # Keep the existing file slot but mark the snapshot intentionally discarded.
        replace_bytes(path, json_bytes({"version": 1, "discarded": True}))

    def inspect(self, project):
        if not project.editable or not os.path.lexists(self.path(project)):
            return None
        require_plain(self.root, directory=True)
        data, raw = read_json(self.path(project))
        if data == {"version": 1, "discarded": True}:
            return None
        exact_fields(data, {"version", "project", "base", "scene", "selection"}, "Восстановление")
        if type(data["version"]) is not int or data["version"] != 1 or data["project"] != project.id:
            raise ProjectError("Версия или проект черновика восстановления не совпадают.")
        if data["base"] != base_hash(project):
            raise ProjectError("Сцена была изменена на диске. Несохранённая копия не применена и сохранена.")
        scene = data["scene"]
        exact_fields(scene if isinstance(scene, dict) else {}, {"sceneSchemaVersion", "objects"}, SCENE)
        if (type(scene["sceneSchemaVersion"]) is not int or scene["sceneSchemaVersion"] != 1 or
                not isinstance(scene["objects"], list) or len(scene["objects"]) > 64):
            raise ProjectError("Некорректная сцена в сохранённом сеансе.")
        if any(not isinstance(obj, dict) for obj in scene["objects"]):
            raise ProjectError("Некорректный объект в сохранённом сеансе.")
        objects = [parse_object(obj) for obj in scene["objects"]]
        ids = {obj.id.casefold() for obj in objects}
        if len(ids) != len(objects):
            raise ProjectError("Сохранённый сеанс содержит повторяющиеся имена объектов.")
        _candidate(project, objects)
        selected = data["selection"]
        if selected is not None and (not isinstance(selected, str) or selected not in {obj.id for obj in objects}):
            selected = None
        return RecoveryDraft(hashlib.sha256(raw).hexdigest(), data["base"], tuple(objects), selected)

    def load(self, project):
        draft = self.inspect(project)
        return (list(draft.objects), draft.selection) if draft is not None else None

    def preview(self, project, destination, expected_sha256, release, launcher):
        """Run a pinned stock draft through saved Preview without retaining a source fork."""
        from project_export import _plain_path
        from project_model import Project
        from services import launch_saved_preview

        destination = Path(destination).absolute()
        _plain_path(destination.parent, directory=True)
        target = destination.resolve()
        for boundary in (project.root, self.root, Path(release), Path(launcher)):
            boundary = boundary.resolve()
            if target.is_relative_to(boundary) or boundary.is_relative_to(target):
                raise ProjectError("Choose a recovery preview folder outside source, profile and runtime inputs.")
        if os.path.lexists(destination):
            raise ProjectError("Recovery preview requires a new folder; it never reuses a profile.")

        with tempfile.TemporaryDirectory(prefix=".wb-recovery-preview-", dir=destination.parent) as folder:
            detached = Path(folder) / "project"
            reviewed = self.fork(project, detached, expected_sha256)
            destination.mkdir()  # Never reuse even a concurrently created empty destination.
            try:
                process, details = launch_saved_preview(Project(detached), release, launcher,
                                                        destination, diagnostic=True)
            except (OSError, ValueError):
                try:
                    destination.rmdir()
                except OSError:
                    pass
                raise
        details["RecoveredDraft"] = {key: val for key, val in reviewed.items() if key not in ("path", "savedSceneSHA256")}
        details["RecoveredDraft"]["baseSceneSHA256"] = reviewed["savedSceneSHA256"]
        return process, details

    def fork(self, project, destination, expected_sha256):
        from project_export import _plain_path
        from project_model import Project, existing

        project.require_editable()
        if os.name != "nt":
            raise ProjectError("Publishing a recovery fork needs the Windows native editor.")
        if not isinstance(expected_sha256, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256):
            raise ProjectError("Supply the SHA-256 reported by recover-scene --inspect.")
        dest = Path(destination).absolute()
        if dest.resolve().is_relative_to(project.root):
            raise ProjectError("Choose a new recovery folder outside the source project.")
        _plain_path(dest.parent, directory=True)
        if existing(dest):
            raise ProjectError("Recovery refuses to overwrite an existing folder or file.")
        draft = self.inspect(project)
        if draft is None or draft.snapshot_sha256 != expected_sha256.lower():
            raise ProjectError("The recovery snapshot changed or no longer exists; inspect it again.")
        candidate = copy(project)
        candidate.objects = list(draft.objects)  # inspect already preflighted the source
        with tempfile.TemporaryDirectory(prefix=".wb-recovery-", dir=dest.parent) as folder:
            stage = Path(folder) / "project"
            pins, authored_inputs = _write_detached(candidate, stage)
            reopened = Project(stage)
            if reopened.scene_data() != candidate.scene_data():
                raise ProjectError("Recovery scene readback differs from its snapshot.")
            _candidate(reopened, reopened.objects)
            # Refuse to publish on a moved base or replaced draft, even if both
            # were valid when review started. Nobody else is asked to write.
            original = project.root / SCENE
            snapshot = self.path(project)
            require_plain(original)
            require_plain(snapshot)
            if (original.read_bytes() != project.saved_data
                    or hashlib.sha256(snapshot.read_bytes()).hexdigest() != draft.snapshot_sha256):
                raise ProjectError("The source scene or recovery snapshot changed while preparing the fork.")
            # On Windows rename into an occupied destination fails rather than
            # replacing it, including when another tool creates it after our check.
            _require_detached_inputs(candidate.root, pins, authored_inputs)
            stage.rename(dest)
        return {**draft.report(), "path": str(dest), "sourceUnchanged": True}


def _runtime_authoring_bytes(root):
    # These are saved runtime inputs, independent of the layout-only draft.
    # An absent input, just like different bytes, is part of the reviewed state.
    from project_export import _plain_path
    from project_model import existing
    from scene_input import INPUT_PATH
    from scene_lod import LOD_PATH

    result = {}
    for relative in (INPUT_PATH, LOD_PATH):
        path = root / relative
        if not existing(path):
            result[relative] = None
        else:
            if _plain_path(path).st_size > 1024 * 1024:
                raise ProjectError(f"Recovery runtime descriptor exceeds 1 MiB: {relative}.")
            with path.open("rb") as stream:
                raw = stream.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ProjectError(f"Recovery runtime descriptor changed: {relative}.")
            result[relative] = raw
    return result


def _require_detached_inputs(root, pins, authored_inputs):
    from project_export import _hash_file, _plain_path

    if _runtime_authoring_bytes(root) != authored_inputs:
        raise ProjectError("Saved input or LOD settings changed while preparing the recovery fork.")
    for relative, expected in pins.items():
        path = root / relative
        if _plain_path(path).st_size != expected[1] or _hash_file(path) != expected:
            raise ProjectError(f"Recovery source changed while preparing the fork: {relative}.")


def _write_detached(project, stage):
    """Write only the stock native editor scaffold and active authored closure."""
    from shutil import copyfile
    from project_export import _hash_file, _plain_path
    from project_model import MANIFEST, existing, validate_resource
    from resource_index import gm_info
    from scene_actions import ACTION_PATH
    from scene_audio import AUDIO_PATH, audio_dependencies, read_scene_audio
    from scene_bindings import build_bindings
    from scene_camera import CAMERA_PATH
    from scene_clip_transitions import TRANSITION_PATH
    from scene_lighting import LIGHTING_PATH
    from scene_lod import read_lod, model_path
    from scene_triggers import OBSERVER_PATH, TRIGGER_PATH, read_scene_triggers
    from npc_scene_actions import NPC_ACTION_PATH

    template = Path(__file__).parent / "template/program"
    if project.extension or (project.manifest["entry"],project.manifest["diagnosticEntry"]) != ("editor_scene.c","editor_check.c"):
        raise ProjectError("Detached recovery supports the stock editor entry without a custom script extension.")
    # A fork is an editable source project, not a copy of previously generated
    # scripts. Restrict the bootstrap to the audited ordinary stock variants.
    scaffolds = {}
    for name in ("editor_world.c","editor_scene.c","editor_check.c","editor_environment.c"):
        current = project.root / "program" / name
        _plain_path(current)
        data = current.read_bytes()
        canonical = data.replace(b"\r\n",b"\n")
        allowed = {(template / name).read_bytes().replace(b"\r\n",b"\n")}
        if name == "editor_environment.c":
            allowed |= {b"int EditorLoadEnvironment() { return 1; }\n",
                        b"int EditorLoadEnvironment() { return EditorAddWater(); }\n"}
        if canonical not in allowed:
            raise ProjectError(f"Detached recovery cannot copy a custom native scaffold: program/{name}")
        scaffolds[name] = data

    authored_inputs = _runtime_authoring_bytes(project.root)
    _, bindings, _ = build_bindings(project.root, project.objects)
    triggered = read_scene_triggers(project.root)
    paths = project.required | bindings | audio_dependencies(read_scene_audio(project.root, triggered, project.objects))
    paths.update(f"resource/models/{item.model}.gm" for item in project.objects)
    sidecars = {ACTION_PATH,AUDIO_PATH,CAMERA_PATH,TRANSITION_PATH,LIGHTING_PATH,
                OBSERVER_PATH,TRIGGER_PATH,NPC_ACTION_PATH, *authored_inputs}
    paths.update(path for path in sidecars if existing(project.root / path))
    if lod := read_lod(project.root, project.objects):
        paths.add(model_path(lod[0]["farModel"]))
    if _runtime_authoring_bytes(project.root) != authored_inputs:
        raise ProjectError("Saved input or LOD settings changed during recovery review.")
    for rel in sorted(paths):
        if rel.startswith("resource/models/") and rel.endswith(".gm"):
            model = project.root / rel
            _plain_path(model)
            textures, _ = gm_info(model)
            paths.update(textures)
    kinds = {
        "models": (".gm",),
        "textures": (".dds",".png",".jpg",".jpeg",".tga",".tx"),
        "techniques": (".fx",),
        "sounds": (".wav",),
        "animations": (".clip.json",".glb"),
        "materials": (".material.json",),
    }
    for rel in sorted(paths):
        if validate_resource(rel) != rel:
            raise ProjectError(f"Unsupported detached resource path: {rel}")
        _, folder, *parts = rel.split("/")
        if not parts or not (rel == "resource/ini/fonts.ini" or rel in sidecars
                             or any(rel.endswith(ext) for ext in kinds.get(folder, ()))):
            raise ProjectError(f"Detached recovery cannot copy an unrecognized resource: {rel}")
        _plain_path(project.root / rel)
    if read_json(project.root / MANIFEST)[0] != project.manifest:
        raise ProjectError("Saved project manifest changed while preparing the recovery fork.")
    copies = (MANIFEST, "engine.ini", *sorted(paths))
    pins = {name: _hash_file(project.root / name) for name in copies}
    pins.update({f"program/{name}": (hashlib.sha256(data).hexdigest(), len(data))
                 for name, data in scaffolds.items()})
    # Keep the original project identity and engine config byte for byte.
    # Do not copy editor profiles, top-level files, scripts, or unused assets.
    program = stage / "program"
    program.mkdir(parents=True)
    (stage / "resource").mkdir()
    for name, data in scaffolds.items():
        (program / name).write_bytes(data)
    (program / "editor_objects.c").write_bytes(b"int SpawnEditorObjects() { return 1; }\n")
    (program / "editor_extension.c").write_bytes(b"void WindsBayExtensionReady() {}\n")
    for name in copies:
        source = project.root / name
        _plain_path(source)
        target = stage / name
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(source,target)
        if _hash_file(target) != pins[name]:
            raise ProjectError(f"Recovery source changed while copying: {name}.")
    (stage / SCENE).write_bytes(json_bytes(project.scene_data()))
    return pins, authored_inputs
