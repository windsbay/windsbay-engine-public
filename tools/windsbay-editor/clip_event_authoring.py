"""Author an existing baked stock clip's native frame markers safely."""
from project_export import _plain_path
from project_model import (
    BASENAME, Project, ProjectError, json_bytes, locked_project, read_json, replace_bytes,
)
from scene_audio import read_scene_audio
from scene_bindings import binding_path, build_bindings, clip_events, clip_references, descriptors
from scene_clip_transitions import resolve_transitions
from scene_triggers import read_scene_triggers, require_stock_trigger_context


def _edited(data, name, frames, operation, frame, destination):
    marker = {"frame": frame, "id": name}
    clip_events({"events": [marker]}, frames)
    events = list(data.get("events", []))
    if operation == "add":
        if marker in events:
            raise ProjectError("That marker already exists at the selected frame.")
        events.append(marker)
    elif operation in ("move", "remove"):
        if marker not in events:
            raise ProjectError("No matching marker with that exact frame and event ID.")
        index = events.index(marker)
        if operation == "remove":
            events.pop(index)
        else:
            moved = {"frame": destination, "id": name}
            if moved in events:
                raise ProjectError("That marker already exists at the destination frame.")
            clip_events({"events": [moved]}, frames)
            events[index] = moved
    else:
        raise ProjectError("Unsupported clip marker operation.")
    return {**data, "events": events}


def configure_clip_event(project, clip_id, event_id, operation, frame, destination=None, *, dry_run=False):
    project.require_editable()
    if project.dirty:
        raise ProjectError("Save the scene before editing a baked clip marker.")
    if not isinstance(clip_id, str) or not BASENAME.fullmatch(clip_id):
        raise ProjectError("Use an exact clip ID (letters, digits, underscore or hyphen).")
    if operation != "move" and destination is not None:
        raise ProjectError("Only a marker move has a destination frame.")
    root = project.root
    relative = binding_path("clip", clip_id)
    path = root / relative
    with locked_project(root):
        saved = Project(root)
        if saved.saved_data != project.saved_data:
            raise ProjectError("Saved scene changed since open; review the target clip again.")
        require_stock_trigger_context(root, purpose="Clip frame marker changes")
        _plain_path(path)
        data, raw = read_json(path)
        frames, _, _, _, _ = clip_references(clip_id, data)
        updated = _edited(data, event_id, len(frames), operation, frame, destination)
        _, _, events, _, _ = clip_references(clip_id, updated)
        def describe(item):
            return descriptors(root, item, clip_document=updated if item.clip == clip_id else None)
        zones = read_scene_triggers(root)
        transitions = resolve_transitions(root, saved.objects, zones=zones, describe=describe)
        build_bindings(root, saved.objects, transitions=transitions, describe=describe)
        try:
            read_scene_audio(root, zones, saved.objects, transitions=transitions, describe=describe)
        except (OSError, ValueError) as error:
            raise ProjectError(f"Clip marker edit would invalidate saved audio: {error}") from error
        owners = [
            {"id": obj.id,
             "states": (["default"] if obj.clip == clip_id else []) +
                       (["alternate"] if obj.id in transitions and transitions[obj.id][1].clip == clip_id else [])}
            for obj in saved.objects
            if obj.clip == clip_id or (obj.id in transitions and transitions[obj.id][1].clip == clip_id)
        ]
        if path.read_bytes() != raw:
            raise ProjectError("Clip changed on disk while reviewing the marker.")
        if not dry_run:
            replace_bytes(path, json_bytes(updated))
    return {"resource": relative, "operation": operation, "events": [{"frame": f, "id": n} for f,n in events],
            "usedBy": owners, "saved": not dry_run}

