"""Opt-in export of two standard static scene-v1 snapshots in a single resource root."""
from copy import copy
from pathlib import Path
import math
import hashlib

from project_export import _hash_file, _plain_path
from project_model import (
    MANIFEST, SCENE, Project, ProjectError, check_version, exact_fields,
    existing, json_bytes, parse_object, read_json, require_plain,
)
from resource_index import gm_info
from scene_preflight import require_preflight, scene_preflight

from npc_scene_actions import NPC_ACTION_PATH
from scene_actions import ACTION_PATH
from scene_lod import LOD_PATH
from scene_audio import AUDIO_PATH
from scene_clip_transitions import TRANSITION_PATH
from scene_triggers import OBSERVER_PATH, TRIGGER_PATH

_SNAPSHOT = Path("resource/windsbay-scene-pair/alternate.scene.json")
_RUNTIME = Path(__file__).with_name("scene_pair_runtime.c")
_SCENE_SCOPED = (ACTION_PATH, AUDIO_PATH, LOD_PATH, NPC_ACTION_PATH, OBSERVER_PATH, TRANSITION_PATH, TRIGGER_PATH)


def _require_static(project):
    project.require_editable()
    if project.dirty:
        raise ProjectError("Save the primary scene before exporting a scene pair.")
    for name in _SCENE_SCOPED:
        if existing(project.root / name):
            raise ProjectError(f"Static scene-pair export does not support scene-scoped bindings: {name}")
    if existing(project.root / _SNAPSHOT.parent):
        raise ProjectError(f"Scene-pair output reserves {_SNAPSHOT.parent.as_posix()}; export the original editor project.")
    _objects_are_static(project.objects)
    # This runtime hook is part of the stock editor foundation, not a way
    # to replace arbitrary script-only worlds with a separate application.
    world_path = project.root / "program/editor_world.c"
    require_plain(world_path)
    world = world_path.read_text(encoding="utf-8-sig")
    for marker in ('object editorEntities[128];', '#include "editor_objects.c"', "if (SpawnEditorObjects() == 0)"):
        if world.count(marker) != 1:
            raise ProjectError("Scene-pair export requires the stock editor World runtime hooks.")


def _objects_are_static(items):
    if not 1 <= len(items) <= 64:
        raise ProjectError("Scene-pair snapshots must each contain 1–64 static objects.")
    if any(item.material or item.clip for item in items):
        raise ProjectError("Scene-pair export does not support per-object materials or clips yet.")


def read_alternate(project, snapshot):
    """Read exactly one explicitly selected existing scene-v1 file."""
    _require_static(project)
    snapshot = Path(snapshot).absolute()
    _plain_path(snapshot)
    path = snapshot.resolve()
    if path == (project.root / SCENE).resolve():
        raise ProjectError("The alternate scene must be a different v1 snapshot.")
    if any(path.is_relative_to(project.root / folder) for folder in ("program", "resource")):
        raise ProjectError("Place the alternate v1 snapshot outside program/ and resource/.")
    if path.stat().st_size > 128 * 1024:
        raise ProjectError("Alternate v1 snapshot is larger than 128 KiB.")
    try:
        data, _ = read_json(path)
        check_version(data, "sceneSchemaVersion")
        exact_fields(data, {"sceneSchemaVersion", "objects"}, path.name)
        rows = data["objects"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= 64:
            raise ProjectError("Expected 1–64 scene objects.")
        items = tuple(parse_object(row) for row in rows)
        _objects_are_static(items)
        if len({item.id.casefold() for item in items}) != len(items):
            raise ProjectError("Duplicate object ID in alternate snapshot.")
        if items == tuple(project.objects):
            raise ProjectError("The alternate snapshot has the same objects as the primary scene.")
        _preflight_alternate(project, items)
    except (OSError, ValueError) as error:
        raise ProjectError(f"Alternate scene preflight failed: {error}") from error
    return items


def _preflight_alternate(project, items):
    for item in items:
        project.require_model(item.model)
    alternate = copy(project)
    alternate.objects = list(items)
    require_preflight(scene_preflight(alternate))


def _build_list(name, items):
    lines = [f"int WBPairBuild{name}()", "{"]
    for item in items:
        numbers = (item.x, item.y, item.z, math.radians(item.yaw), item.scale)
        args = ", ".join(f"{n:.8f}" for n in numbers)
        lines.append(f'    if (WBPairStageObject("{item.id}", "{item.model}", {args}) == 0) return 0;')
    return "\n".join([*lines, "    return 1;", "}"])


def materialize_pair(stage, items):
    """Change only the detached package copy, after checking staged bytes."""
    staged = Project(stage)
    _require_static(staged)
    require_preflight(scene_preflight(staged))
    _preflight_alternate(staged, items)
    snapshot = stage / _SNAPSHOT
    snapshot.parent.mkdir()
    alternate_bytes = json_bytes({"sceneSchemaVersion": 1, "objects": [item.as_data() for item in items]})
    snapshot.write_bytes(alternate_bytes)
    required = staged.required | {_SNAPSHOT.as_posix()}
    # A checkpoint made against another authored layout or different collision/
    # render asset bytes may not restore even when its project ID still matches.
    closure = set()
    for obj in (*staged.objects, *items):
        path = f"resource/models/{obj.model}.gm"
        closure.add(path)
        textures, _ = gm_info(stage / path)
        closure.update(textures)
    required.update(closure)
    fingerprint = hashlib.sha256(json_bytes([
        "windsbay-static-pair-checkpoint-layout-v1", staged.id,
        [item.as_data() for item in staged.objects], [item.as_data() for item in items],
        [[path, _hash_file(stage / path)[0]] for path in sorted(closure)],
    ])).hexdigest()
    (stage / MANIFEST).write_bytes(json_bytes({**staged.manifest, "requiredResources": sorted(required)}))
    generated = _RUNTIME.read_text(encoding="ascii")
    marker = "// WB_PAIR_OBJECT_LISTS"
    if generated.count(marker) != 1:
        raise ProjectError("Invalid scene-pair runtime list marker.")
    generated = generated.replace(marker, "\n\n".join((
        f'string WBEditorScenePairProject() {{ return "{staged.id}"; }}',
        f'string WBEditorScenePairLayout() {{ return "{fingerprint}"; }}',
        _build_list("Primary", staged.objects), _build_list("Alternate", items),
    )))
    (stage / "program/editor_objects.c").write_text(generated, encoding="ascii", newline="\n")
    return hashlib.sha256(alternate_bytes).hexdigest()
