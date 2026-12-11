"""Author and compile reusable 3D trigger zones for native editor scenes."""

import re
from pathlib import Path
from project_model import (
    EXTENSION, MANIFEST, ProjectError, check_version, exact_fields, existing, json_bytes,
    locked_project, read_json, replace_bytes, require_plain,
)

TRIGGER_PATH = "resource/triggers/windsbay.triggers.json"
OBSERVER_PATH = "resource/triggers/windsbay.observer.json"
MAX_TRIGGERS = 16
_IDENTIFIER = re.compile(r"[a-z][a-z0-9_-]{0,47}")


def parse_trigger(row):
    if not isinstance(row,dict):
        raise ProjectError("A trigger must be an object.")
    fields = {"id","cue","minimum","maximum","mode"}
    exact_fields(row,fields | ({"dwellMs"} if "dwellMs" in row else set()),"trigger")
    if "dwellMs" in row:
        delay = row["dwellMs"]
        if row["mode"] != "edges" or type(delay) is not int or not 250 <= delay <= 5000:
            raise ProjectError("Dwell requires position-observed edges mode and a whole 250..5000 ms.")
    if any(not isinstance(row[k],str) or not _IDENTIFIER.fullmatch(row[k]) for k in ("id","cue")):
        raise ProjectError("Use lowercase trigger and cue IDs (letters, digits, _ or -).")
    if row["mode"] not in ("edges","once","use-toggle"):
        raise ProjectError("Trigger mode must be edges, once or use-toggle.")
    lo, hi = row["minimum"], row["maximum"]
    for corner in (lo,hi):
        if (not isinstance(corner,list) or len(corner)!=3 or
                any(type(n) not in (int,float) or not -1000<=n<=1000 for n in corner)):
            raise ProjectError("Trigger corners require finite XYZ coordinates within -1000..1000.")
    if any(b-a<.01 for a,b in zip(lo,hi)):
        raise ProjectError("Each trigger maximum must exceed its minimum by at least 0.01.")
    return {**row,"minimum":list(map(float,lo)),"maximum":list(map(float,hi))}


def _validate_use_overlap(zones):
    use = [zone for zone in zones if zone["mode"] == "use-toggle"]
    for i, first in enumerate(use):
        for second in use[i + 1:]:
            # Closed bounds share a face at equality. Leave a small margin
            # beyond generated decimal rounding and native float precision.
            if all(a <= b + .00025 and c <= d + .00025 for a,b,c,d in zip(
                    first["minimum"],second["maximum"],second["minimum"],first["maximum"],strict=True)):
                raise ProjectError(f"Use zones must not touch or overlap: {first['id']}, {second['id']}.")


def require_stock_trigger_context(root, *, purpose="Use-toggle zones"):
    if existing(root / EXTENSION):
        raise ProjectError(f"{purpose} require stock Interact ownership without a custom extension.")
    _require_stock_trigger_scaffold(root, purpose=purpose)


def _require_stock_trigger_scaffold(root, *, purpose):
    from scene_camera import _AUTHORED_VIEW, _DEFAULT_GLOBALS, _DEFAULT_VIEW, _MARKED_GLOBALS
    from scene_input import read_input, runtime_input_script
    if read_json(root / MANIFEST)[0].get("entry") != "editor_scene.c":
        raise ProjectError(f"{purpose} require the stock editor_scene.c entry.")
    runtime_input_script(root,read_input(root) or {"inputSchemaVersion":1,"interact":"E","forward":"W"})
    template = Path(__file__).with_name("template")
    world = root / "program/editor_world.c"
    environment = root / "program/editor_environment.c"
    require_plain(world)
    require_plain(environment)
    text = world.read_text(encoding="utf-8-sig")
    # Also accept the exact stock world with generated authored-camera values.
    if text.count(_AUTHORED_VIEW) == 1 and len(_MARKED_GLOBALS.findall(text)) == 1:
        text = _MARKED_GLOBALS.sub(_DEFAULT_GLOBALS,text).replace(_AUTHORED_VIEW,_DEFAULT_VIEW)
    if text != (template / "program/editor_world.c").read_text(encoding="utf-8-sig"):
        raise ProjectError(f"{purpose} require the stock editor world.")
    approved = {(template / "program/editor_environment.c").read_text(encoding="utf-8-sig"),
                "int EditorLoadEnvironment() { return 1; }\n",
                "int EditorLoadEnvironment() { return EditorAddWater(); }\n"}
    if environment.read_text(encoding="utf-8-sig") not in approved:
        raise ProjectError(f"{purpose} require a stock editor environment.")


