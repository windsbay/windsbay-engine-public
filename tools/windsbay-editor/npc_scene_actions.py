"""Authorize exact NPC-to-object toggles for the native interaction event."""
from project_model import (
    ProjectError, check_version, exact_fields, existing, json_bytes,
    locked_project, parse_object, read_json, replace_bytes, require_plain,
)
from scene_bindings import descriptors

NPC_ACTION_PATH = "resource/interactions/windsbay.npc-actions.json"
MAX_NPC_ACTIONS = 16


def _parse(row, objects, describe):
    if not isinstance(row, dict):
        raise ProjectError("An NPC action must be an object.")
    exact_fields(row, {"npc", "object", "position", "yawDegrees", "scale", "seconds"}, NPC_ACTION_PATH)
    actor = objects.get(row["npc"]) if isinstance(row["npc"], str) else None
    target = objects.get(row["object"]) if isinstance(row["object"], str) else None
    if actor is None or not actor.clip or describe(actor)[4] is None:
        raise ProjectError("NPC action requires the exact ID of a bound, interactive NPC patrol.")
    if target is None or target.clip:
        raise ProjectError("NPC action target must be an existing static object (no animation clip).")
    pose = parse_object(dict(id=target.id, model=target.model, position=row["position"],
                            yawDegrees=row["yawDegrees"], scale=row["scale"]))
    seconds = row["seconds"]
    if type(seconds) not in (int,float) or not .1 <= seconds <= 60:
        raise ProjectError("NPC action duration must be from 0.1 to 60 seconds.")
    return {**row, "position":[pose.x,pose.y,pose.z], "yawDegrees":pose.yaw,
            "scale":pose.scale, "seconds":float(seconds)}


def read_npc_actions(root, objects, describe=None):
    path = root / NPC_ACTION_PATH
    if not existing(path.parent):
        return ()
    require_plain(root / "resource", directory=True)
    require_plain(path.parent, directory=True)
    if not existing(path):
        return ()
    data, _ = read_json(path)
    check_version(data, "npcActionSchemaVersion")
    exact_fields(data, {"npcActionSchemaVersion", "actions"}, NPC_ACTION_PATH)
    rows = data["actions"]
    if not isinstance(rows, list) or len(rows) > MAX_NPC_ACTIONS:
        raise ProjectError(f"At most {MAX_NPC_ACTIONS} NPC actions are supported.")
    indexed = {obj.id:obj for obj in objects}
    describe = describe or (lambda actor: descriptors(root, actor))
    result = tuple(sorted((_parse(row, indexed, describe) for row in rows), key=lambda row:row["object"]))
    if len({row["object"] for row in result}) != len(result):
        raise ProjectError("Only one NPC can control a given static object.")
    return result


def require_action_budget(trigger_actions, npc_actions):
    from scene_actions import MAX_ACTIONS
    if len(trigger_actions) + 2 * len(npc_actions) > MAX_ACTIONS:
        raise ProjectError(f"Combined trigger and NPC actions exceed {MAX_ACTIONS} native slots.")
    # Mixing independent owners on one target would leave the next toggle
    # ambiguous after zone events. Require an unambiguous owner instead.
    trigger_targets = {row["object"] for row in trigger_actions}
    if any(row["object"] in trigger_targets for row in npc_actions):
        raise ProjectError("A static object cannot be controlled by both a trigger and an NPC.")


def action_choices(project):
    from scene_actions import read_scene_actions
    from scene_bindings import staged_descriptions
    from scene_triggers import read_scene_triggers

    project.require_editable()
    actions = read_scene_actions(project.root, read_scene_triggers(project.root), project.objects)
    reserved = {action["object"] for action in actions}
    registry = {}
    describe = staged_descriptions(project.root)
    for actor in project.objects:
        if actor.clip:
            try:
                if npc := describe(actor)[4]:
                    registry[actor.id] = (npc.cue if hasattr(npc, "cue") else npc[3])
            except (OSError, ValueError, KeyError, TypeError):
                # The shared scene preflight explains broken bindings separately.
                continue
    return registry, tuple(obj for obj in project.objects if not obj.clip and obj.id not in reserved)


def _write_actions(path, actions):
    had = existing(path)
    path.parent.mkdir(exist_ok=True)
    require_plain(path.parent, directory=True)
    content = json_bytes(dict(npcActionSchemaVersion=1, actions=[actions[k] for k in sorted(actions)]))
    if not had or path.read_bytes() != content:
        replace_bytes(path, content, exclusive=not had)


def _require_same_row(actions, target, expected):
    if expected is not None and actions.get(target) != expected:
        raise ProjectError("This NPC action changed on disk. Reload the list and try again.")


def configure_npc_action(project, row, replace_existing=False, *, expected=None):
    from scene_actions import read_scene_actions
    from scene_triggers import read_scene_triggers
    project.require_editable()
    path = project.root / NPC_ACTION_PATH
    with locked_project(project.root):
        saved = type(project)(project.root)
        saved.require_editable()
        require_plain(saved.root / "resource", directory=True)
        actions = {r["object"]:r for r in read_npc_actions(saved.root, saved.objects)}
        action = _parse(row, {obj.id:obj for obj in saved.objects}, lambda actor: descriptors(saved.root, actor))
        target = action["object"]
        _require_same_row(actions, target, expected)
        if (target in actions) != replace_existing:
            if target in actions:
                raise ProjectError("This object already has an NPC action. Use --replace-existing.")
            raise ProjectError("There is no NPC action for this object to replace.")
        actions[target] = action
        require_action_budget(read_scene_actions(saved.root, read_scene_triggers(saved.root), saved.objects),
                              actions.values())
        _write_actions(path, actions)
    return dict(resource=NPC_ACTION_PATH, action=action)


def remove_npc_action(project, target, *, expected=None):
    project.require_editable()
    path = project.root / NPC_ACTION_PATH
    with locked_project(project.root):
        saved = type(project)(project.root)
        saved.require_editable()
        actions = {r["object"]:r for r in read_npc_actions(saved.root, saved.objects)}
        _require_same_row(actions, target, expected)
        if target not in actions:
            raise ProjectError("There is no NPC action for this object to remove.")
        removed = actions.pop(target)
        # Keep a versioned empty descriptor; removal never touches scene objects.
        _write_actions(path, actions)
    return dict(resource=NPC_ACTION_PATH, removed=removed)
