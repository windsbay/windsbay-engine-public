"""Validate project-local material presets and baked animation clips."""

import math
from pathlib import Path
import re
from typing import NamedTuple


MASK50_TECHNIQUE = "windsbaymask50"


def scene_uses_mask50(project):
    from project_model import read_json
    # Look only at the actual bound materials in the current draft/snapshot.
    for name in {obj.material for obj in project.objects if obj.material}:
        material, _ = read_json(project.root / binding_path("material", name))
        technique = material.get("technique") if isinstance(material, dict) else None
        if isinstance(technique, str) and technique.casefold() == MASK50_TECHNIQUE:
            return True
    return False


_TECHNIQUE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,47}")
_RUNTIME = Path(__file__).with_name("scene_bindings.c")
_MAX_FRAMES = 128


def binding_path(kind, name):
    directory = "materials" if kind == "material" else "animations"
    return f"resource/{directory}/{name}.{kind}.json"


def clip_rig(data):
    from project_model import ProjectError, validate_resource

    if "rig" not in data and "animation" not in data:
        return None
    rig = validate_resource(data.get("rig"))
    animation = data.get("animation")
    if (not rig.startswith("resource/animations/") or not rig.lower().endswith(".glb") or
            type(animation) is not int or animation < 0):
        raise ProjectError("Для скелетного клипа нужны GLB в resource/animations и индекс анимации.")
    return rig, animation


_EVENT_ID = re.compile(r"[a-z][a-z0-9_-]{0,47}")
_MAX_EVENTS_PER_CLIP = 64
_MAX_SCENE_EVENTS = 256


def clip_events(data, frame_count):
    from project_model import ProjectError

    events = data.get("events", [])
    if not isinstance(events, list) or len(events) > _MAX_EVENTS_PER_CLIP:
        raise ProjectError("В клипе допустимо до 64 событий.")
    result = []
    for row in events:
        if not isinstance(row, dict) or set(row) != {"frame", "id"}:
            raise ProjectError("Событие клипа требует поля frame и id.")
        frame, name = row["frame"], row["id"]
        if (type(frame) is not int or not 0 <= frame < frame_count or
                not isinstance(name, str) or not _EVENT_ID.fullmatch(name)):
            raise ProjectError("Событие клипа вне кадров или с недопустимым id.")
        result.append((frame,name))
    if len(set(result)) != len(result):
        raise ProjectError("Повтор события на том же кадре.")
    # Stable order for multiple distinct cues on the same frame.
    return tuple(sorted(result, key=lambda row: row[0]))


class NpcWaypointRoute(NamedTuple):
    waypoints: tuple
    radius: float
    cue: str


def npc_number(value, lower, upper):
    return type(value) in (float, int) and lower <= value <= upper


def parse_waypoint_route(data):
    from project_model import ProjectError

    rows, radius, cue = (data[key] for key in ("waypoints", "radius", "cue"))
    if (not isinstance(rows,list) or not 2 <= len(rows) <= 8 or not npc_number(radius,.2,5) or
            not isinstance(cue,str) or not _EVENT_ID.fullmatch(cue)):
        raise ProjectError("Патруль NPC: нужно 2–8 точек, радиус 0,2–5 и корректный ID события.")
    waypoints = []
    previous = (0,0)
    for i, row in enumerate(rows,1):
        if not isinstance(row,list) or len(row)!=4:
            raise ProjectError(f"Точка NPC {i}: нужны X, Z, время движения и время остановки.")
        x,z,travel,hold = row
        if not (npc_number(x,-16,16) and npc_number(z,-16,16) and npc_number(travel,.5,60)
                and npc_number(hold,0,30) and math.hypot(x-previous[0],z-previous[1])>=.05):
            raise ProjectError(f"Точка NPC {i}: X/Z от −16 до 16, движение 0,5–60 с, остановка 0–30 с, "
                               "расстояние от предыдущей точки не менее 0,05.")
        angle = math.atan2(x-previous[0],z-previous[1])
        waypoints.append((x,z,travel,hold,angle))
        previous=(x,z)
    if previous!=(0,0) or sum(row[2]+row[3] for row in waypoints)>120:
        raise ProjectError("Маршрут NPC должен вернуться в X/Z = 0/0 и занимать не более 120 секунд.")
    return NpcWaypointRoute(tuple(waypoints),radius,cue)


