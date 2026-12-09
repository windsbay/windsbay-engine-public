"""Compile authored trigger actions into native interpolated scene transforms."""

import math
import re
from project_model import (
    ProjectError, check_version, exact_fields, existing, json_bytes,
    locked_project, parse_object, read_json, replace_bytes, require_plain,
)
from scene_triggers import read_scene_triggers

ACTION_PATH = "resource/triggers/windsbay.actions.json"
MAX_ACTIONS = 32
_FLAG = re.compile(r"[a-z][a-z0-9_-]{0,47}")


def parse_action(row, zones, objects):
    if not isinstance(row,dict):
        raise ProjectError("A scene action must be an object.")
    fields = {"trigger","phase","object","position","yawDegrees","scale","seconds"}
    exact_fields(row, fields | ({"requiresFlag"} if "requiresFlag" in row else set()), ACTION_PATH)
    if not isinstance(row["trigger"],str) or row["trigger"] not in zones:
        raise ProjectError("Scene action references an unknown trigger.")
    if row["phase"] not in ("enter","exit") or (row["phase"]=="exit" and zones[row["trigger"]]=="once"):
        raise ProjectError("Scene actions use enter/exit; a once zone has no exit action.")
    if "requiresFlag" in row:
        flag = row["requiresFlag"]
        if not isinstance(flag, str) or not _FLAG.fullmatch(flag):
            raise ProjectError("Action prerequisites require a lowercase flag ID of at most 48 characters.")
        if zones[row["trigger"]] != "edges":
            raise ProjectError("A prerequisite needs an edges trigger so a denied action can be retried.")
    obj = objects.get(row["object"]) if isinstance(row["object"],str) else None
    if obj is None or obj.clip:
        raise ProjectError("Scene action target must be an existing static scene object (no animation clip).")
    pose = parse_object(dict(id=obj.id,model=obj.model,position=row["position"],
                            yawDegrees=row["yawDegrees"],scale=row["scale"]))
    seconds = row["seconds"]
    if type(seconds) not in (int,float) or not .1<=seconds<=60:
        raise ProjectError("Scene action duration must be from 0.1 to 60 seconds.")
    return {**row,"position":[pose.x,pose.y,pose.z],"yawDegrees":pose.yaw,
            "scale":pose.scale,"seconds":float(seconds)}


def action_key(row):
    return row["trigger"],row["phase"],row["object"]


def read_scene_actions(root, zones, objects):
    path = root/ACTION_PATH
    if not existing(path.parent):
        return ()
    require_plain(root/"resource",directory=True)
    require_plain(path.parent,directory=True)
    if not existing(path):
        return ()
    document,_ = read_json(path)
    check_version(document,"actionSchemaVersion")
    exact_fields(document,{"actionSchemaVersion","actions"},ACTION_PATH)
    rows = document["actions"]
    if not isinstance(rows,list) or len(rows)>MAX_ACTIONS:
        raise ProjectError(f"At most {MAX_ACTIONS} trigger actions are supported.")
    modes = {zone["id"]:zone["mode"] for zone in zones}
    indexed = {obj.id:obj for obj in objects}
    actions = tuple(sorted((parse_action(row,modes,indexed) for row in rows),key=action_key))
    if len({action_key(action) for action in actions})!=len(actions):
        raise ProjectError("A trigger edge may move the same object only once.")
    return actions


def configure_scene_action(project, row, replace_existing=False):
    project.require_editable()
    path = project.root/ACTION_PATH
    with locked_project(project.root):
        require_plain(project.root/"resource",directory=True)
        require_plain(path.parent,directory=True)
        # Re-read the saved scene under the same lock used by normal saves.
        # This command changes only the action descriptor on disk.
        saved = type(project)(project.root)
        zones = read_scene_triggers(saved.root)
        had_descriptor = existing(path)
        actions = {action_key(item):item for item in read_scene_actions(saved.root,zones,saved.objects)}
        action = parse_action(row,{zone["id"]:zone["mode"] for zone in zones},{obj.id:obj for obj in saved.objects})
        key = action_key(action)
        if (key in actions)!=replace_existing:
            if key in actions:
                raise ProjectError("This trigger edge already moves this object. Use --replace-existing.")
            raise ProjectError("There is no matching scene action to replace.")
        actions[key] = action
        if len(actions)>MAX_ACTIONS:
            raise ProjectError(f"At most {MAX_ACTIONS} trigger actions are supported.")
        from npc_scene_actions import read_npc_actions, require_action_budget
        require_action_budget(actions.values(), read_npc_actions(saved.root, saved.objects))
        content = json_bytes(dict(actionSchemaVersion=1,actions=[actions[key] for key in sorted(actions)]))
        if not had_descriptor or path.read_bytes()!=content:
            replace_bytes(path,content,exclusive=not had_descriptor)
    return dict(resource=ACTION_PATH,action=action)