def validate_use_context(root, zones, objects, *, describe=None):
    if not any(zone["mode"] == "use-toggle" for zone in zones):
        return
    require_stock_trigger_context(root)
    from scene_bindings import descriptors
    describe = describe or (lambda item: descriptors(root,item))
    if any(item.clip and describe(item)[4] is not None for item in objects):
        raise ProjectError("Use-toggle zones cannot share stock Interact with an authored NPC patrol.")


def read_scene_triggers(root):
    path = root/TRIGGER_PATH
    if not existing(path.parent):
        return ()
    require_plain(root/"resource",directory=True)
    require_plain(path.parent,directory=True)
    if not existing(path):
        return ()
    document,_ = read_json(path)
    check_version(document,"triggerSchemaVersion")
    exact_fields(document,{"triggerSchemaVersion","zones"},TRIGGER_PATH)
    rows = document["zones"]
    if not isinstance(rows,list) or len(rows)>MAX_TRIGGERS:
        raise ProjectError(f"At most {MAX_TRIGGERS} trigger zones are supported.")
    zones = tuple(sorted(map(parse_trigger,rows),key=lambda row:row["id"]))
    if len({zone["id"] for zone in zones})!=len(zones):
        raise ProjectError("Trigger zone IDs must be unique.")
    _validate_use_overlap(zones)
    return zones


def configure_trigger(project, row, replace_existing=False):
    project.require_editable()
    zone = parse_trigger(row)
    path = project.root/TRIGGER_PATH
    with locked_project(project.root):
        require_plain(project.root/"resource",directory=True)
        had_descriptor = existing(path)
        zones = {item["id"]:item for item in read_scene_triggers(project.root)}
        present = zone["id"] in zones
        if present!=replace_existing:
            if present:
                raise ProjectError("A trigger with this ID already exists. Use --replace-existing.")
            raise ProjectError("There is no trigger with this ID to replace.")
        zones[zone["id"]] = zone
        if len(zones)>MAX_TRIGGERS:
            raise ProjectError(f"At most {MAX_TRIGGERS} trigger zones are supported.")
        path.parent.mkdir(exist_ok=True)
        require_plain(path.parent,directory=True)
        ordered = [zones[key] for key in sorted(zones)]
        _validate_use_overlap(ordered)
        if any(item["mode"] == "use-toggle" for item in ordered):
            validate_use_context(project.root,ordered,type(project)(project.root).objects)
        # A once-only replacement cannot orphan an existing exit action.
        from scene_actions import read_scene_actions
        read_scene_actions(project.root,ordered,project.objects)
        from scene_audio import read_scene_audio
        read_scene_audio(project.root,ordered,project.objects)
        from scene_clip_transitions import resolve_transitions
        resolve_transitions(project.root,project.objects,zones=ordered)
        content = json_bytes(dict(triggerSchemaVersion=1,zones=ordered))
        if not had_descriptor or path.read_bytes()!=content:
            replace_bytes(path,content,exclusive=not had_descriptor)
    return dict(resource=TRIGGER_PATH,zone=zone)


def _observer_index(npc_id, objects, describe):
    # Clip slots are allocated in scene order, including non-patrolling clips.
    for index, item in enumerate(item for item in objects if item.clip):
        if item.id == npc_id and describe(item)[4] is not None:
            return index
    raise ProjectError(f"Trigger observer {npc_id!r} must be an existing object with an authored NPC patrol.")