def clip_npc(descriptor):
    from project_model import ProjectError

    if "npc" not in descriptor:
        return None
    data = descriptor["npc"]
    if isinstance(data,dict) and set(data)=={"waypoints","radius","cue"}:
        return parse_waypoint_route(data)
    if not isinstance(data, dict) or set(data) != {"offsetXZ", "seconds", "radius", "cue"}:
        raise ProjectError("NPC требует offsetXZ, seconds, radius и cue")
    offset, pace, radius, cue = (data[key] for key in ("offsetXZ", "seconds", "radius", "cue"))
    if (not isinstance(offset, list) or len(offset) != 2 or not all(npc_number(x, -16, 16) for x in offset) or
            math.hypot(*offset) < .05 or not npc_number(pace, .5, 60) or not npc_number(radius, .2, 5) or
            not isinstance(cue, str) or not _EVENT_ID.fullmatch(cue)):
        raise ProjectError("Некорректный диапазон или событие NPC")
    return tuple(offset), pace, radius, cue


def configure_npc(project, clip_id, config):
    """Update an existing frame clip; never rewrite the scene or its source GM."""
    from project_model import BASENAME, ProjectError, json_bytes, locked_project, read_json, replace_bytes
    from resource_index import descriptor

    project.require_editable()
    if not isinstance(clip_id, str) or not BASENAME.fullmatch(clip_id):
        raise ProjectError("Некорректный id клипа NPC")
    relative = binding_path("clip", clip_id)
    if relative not in project.resources:
        raise ProjectError("Сначала добавь клип в каталог проекта")
    path = project.root / relative
    with locked_project(project.root):
        descriptor(path, "clip")
        data, _ = read_json(path)
        # Reuse the same validator as catalog and the runtime exporter.
        updated = {**data, "npc": config}
        clip_npc(updated)
        replace_bytes(path, json_bytes(updated))
    return {"clip": clip_id, "npc": config}


def material_references(name, material):
    from project_model import ProjectError, exact_fields, validate_resource
    from material_profiles import material_diffuse

    relative = binding_path("material", name)
    diffuse = material_diffuse(material)
    exact_fields({k: v for k, v in material.items() if k != "diffuse"},
                 {"schemaVersion", "id", "technique", "resource"}, relative)
    technique = material["technique"]
    if material["id"] != name or not isinstance(technique, str) or not _TECHNIQUE.fullmatch(technique):
        raise ProjectError(f"Invalid material or technique ID: {relative}")
    source = validate_resource(material["resource"])
    if not source.startswith("resource/techniques/") or not source.endswith(".fx"):
        raise ProjectError(f"Material must reference an existing FX under resource/techniques: {relative}")
    return technique, diffuse, source


def validate_material_effect(root, source, technique):
    from project_model import ProjectError, require_plain

    effect = root
    for part in source.split("/")[:-1]:
        effect = effect / part
        require_plain(effect, directory=True)
    effect = root / source
    require_plain(effect)
    # A commented-out declaration is not a native renderer technique.
    code = re.sub(r"/\*.*?\*/|//[^\r\n]*", "", effect.read_text(encoding="utf-8-sig"), flags=re.S)
    if not re.search(rf"(?mi)^\s*technique\s+{technique}\b", code):
        raise ProjectError(f"FX {source} does not declare technique {technique}")


def validate_material_definition(root, name, material):
    from project_model import ProjectError
    from material_profiles import resolution

    technique, diffuse, source = material_references(name, material)
    validate_material_effect(root, source, technique)
    alpha_mask = technique.casefold() == MASK50_TECHNIQUE
    if alpha_mask and not diffuse:
        raise ProjectError("WindsBayMask50 needs low and high BC3 diffuse textures.")
    return technique, diffuse, source, resolution(root, diffuse, alpha_mask=alpha_mask) if diffuse else {}


def clip_references(name, clip):
    from project_model import BASENAME, ProjectError, check_version, exact_fields

    relative = binding_path("clip", name)
    exact_fields({key: value for key, value in clip.items() if key not in {"rig", "animation", "events", "npc"}},
                 {"schemaVersion", "id", "fps", "frames"}, relative)
    check_version(clip, "schemaVersion")
    frames, fps = clip["frames"], clip["fps"]
    if (clip["id"] != name or type(fps) is not int or not 1 <= fps <= 24 or
            not isinstance(frames, list) or not 2 <= len(frames) <= 16):
        raise ProjectError(f"Недопустимый клип: {relative}")
    for model in frames:
        if not isinstance(model, str) or not BASENAME.fullmatch(model):
            raise ProjectError(f"Недопустимое имя GM-кадра в {relative}")
    return frames, fps, clip_events(clip, len(frames)), clip_npc(clip), clip_rig(clip)