def scene_action_calls(actions, objects, npc_actions=()):
    from npc_scene_actions import require_action_budget
    require_action_budget(actions, npc_actions)
    if not actions and not npc_actions:
        return ()
    lines = []
    targets = {row["object"] for row in (*actions, *npc_actions)}
    for i, item in enumerate(objects):
        if item.id in targets:
            values = ", ".join(f"{n:.8f}" for n in (item.x,item.y,item.z,math.radians(item.yaw),item.scale))
            lines.append(f"    WBEditorInitActionPose({i}, {values});")
    slots = {item.id:i for i,item in enumerate(objects)}
    flags = any("requiresFlag" in row for row in actions)
    def initialize_condition(flag=""):
        if flags:
            lines.append(f'    WBEditorInitActionCondition("{flag}");')
    for row in actions:
        values = ", ".join(f"{n:.8f}" for n in (*row["position"],math.radians(row["yawDegrees"]),row["scale"],row["seconds"]))
        initialize_condition(row.get("requiresFlag", ""))
        lines.append(f'    WBEditorAddSceneAction("{row["trigger"]}", "{row["phase"]}", {slots[row["object"]]}, {values});')
    for row in npc_actions:
        at = slots[row["object"]]
        target = objects[at]
        opened = (*row["position"], math.radians(row["yawDegrees"]), row["scale"], row["seconds"])
        closed = (target.x, target.y, target.z, math.radians(target.yaw), target.scale, row["seconds"])
        # Open/close are consecutive native slots. The return pose is the scene's
        # authored transform, not today's transient runtime position.
        for phase, pose in (("npc-open", opened), ("npc-close", closed)):
            values = ", ".join(f"{n:.8f}" for n in pose)
            initialize_condition()
            lines.append(f'    WBEditorAddSceneAction("{row["npc"]}", "{phase}", {at}, {values});')
    if actions:
        lines.append('    SetEventHandler("WindsBayEditorTrigger", "WBEditorReadSceneAction", 0);')
    if npc_actions:
        lines.append('    SetEventHandler("WindsBayEditorNPCAction", "WBEditorReadNpcSceneAction", 0);')
    lines.append('    SetEventHandler("frame", "WBEditorTickSceneActions", 0);')
    return tuple(lines)