def read_trigger_observer(root, objects, describe=None):
    path = root / OBSERVER_PATH
    if existing(path.parent):
        require_plain(root / "resource", directory=True)
        require_plain(path.parent, directory=True)
    if not existing(path):
        return "external", None, None
    data, _ = read_json(path)
    check_version(data, "observerSchemaVersion")
    exact_fields(data, {"observerSchemaVersion", "mode", "npc"}, OBSERVER_PATH)
    if data["mode"] == "external" and data["npc"] is None:
        return "external", None, None
    npc_id = data["npc"]
    if data["mode"] != "npc" or not isinstance(npc_id, str) or not _IDENTIFIER.fullmatch(npc_id):
        raise ProjectError("Invalid trigger observer: select external or an exact NPC object ID.")
    if describe is None:
        from scene_bindings import descriptors
        describe = lambda obj: descriptors(root, obj)
    return "npc", npc_id, _observer_index(npc_id, objects, describe)


def configure_trigger_observer(project, npc_id):
    from project_model import Project
    from scene_bindings import descriptors
    project.require_editable()
    path = project.root / OBSERVER_PATH
    with locked_project(project.root):
        saved = Project(project.root)
        saved.require_editable()
        require_plain(project.root / "resource", directory=True)
        if existing(path.parent):
            require_plain(path.parent, directory=True)
        if npc_id is not None:
            if not _IDENTIFIER.fullmatch(npc_id):
                raise ProjectError("Use an exact lowercase NPC object ID.")
            _observer_index(npc_id, saved.objects, lambda item: descriptors(saved.root, item))
        mode = "external" if npc_id is None else "npc"
        data = json_bytes(dict(observerSchemaVersion=1, mode=mode, npc=npc_id))
        if existing(path) or npc_id is not None:
            had = existing(path)
            if had:
                require_plain(path)
            if not had or path.read_bytes() != data:
                path.parent.mkdir(exist_ok=True)
                replace_bytes(path, data, exclusive=not had)
    return dict(mode=mode, npc=npc_id)


def trigger_script_calls(zones, observer_index=None):
    if not zones:
        return ()
    lines = []
    for row in zones:
        coordinates = ", ".join(f"{n:.8f}" for n in (*row["minimum"],*row["maximum"]))
        lines.append(f'    WBEditorAddTrigger("{row["id"]}", "{row["cue"]}", {coordinates}, '
                     f'{("edges","once","use-toggle").index(row["mode"])});')
        if "dwellMs" in row:
            lines.append(f'    WBEditorSetTriggerDwell({row["dwellMs"] / 1000:.3f});')
    if any("dwellMs" in row for row in zones):
        lines.append('    SetEventHandler("frame", "WBEditorTickDwell", 0);')
    event = "WindsBayEditorTriggerPosition"
    if observer_index is not None:
        event = "WBInternalEditorNPCPosition"
        lines.append(f"    wbEditorTriggerNPCSlot = {observer_index + 1};")
    if any(row["mode"] != "use-toggle" for row in zones):
        lines.append(f'    SetEventHandler("{event}", "WBEditorReadTriggerPosition", 0);')
    if any(row["mode"] == "use-toggle" for row in zones):
        lines.append('    SetEventHandler("WindsBayEditorRequestInteract", "WBEditorReadUseToggle", 0);')
    return tuple(lines)