def descriptors(root, item, *, clip_document=None):
    from project_model import ProjectError, read_json, require_plain

    required = set()
    diffuse = None
    technique = "WindsBayQuay"
    frames, fps, events, npc = (), 0, (), None
    if item.material:
        relative = binding_path("material", item.material)
        material, _ = read_json(root / relative)
        technique, diffuse, source, _ = validate_material_definition(root, item.material, material)
        if diffuse:
            required.update(diffuse.values())
        required.update((relative, source))
    if item.clip:
        relative = binding_path("clip", item.clip)
        clip = clip_document if clip_document is not None else read_json(root / relative)[0]
        frames, fps, events, npc, rig = clip_references(item.clip, clip)
        for model in frames:
            path = f"resource/models/{model}.gm"
            require_plain(root / path)
            required.add(path)
        if rig is not None:
            if diffuse:
                raise ProjectError("DDS-пресет назначается на GM или клип с кадрами GM без GLB-привязки.")
            require_plain(root / rig[0])
            required.add(rig[0])
        required.add(relative)
    return technique, frames, fps, events, npc, required


def staged_descriptions(root):
    # This resolver belongs to one isolated staging pass; do not retain it in
    # a Project or reuse it after external assets can change.
    by_pair = {}

    def describe(item):
        key = item.material, item.clip
        if key not in by_pair:
            by_pair[key] = descriptors(root, item)
        return by_pair[key]

    return describe


def build_bindings(root, objects, aliases=None, *, describe=None, transitions=None):
    from project_model import ProjectError

    from scene_clip_transitions import resolve_transitions, TRANSITION_PATH

    aliases = aliases or {}
    describe = describe or (lambda item: descriptors(root,item))
    if transitions is None:
        transitions = resolve_transitions(root,objects,describe=describe)
    calls = {}
    required = {TRANSITION_PATH} if transitions else set()
    frame_count = 0
    event_count = 0
    for item in objects:
        if not (item.material or item.clip):
            continue
        technique, frames, fps, events, npc, dependencies = describe(item)
        alternate = transitions.get(item.id)
        alt_frames, alt_events = (), ()
        if alternate:
            zone, alt = alternate
            _, alt_frames, alt_fps, alt_events, _, alt_dependencies = describe(alt)
            required.update(alt_dependencies)
        frame_count += len(frames) + len(alt_frames)
        event_count += len(events) + len(alt_events)
        if event_count > _MAX_SCENE_EVENTS:
            raise ProjectError(f"Сцена поддерживает до {_MAX_SCENE_EVENTS} событий клипов")
        if frame_count > _MAX_FRAMES:
            raise ProjectError(f"Сцена поддерживает до {_MAX_FRAMES} дополнительных кадров клипов")
        required.update(dependencies)
        operations = []
        if item.material:
            operations.append(f'    WBEditorUseMaterial("{item.id}", "{item.material}", "{technique}");')
        if frames:
            x, y, z, yaw, scale = (f"{value:.8f}" for value in (item.x, item.y, item.z, math.radians(item.yaw), item.scale))
            operations.append(f'    WBEditorBeginClip("{item.id}", "{item.clip}", {fps});')
            for frame in frames:
                frame = aliases.get((item.material, frame), frame)
                operations.append(
                    f'    if (WBEditorAddClipFrame("{frame}", "{technique}", {x}, {y}, {z}, {yaw}, {scale}) == 0) return 0;')
            if isinstance(npc,NpcWaypointRoute):
                dx,dz,seconds,_,heading = npc.waypoints[0]
                operations.append(
                    f'    if (WBEditorBindNPC({x}, {y}, {z}, {scale}, {dx:.8f}, {dz:.8f}, '
                    f'{heading:.8f}, {seconds:.8f}, {npc.radius:.8f}, "{npc.cue}") == 0) return 0;')
                for dx,dz,travel,hold,heading in npc.waypoints:
                    operations.append(
                        f'    if (WBEditorAddNPCWaypoint({dx:.8f}, {dz:.8f}, {travel:.8f}, '
                        f'{hold:.8f}, {heading:.8f}) == 0) return 0;')
            elif npc:
                (dx, dz), seconds, radius, cue = npc
                heading = math.atan2(dx, dz)
                operations.append(
                    f'    if (WBEditorBindNPC({x}, {y}, {z}, {scale}, {dx:.8f}, {dz:.8f}, '
                    f'{heading:.8f}, {seconds:.8f}, {radius:.8f}, "{cue}") == 0) return 0;')
            for frame, name in events:
                operations.append(f'    if (WBEditorAddClipEvent({frame}, "{name}") == 0) return 0;')
            if alternate:
                operations.append(f'    WBEditorBeginAlternate("{zone}", "{alt.clip}", {alt_fps});')
                for frame in alt_frames:
                    model = aliases.get((item.material, frame), frame)
                    operations.append(
                        f'    if (WBEditorAddClipFrame("{model}", "{technique}", {x}, {y}, {z}, {yaw}, {scale}) == 0) return 0;')
                for frame, name in alt_events:
                    operations.append(f'    if (WBEditorAddClipEvent({frame}, "{name}") == 0) return 0;')
        calls[item.id] = operations
    return calls, required, frame_count > 0


def materialize_runtime(program):
    (program / _RUNTIME.name).write_bytes(_RUNTIME.read_bytes())