SCENE_ACTION_RUNTIME = """
int wbActionCount;
string wbActionZone[32];
string wbActionPhase[32];
int wbActionTarget[32];
float wbActionX[32];
float wbActionY[32];
float wbActionZ[32];
float wbActionYaw[32];
float wbActionScale[32];
float wbActionSeconds[32];
int wbActionNpcClosing[32];

float wbActionWorldX[64];
float wbActionWorldY[64];
float wbActionWorldZ[64];
float wbActionWorldYaw[64];
float wbActionWorldScale[64];
float wbActionFromX[64];
float wbActionFromY[64];
float wbActionFromZ[64];
float wbActionFromYaw[64];
float wbActionFromScale[64];
float wbActionDeltaYaw[64];
int wbActionSlot[64];
int wbActionMoving[64];
float wbActionElapsed[64];

void WBEditorInitActionPose(int target, float x, float y, float z, float yaw, float scale)
{
    wbActionWorldX[target] = x;
    wbActionWorldY[target] = y;
    wbActionWorldZ[target] = z;
    wbActionWorldYaw[target] = yaw;
    wbActionWorldScale[target] = scale;
}

void WBEditorAddSceneAction(string zone, string phase, int target,
                           float x, float y, float z, float yaw, float scale, float seconds)
{
    int slot;
    if (wbActionCount >= 32) return;
    slot = wbActionCount;
    wbActionZone[slot] = zone;
    wbActionPhase[slot] = phase;
    wbActionTarget[slot] = target;
    wbActionX[slot] = x;
    wbActionY[slot] = y;
    wbActionZ[slot] = z;
    wbActionYaw[slot] = yaw;
    wbActionScale[slot] = scale;
    wbActionSeconds[slot] = seconds;
    wbActionCount++;
}

void WBEditorBeginAction(int slot)
{
    int target;
    float angle;
    target = wbActionTarget[slot];
    wbActionFromX[target] = wbActionWorldX[target];
    wbActionFromY[target] = wbActionWorldY[target];
    wbActionFromZ[target] = wbActionWorldZ[target];
    wbActionFromYaw[target] = wbActionWorldYaw[target];
    wbActionFromScale[target] = wbActionWorldScale[target];
    angle = wbActionYaw[slot] - wbActionFromYaw[target];
    while (angle > 3.14159265)
    {
        angle = angle - 6.28318531;
    }
    while (angle < -3.14159265)
    {
        angle = angle + 6.28318531;
    }
    wbActionDeltaYaw[target] = angle;
    wbActionSlot[target] = slot;
    wbActionElapsed[target] = 0.0;
    wbActionMoving[target] = 1;
}

void WBEditorReadSceneAction()
{
    string zone;
    string cue;
    string phase;
    int slot;
    zone = GetEventData();
    cue = GetEventData();
    phase = GetEventData();
    // NPC slots cannot be activated via the public trigger-position stream.
    if (phase != "enter" && phase != "exit") return;
    for (slot = 0; slot < wbActionCount; slot++)
    {
        if (wbActionZone[slot] == zone && wbActionPhase[slot] == phase)
            WBEditorBeginAction(slot);
    }
}

void WBEditorReadNpcSceneAction()
{
    string actor;
    string cue;
    int slot;
    actor = GetEventData();
    cue = GetEventData();
    for (slot = 0; slot < wbActionCount; slot++)
    {
        if (wbActionZone[slot] == actor && wbActionPhase[slot] == "npc-open")
        {
            WBEditorBeginAction(slot + wbActionNpcClosing[slot]);
            wbActionNpcClosing[slot] = 1 - wbActionNpcClosing[slot];
        }
    }
}

float WBEditorActionBlend(float startValue, float endValue, float ratio)
{
    return startValue + (endValue - startValue) * ratio;
}

void WBEditorTickSceneActions()
{
    int target;
    int slot;
    float dt;
    float ratio;
    float c;
    float s;
    float scale;
    dt = GetDeltaTime() * 0.001;
    if (dt > 0.05) dt = 0.05;
    for (target = 0; target < editorCount; target++)
    {
        if (wbActionMoving[target] != 0)
        {
            slot = wbActionSlot[target];
            wbActionElapsed[target] = wbActionElapsed[target] + dt;
            ratio = wbActionElapsed[target] / wbActionSeconds[slot];
            if (ratio >= 1.0)
            {
                ratio = 1.0;
                wbActionMoving[target] = 0;
            }
            wbActionWorldX[target] = WBEditorActionBlend(wbActionFromX[target], wbActionX[slot], ratio);
            wbActionWorldY[target] = WBEditorActionBlend(wbActionFromY[target], wbActionY[slot], ratio);
            wbActionWorldZ[target] = WBEditorActionBlend(wbActionFromZ[target], wbActionZ[slot], ratio);
            wbActionWorldYaw[target] = wbActionFromYaw[target] + wbActionDeltaYaw[target] * ratio;
            if (ratio == 1.0) wbActionWorldYaw[target] = wbActionYaw[slot];
            scale = WBEditorActionBlend(wbActionFromScale[target], wbActionScale[slot], ratio);
            wbActionWorldScale[target] = scale;
            c = cos(wbActionWorldYaw[target]) * scale;
            s = sin(wbActionWorldYaw[target]) * scale;
            SendMessage(&editorEntities[target], "lffffffffffff", 20506,
                wbActionWorldX[target], wbActionWorldY[target], wbActionWorldZ[target],
                c, 0.0, 0.0 - s, 0.0, scale, 0.0, s, 0.0, c);
        }
    }
}
"""


# Only condition-enabled projects acquire the extra arrays/native script API.
# Unguarded authored projects keep their previous generated script byte for byte.
_ACTION_CONDITION_RUNTIME = """
string wbActionCondition[32];
int wbActionConditionValue[32];

void WBEditorInitActionCondition(string flag)
{
    if (wbActionCount >= 32) return;
    wbActionCondition[wbActionCount] = flag;
    wbActionConditionValue[wbActionCount] = 0;
}

int WBEditorApplyActionCondition(string flag, int value)
{
    int slot;
    int changed;
    if (flag == "") return 0;
    for (slot = 0; slot < wbActionCount; slot++)
    {
        if (wbActionCondition[slot] == flag)
        {
            wbActionConditionValue[slot] = value;
            changed++;
        }
    }
    return changed;
}

int WBEditorAllowAction(int slot)
{
    if (wbActionCondition[slot] == "" || wbActionConditionValue[slot] == 1) return 1;
    Trace("WB_EDITOR_ACTION_BLOCKED trigger=" + wbActionZone[slot] + " flag=" + wbActionCondition[slot]);
    return 0;
}
"""


def compile_scene_action_runtime(conditions):
    if not conditions:
        return SCENE_ACTION_RUNTIME
    return SCENE_ACTION_RUNTIME.replace(
        "void WBEditorReadSceneAction()", _ACTION_CONDITION_RUNTIME + "\nvoid WBEditorReadSceneAction()",
    ).replace(
        "if (wbActionZone[slot] == zone && wbActionPhase[slot] == phase)",
        "if (wbActionZone[slot] == zone && wbActionPhase[slot] == phase && WBEditorAllowAction(slot) != 0)",
    )
