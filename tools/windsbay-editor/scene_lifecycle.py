"""Generate lifecycle around the existing native object loader."""
import re

_HANDLER = re.compile(r'    SetEventHandler\("([A-Za-z]+)", "([A-Za-z]+)", 0\);')


def lifecycle_script(calls, clips, triggers, actions, audio=False, *, conditions=False, lod=False, dwell=False):
    spawn, handlers = [], []
    for line in calls:
        match = _HANDLER.fullmatch(line)
        if match:
            handlers.append(match.groups())
        else:
            spawn.append(line)
    if any("WBEditorBindNPC(" in line for line in spawn):
        handlers.insert(0, ("WindsBayEditorRequestInteract", "WBEditorReadInteract"))
    lines = ["int wbSceneActive;", "", "int WBEditorLoadAuthoredObjects()", "{", *spawn,
             "    return 1;", "}", "",
             "void WBEditorUnloadAuthoredObjects(int partial)", "{", "    int i;"]
    if audio:
        lines.append("    WBEditorUnloadAudio();")
    if lod:
        lines.append("    WBEditorUnloadLod();")
    lines += release_entities("editorEntities", "editorCount")
    if clips:
        lines += release_entities("wbEditorPoseEntity", "wbEditorPoseCount")
        lines += ["    for (i = 0; i < wbEditorClipCount; i++)", "    {"]
        for field in ("ClipLength", "ClipCarry", "ClipTraced", "ClipBirth", "NPCEnabled", "NPCPhase",
                      "NPCLegCount", "NPCLegIndex", "NPCLegElapsed", "AltLength",
                      "StateActive", "StateRequested"):
            lines.append(f"        wbEditor{field}[i] = 0;")
        lines += ["    }"]
        for field in ("ClipCount", "EventCount", "NPCCount", "TriggerNPCSlot", "AltBuilding"):
            lines.append(f"    wbEditor{field} = 0;")
    if dwell:
        lines.append("    WBEditorResetDwellSlots();")
    if triggers:
        lines += [
            "    for (i = 0; i < wbTriggerCount; i++)",
            "    {", "        wbTriggerInside[i] = 0;", "        wbTriggerFired[i] = 0;", "    }",
            "    wbTriggerCount = 0;", "    wbTriggerSampling = 0;",
        ]
    if actions:
        lines += [
            "    for (i = 0; i < wbActionCount; i++) wbActionNpcClosing[i] = 0;",
            "    for (i = 0; i < 64; i++) wbActionMoving[i] = 0;",
            "    wbActionCount = 0;",
        ]
    lines.append("}")
    # The VM deletes EVERY queued message for an event name when detaching
    # any handler. Keep stable dispatchers dormant outside a loaded generation
    # instead of stripping unrelated extension events from the shared queue.
    for _, handler in handlers:
        lines += ["", f"void WBEditorLive{handler}()", "{",
                  f"    if (wbSceneActive != 0) {handler}();", "}"]
    registrations = "\n".join(f'    SetEventHandler("{event}", "WBEditorLive{handler}", 0);'
                               for event, handler in handlers)
    lines.append(_LIFECYCLE.replace("    // SCENE_DISPATCHERS", registrations))
    if conditions:
        lines.append(_CONDITION_API)
    return "\n".join(lines)


def release_entities(array, count):
    # Failure loading a model after CreateEntity leaves the next slot owned.
    return [
        f"    for (i = 0; i < {count}; i++) DeleteClass({array}[i]);",
        f"    if (partial != 0 && {count} < 128)",
        f"        DeleteClass({array}[{count}]);",
        f"    {count} = 0;",
    ]


_LIFECYCLE = """
int wbScenePending;
int wbSceneEpoch;

// These requests can come from a synchronous trigger or clip callback.
// Defer teardown to a frame handler and let the first valid request win.
void WBEditorQueueLifecycleOperation(int request)
{
    if (wbScenePending != 0) return;
    if (request != 1 && request != 2) return;
    if (request == 1 && wbSceneActive == 0) return;
    wbScenePending = request;
}

void WBEditorQueueSceneLifecycle()
{
    int request;
    request = GetEventData();
    WBEditorQueueLifecycleOperation(request);
}

void WBEditorQueueSceneLifecycleAtEpoch()
{
    int request;
    int expectedEpoch;
    request = GetEventData();
    expectedEpoch = GetEventData();
    if (expectedEpoch <= 0 || expectedEpoch != wbSceneEpoch) return;
    WBEditorQueueLifecycleOperation(request);
}

void WBEditorTickSceneLifecycle()
{
    if (wbScenePending == 0) return;
    if (wbSceneActive != 0)
    {
        WBEditorUnloadAuthoredObjects(0);
        wbSceneActive = 0;
        Trace("WB_EDITOR_SCENE_UNLOADED epoch=" + wbSceneEpoch);
        if (wbScenePending == 1) wbScenePending = 0;
        else wbScenePending = 3;
        Event("WindsBayEditorSceneLifecycle", "sll", "unloaded", wbSceneEpoch, 0);
        // The engine finalizes native deletion between frames. Never reuse
        // the released scene slots in the same frame.
        return;
    }
    wbScenePending = 0;
    if (WBEditorLoadAuthoredObjects() == 0)
    {
        WBEditorUnloadAuthoredObjects(1);
        Trace("WB_EDITOR_SCENE_RELOAD_FAILED epoch=" + wbSceneEpoch);
        Event("WindsBayEditorSceneLifecycle", "sll", "failed", wbSceneEpoch, 0);
        return;
    }
    wbSceneActive = 1;
    wbSceneEpoch++;
    Trace("WB_EDITOR_SCENE_LOADED epoch=" + wbSceneEpoch + " objects=" + editorCount);
    Event("WindsBayEditorSceneLifecycle", "sll", "loaded", wbSceneEpoch, editorCount);
}

int SpawnEditorObjects()
{
    if (WBEditorLoadAuthoredObjects() == 0)
    {
        WBEditorUnloadAuthoredObjects(1);
        return 0;
    }
    wbSceneActive = 1;
    wbSceneEpoch = 1;
    Trace("WB_EDITOR_SCENE_LOADED epoch=1 objects=" + editorCount);
    // SCENE_DISPATCHERS
    SetEventHandler("WindsBayEditorRequestSceneLifecycle", "WBEditorQueueSceneLifecycle", 0);
    SetEventHandler("WindsBayEditorRequestSceneLifecycleAtEpoch", "WBEditorQueueSceneLifecycleAtEpoch", 0);
    SetEventHandler("frame", "WBEditorTickSceneLifecycle", 0);
    return 1;
}
"""




_CONDITION_API = """
// A named prerequisite is a projection from authoritative project state, not
// a persisted value of its own. New generations are initialized to false.
int WBEditorActionConditionEpoch()
{
    if (wbSceneActive == 0) return 0;
    return wbSceneEpoch;
}

int WBEditorSetActionCondition(string flag, int generation, int value)
{
    if (wbSceneActive == 0 || generation != wbSceneEpoch) return 0;
    if (value != 0 && value != 1) return 0;
    return WBEditorApplyActionCondition(flag, value);
}
"""