# Included in the generated native object script only when the project
# has trigger zones. No changes to the runtime executable are needed.
TRIGGER_RUNTIME = """
int wbTriggerCount;
int wbTriggerSampling;
string wbTriggerId[16];
string wbTriggerCue[16];
float wbTriggerMinX[16];
float wbTriggerMinY[16];
float wbTriggerMinZ[16];
float wbTriggerMaxX[16];
float wbTriggerMaxY[16];
float wbTriggerMaxZ[16];
int wbTriggerOnce[16];
int wbTriggerInside[16];
int wbTriggerFired[16];

void WBEditorAddTrigger(string id, string cue, float ax, float ay, float az,
                       float bx, float by, float bz, int once)
{
    int slot;
    if (wbTriggerCount >= 16) return;
    slot = wbTriggerCount;
    wbTriggerId[slot] = id;
    wbTriggerCue[slot] = cue;
    wbTriggerMinX[slot] = ax;
    wbTriggerMinY[slot] = ay;
    wbTriggerMinZ[slot] = az;
    wbTriggerMaxX[slot] = bx;
    wbTriggerMaxY[slot] = by;
    wbTriggerMaxZ[slot] = bz;
    wbTriggerOnce[slot] = once;
    wbTriggerCount++;
}

void WBEditorReadTriggerPosition()
{
    int slot;
    int inside;
    int valid;
    float x;
    float y;
    float z;
    x = GetEventData();
    y = GetEventData();
    z = GetEventData();
    // Reject invalid/nonfinite samples and prevent nested trigger callbacks
    // from starting a second scan halfway through the first position.
    if (wbTriggerSampling != 0) return;
    valid = 0;
    if (x >= -10000.0 && x <= 10000.0 && y >= -10000.0 && y <= 10000.0 &&
        z >= -10000.0 && z <= 10000.0)
        valid = 1;
    if (valid == 0) return;
    wbTriggerSampling = 1;
    for (slot = 0; slot < wbTriggerCount; slot++)
    {
        if (wbTriggerOnce[slot] == 0 || wbTriggerFired[slot] == 0)
        {
            inside = 0;
            if (x >= wbTriggerMinX[slot] && x <= wbTriggerMaxX[slot] &&
                y >= wbTriggerMinY[slot] && y <= wbTriggerMaxY[slot] &&
                z >= wbTriggerMinZ[slot] && z <= wbTriggerMaxZ[slot])
                inside = 1;
            if (inside != wbTriggerInside[slot])
            {
                wbTriggerInside[slot] = inside;
                if (inside != 0)
                {
                    wbTriggerFired[slot] = 1;
                    Event("WindsBayEditorTrigger", "sss", wbTriggerId[slot], wbTriggerCue[slot], "enter");
                }
                else
                    Event("WindsBayEditorTrigger", "sss", wbTriggerId[slot], wbTriggerCue[slot], "exit");
            }
        }
    }
    wbTriggerSampling = 0;
}
"""

_USE_RUNTIME = """
// Exactly one stock Interact edge toggles the containing use-only volume.
// Automatic samples never examine toggle state, reusing the normal lifecycle
// reset for both kinds. An ambiguous hit or recursive request does nothing.
void WBEditorReadUseToggle()
{
    int slot;
    int match;
    int valid;
    float x;
    float y;
    float z;
    x = GetEventData();
    y = GetEventData();
    z = GetEventData();
    if (wbTriggerSampling != 0) return;
    valid = 0;
    if (x >= -10000.0 && x <= 10000.0 && y >= -10000.0 && y <= 10000.0 &&
        z >= -10000.0 && z <= 10000.0)
        valid = 1;
    if (valid == 0) return;
    match = -1;
    for (slot = 0; slot < wbTriggerCount; slot++)
    {
        if (wbTriggerOnce[slot] == 2 &&
            x >= wbTriggerMinX[slot] && x <= wbTriggerMaxX[slot] &&
            y >= wbTriggerMinY[slot] && y <= wbTriggerMaxY[slot] &&
            z >= wbTriggerMinZ[slot] && z <= wbTriggerMaxZ[slot])
        {
            if (match >= 0) return;
            match = slot;
        }
    }
    if (match < 0) return;
    wbTriggerSampling = 1;
    wbTriggerInside[match] = 1 - wbTriggerInside[match];
    if (wbTriggerInside[match] != 0)
        Event("WindsBayEditorTrigger", "sss", wbTriggerId[match], wbTriggerCue[match], "enter");
    else Event("WindsBayEditorTrigger", "sss", wbTriggerId[match], wbTriggerCue[match], "exit");
    wbTriggerSampling = 0;
}
"""


