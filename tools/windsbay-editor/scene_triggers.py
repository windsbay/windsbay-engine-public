"""Author and compile reusable 3D trigger zones for native editor scenes."""

import re
from project_model import (
    ProjectError, check_version, exact_fields, existing, json_bytes,
    locked_project, read_json, replace_bytes, require_plain,
)

TRIGGER_PATH = "resource/triggers/windsbay.triggers.json"
MAX_TRIGGERS = 16
_IDENTIFIER = re.compile(r"[a-z][a-z0-9_-]{0,47}")


def parse_trigger(row):
    if not isinstance(row,dict):
        raise ProjectError("A trigger must be an object.")
    exact_fields(row,{"id","cue","minimum","maximum","mode"},"trigger")
    if any(not isinstance(row[k],str) or not _IDENTIFIER.fullmatch(row[k]) for k in ("id","cue")):
        raise ProjectError("Use lowercase trigger and cue IDs (letters, digits, _ or -).")
    if row["mode"] not in ("edges","once"):
        raise ProjectError("Trigger mode must be edges or once.")
    lo, hi = row["minimum"], row["maximum"]
    for corner in (lo,hi):
        if (not isinstance(corner,list) or len(corner)!=3 or
                any(type(n) not in (int,float) or not -1000<=n<=1000 for n in corner)):
            raise ProjectError("Trigger corners require finite XYZ coordinates within -1000..1000.")
    if any(b-a<.01 for a,b in zip(lo,hi)):
        raise ProjectError("Each trigger maximum must exceed its minimum by at least 0.01.")
    return {**row,"minimum":list(map(float,lo)),"maximum":list(map(float,hi))}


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
        # A once-only replacement cannot orphan an existing exit action.
        from scene_actions import read_scene_actions
        read_scene_actions(project.root,ordered,project.objects)
        content = json_bytes(dict(triggerSchemaVersion=1,zones=ordered))
        if not had_descriptor or path.read_bytes()!=content:
            replace_bytes(path,content,exclusive=not had_descriptor)
    return dict(resource=TRIGGER_PATH,zone=zone)


def trigger_script_calls(zones):
    if not zones:
        return ()
    lines = []
    for row in zones:
        coordinates = ", ".join(f"{n:.8f}" for n in (*row["minimum"],*row["maximum"]))
        lines.append(f'    WBEditorAddTrigger("{row["id"]}", "{row["cue"]}", {coordinates}, '
                     f'{int(row["mode"]=="once")});')
    lines.append('    SetEventHandler("WindsBayEditorTriggerPosition", "WBEditorReadTriggerPosition", 0);')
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
