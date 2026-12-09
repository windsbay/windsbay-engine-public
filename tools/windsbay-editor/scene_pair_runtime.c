// Optional static scene-pair implementation, using two 64-slot banks in the
// stock world's existing entity array. No native renderer change required.
int wbPairScene;
int wbPairEpoch;
int wbPairRequest;
int wbPairBusy;
int wbPairCandidateBase;
int wbPairCandidateCount;

string WBEditorCurrentSceneID()
{
    if (wbPairScene == 1) return "primary";
    if (wbPairScene == 2) return "alternate";
    return "";
}

int WBEditorCurrentSceneEpoch()
{
    return wbPairEpoch;
}

int WBPairStageObject(string id, string model, float x, float y, float z, float yaw, float scale)
{
    int slot;
    float c;
    float s;
    if (wbPairCandidateCount >= 64) return 0;
    slot = wbPairCandidateBase + wbPairCandidateCount;
    if (CreateEntity(&editorEntities[slot], "modelr") == 0) return 0;
    // Own even a partially initialized entity. The candidate must not join
    // the render layer until every destination model is successfully loaded.
    wbPairCandidateCount++;
    if (SendMessage(&editorEntities[slot], "ls", 20500, model) == 0)
    {
        Trace("WB_EDITOR_SWITCH_ASSET_FAILED id=" + id + " model=" + model);
        return 0;
    }
    SendMessage(&editorEntities[slot], "ls", 20510, "WindsBayQuay");
    c = cos(yaw) * scale;
    s = sin(yaw) * scale;
    SendMessage(&editorEntities[slot], "lffffffffffff", 20506, x, y, z,
        c, 0.0, 0.0 - s, 0.0, scale, 0.0, s, 0.0, c);
    return 1;
}

// WB_PAIR_OBJECT_LISTS

void WBPairDiscard(int first, int count, int visible)
{
    int i;
    for (i = first; i < first + count; i++)
    {
        if (visible != 0) LayerDelObject(1, &editorEntities[i]);
        DeleteClass(editorEntities[i]);
    }
}

int WBPairCommit(int target)
{
    int i;
    int ready;
    string name;
    wbPairCandidateBase = (target - 1) * 64;
    wbPairCandidateCount = 0;
    if (target == 1)
    {
        ready = WBPairBuildPrimary();
        name = "primary";
    }
    else
    {
        ready = WBPairBuildAlternate();
        name = "alternate";
    }
    if (ready == 0)
    {
        WBPairDiscard(wbPairCandidateBase, wbPairCandidateCount, 0);
        Trace("WB_EDITOR_SWITCH_FAILED target=" + name + " kept=" + WBEditorCurrentSceneID() + " epoch=" + wbPairEpoch);
        return 0;
    }

    // Only the owning frame handler can commit. Candidate initialization
    // above has not changed either the active entities or the visible layer.
    if (wbPairScene != 0)
        WBPairDiscard((wbPairScene - 1) * 64, editorCount, 1);
    for (i = wbPairCandidateBase; i < wbPairCandidateBase + wbPairCandidateCount; i++)
        LayerAddObject(1, &editorEntities[i], 100);
    editorCount = wbPairCandidateCount;
    wbPairScene = target;
    wbPairEpoch++;
    Trace("WB_EDITOR_SWITCH_COMMITTED scene=" + name + " epoch=" + wbPairEpoch + " objects=" + editorCount);
    return 1;
}

void WBPairQueue()
{
    int target;
    int epoch;
    string name;
    name = GetEventData();
    epoch = GetEventData();
    if (epoch != wbPairEpoch || wbPairScene == 0)
    {
        Trace("WB_EDITOR_SWITCH_REJECTED stale");
        return;
    }
    if (wbPairRequest != 0 || wbPairBusy != 0)
    {
        Trace("WB_EDITOR_SWITCH_REJECTED busy");
        return;
    }
    target = 0;
    if (name == "primary") target = 1;
    if (name == "alternate") target = 2;
    if (target == 0)
    {
        Trace("WB_EDITOR_SWITCH_REJECTED unknown");
        return;
    }
    if (target == wbPairScene)
    {
        Trace("WB_EDITOR_SWITCH_REJECTED current");
        return;
    }
    wbPairRequest = target;
}

void WBPairTick()
{
    int target;
    int result;
    string name;
    if (wbPairRequest == 0) return;
    target = wbPairRequest;
    wbPairRequest = 0;
    wbPairBusy = 1;
    result = WBPairCommit(target);
    if (target == 1) name = "primary";
    else name = "alternate";
    wbPairBusy = 0;
    // Results refer to the current epoch; old queued requests cannot change it.
    if (result != 0) Event("WindsBayEditorSceneSwitch", "ssll", "committed", name, wbPairEpoch, editorCount);
    else Event("WindsBayEditorSceneSwitch", "ssll", "failed", name, wbPairEpoch, editorCount);
}

int SpawnEditorObjects()
{
    if (WBPairCommit(1) == 0) return 0;
    SetEventHandler("WindsBayEditorRequestSceneSwitch", "WBPairQueue", 0);
    SetEventHandler("frame", "WBPairTick", 0);
    return 1;
}