# Present only when a descriptor opts in. Existing authored projects keep the
# exact legacy script, and these helpers also compose with use-only zones.
_DWELL_RUNTIME = """
float wbDwellRequired[16];
float wbDwellElapsed[16];
float wbDwellAge[16];
int wbDwellTracking[16];

void WBEditorClearDwellSample(int slot)
{
    wbDwellElapsed[slot] = 0.0;
    wbDwellAge[slot] = 0.0;
    wbDwellTracking[slot] = 0;
}

void WBEditorResetDwellPending()
{
    int slot;
    for (slot = 0; slot < wbTriggerCount; slot++)
        WBEditorClearDwellSample(slot);
}

void WBEditorResetDwellSlots()
{
    int slot;
    WBEditorResetDwellPending();
    for (slot = 0; slot < wbTriggerCount; slot++)
        wbDwellRequired[slot] = 0.0;
}

void WBEditorSetTriggerDwell(float seconds)
{
    if (wbTriggerCount <= 0) return;
    wbDwellRequired[wbTriggerCount - 1] = seconds;
}

void WBEditorAdvanceDwell(float seconds)
{
    int slot;
    // Do not infer continuous occupancy across invalid or long frames.
    int valid;
    valid = 0;
    if (seconds > 0.0 && seconds <= 0.15) valid = 1;
    if (valid == 0)
    {
        WBEditorResetDwellPending();
        return;
    }
    for (slot = 0; slot < wbTriggerCount; slot++)
    {
        if (wbDwellTracking[slot] != 0)
        {
            wbDwellAge[slot] = wbDwellAge[slot] + seconds;
            if (wbDwellAge[slot] > 0.15) WBEditorClearDwellSample(slot);
        }
    }
}

void WBEditorTickDwell()
{
    WBEditorAdvanceDwell(GetDeltaTime() * 0.001);
}

int WBEditorQualifyDwell(int slot, int inside)
{
    if (wbDwellRequired[slot] <= 0.0) return inside;
    if (inside == 0)
    {
        WBEditorClearDwellSample(slot);
        return 0;
    }
    // A confirmed enter survives a sampling gap until a confirmed exit.
    if (wbTriggerInside[slot] != 0) return 1;
    if (wbDwellTracking[slot] == 0)
    {
        wbDwellTracking[slot] = 1;
        wbDwellAge[slot] = 0.0;
        return 0;
    }
    // Only the fresh position sample may certify the age. Repeated samples in
    // one frame consume zero extra time and cannot launch an early enter.
    wbDwellElapsed[slot] = wbDwellElapsed[slot] + wbDwellAge[slot];
    wbDwellAge[slot] = 0.0;
    if (wbDwellElapsed[slot] < wbDwellRequired[slot]) return 0;
    WBEditorClearDwellSample(slot);
    return 1;
}
"""


def compile_trigger_runtime(zones):
    script = TRIGGER_RUNTIME
    if any("dwellMs" in zone for zone in zones):
        script = script.replace("void WBEditorReadTriggerPosition()",
                                _DWELL_RUNTIME + "\nvoid WBEditorReadTriggerPosition()").replace(
            "    if (valid == 0) return;",
            "    if (valid == 0) { WBEditorResetDwellPending(); return; }",
        ).replace("            if (inside != wbTriggerInside[slot])",
                  "            inside = WBEditorQualifyDwell(slot, inside);\n"
                  "            if (inside != wbTriggerInside[slot])")
    if not any(zone["mode"] == "use-toggle" for zone in zones):
        return script
    # The stock VM does not accept nested grouped booleans. Keep the
    # unchanged automatic edge semantics in a small gated helper instead.
    guard = """
int WBEditorAutoTriggerEnabled(int slot)
{
    if (wbTriggerOnce[slot] == 2) return 0;
    if (wbTriggerOnce[slot] == 0 || wbTriggerFired[slot] == 0) return 1;
    return 0;
}
"""
    filtered = script.replace(
        "if (wbTriggerOnce[slot] == 0 || wbTriggerFired[slot] == 0)",
        "if (WBEditorAutoTriggerEnabled(slot) != 0)",
    )
    return filtered.replace("void WBEditorReadTriggerPosition()",guard+"\nvoid WBEditorReadTriggerPosition()") + _USE_RUNTIME
