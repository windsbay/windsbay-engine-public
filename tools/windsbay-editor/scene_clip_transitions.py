"""Native baked-clip alternatives on trigger edges or natural completion."""
from dataclasses import replace
from project_model import (
    BASENAME, ProjectError, check_version, exact_fields, existing, json_bytes,
    locked_project, read_json, replace_bytes, require_plain,
)

TRANSITION_PATH = "resource/animations/windsbay.transitions.json"


def read_rows(root):
    path = root / TRANSITION_PATH
    if not existing(path.parent):
        return ()
    require_plain(root / "resource", directory=True)
    require_plain(path.parent, directory=True)
    if not existing(path):
        return ()
    data, _ = read_json(path)
    check_version(data, "clipTransitionSchemaVersion")
    exact_fields(data, {"clipTransitionSchemaVersion", "transitions"}, TRANSITION_PATH)
    rows = data["transitions"]
    if not isinstance(rows,list) or len(rows) > 64:
        raise ProjectError("Expected at most 64 clip transitions.")
    for row in rows:
        if not isinstance(row,dict):
            raise ProjectError("A clip transition must be an object.")
        validate_row(row)
    if len({row["object"] for row in rows})!=len(rows):
        raise ProjectError("Each object can have only one clip transition.")
    return tuple(sorted(rows,key=lambda row:row["object"]))

 
def validate_row(row):
    fields = {"object","alternate"}
    if "onComplete" in row:
        exact_fields(row, fields | {"onComplete"}, TRANSITION_PATH)
        if row["onComplete"] is not True:
            raise ProjectError("Sequence requires onComplete: true, with no trigger.")
    else:
        fields.add("trigger")
        exact_fields(row, fields, TRANSITION_PATH)
    if any(not isinstance(row[k],str) or not BASENAME.fullmatch(row[k]) for k in fields):
        raise ProjectError("Use exact object, alternate clip and (for edges) trigger IDs.")


def resolve_transitions(root, objects, *, zones=None, rows=None, describe=None):
    from scene_bindings import descriptors
    from scene_triggers import read_scene_triggers

    if rows is None:
        rows = read_rows(root)
    if not rows:
        return {}
    if zones is None:
        zones = read_scene_triggers(root)
    modes = {row["id"]: row["mode"] for row in zones}
    indexed = {obj.id: obj for obj in objects}
    describe = describe or (lambda obj: descriptors(root, obj))
    result = {}
    for row in rows:
        obj = indexed.get(row["object"])
        if obj is None or not obj.clip:
            raise ProjectError(f"Transition object {row['object']} needs a bound default clip.")
        trigger = row.get("trigger", "")
        if trigger and modes.get(trigger) not in ("edges", "use-toggle"):
            raise ProjectError(f"Clip transition needs an existing edges or use-toggle trigger: {trigger}.")
        if obj.clip.casefold()==row["alternate"].casefold():
            raise ProjectError(f"Alternate clip must differ from the default for {obj.id}.")
        alt = replace(obj,clip=row["alternate"])
        try:
            if describe(obj)[4] is not None or describe(alt)[4] is not None:
                raise ProjectError("Patrol clips must keep the existing NPC route controller.")
        except (ValueError,OSError,KeyError,TypeError) as err:
            raise ProjectError(f"Clip transition for {obj.id}: {err}") from err
        result[obj.id]=(trigger,alt)
    return result


def configure_transition(project, object_id, trigger=None, alternate=None, *, remove=False, replace_existing=False, on_complete=False):
    from scene_bindings import build_bindings
    project.require_editable()
    root=project.root
    target=root/TRANSITION_PATH
    with locked_project(root):
        saved=type(project)(root)
        had=existing(target)
        rows={row["object"]: row for row in read_rows(root)}
        present=object_id in rows
        if remove:
            if not present:
                raise ProjectError("No matching clip transition to remove.")
            rows.pop(object_id)
        else:
            if present != replace_existing:
                raise ProjectError("Clip transition already exists; use --replace-existing." if present else "No matching clip transition to replace.")
            if on_complete and trigger is not None:
                raise ProjectError("Choose natural completion or a trigger, not both.")
            row=dict(object=object_id, alternate=alternate,
                     **({"onComplete": True} if on_complete else {"trigger":trigger}))
            validate_row(row)
            rows[object_id]=row
        ordered=tuple(rows[key] for key in sorted(rows))
        resolved=resolve_transitions(root,saved.objects,rows=ordered)
        # Reuse existing native combined pose and cue budgets on both states.
        build_bindings(root,saved.objects,transitions=resolved)
        from scene_audio import read_scene_audio
        from scene_triggers import read_scene_triggers
        # Reject removing/replacing the final reachable producer for a cue.
        read_scene_audio(root,read_scene_triggers(root),saved.objects,transitions=resolved)
        require_plain(root/"resource",directory=True)
        target.parent.mkdir(exist_ok=True)
        require_plain(target.parent,directory=True)
        content=json_bytes(dict(clipTransitionSchemaVersion=1,transitions=list(ordered)))
        if not had or target.read_bytes()!=content:
            replace_bytes(target,content,exclusive=not had)
    return dict(resource=TRANSITION_PATH,transitions=ordered)
