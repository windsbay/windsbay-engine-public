// Static catalog over the existing two banks. Scene IDs never choose a bank.
int wbCatalogScene;
int wbCatalogBase;
int wbCatalogEpoch;
int wbCatalogRequest;
int wbCatalogBusy;
int wbCatalogCandidateBase;
int wbCatalogCandidateCount;

int WBEditorCurrentSceneEpoch() { return wbCatalogEpoch; }

int WBCatalogStageObject(string id, string model, float x, float y, float z, float yaw, float scale)
{
    int slot;
    float c;
    float s;
    if (wbCatalogCandidateCount >= 64) return 0;
    slot = wbCatalogCandidateBase + wbCatalogCandidateCount;
    if (CreateEntity(&editorEntities[slot], "modelr") == 0) return 0;
    wbCatalogCandidateCount++;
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

// WB_CATALOG_LISTS

string WBEditorCurrentSceneID() { return WBCatalogName(wbCatalogScene); }

void WBCatalogDiscard(int first, int count, int visible)
{
    int i;
    for (i = first; i < first + count; i++)
    {
        if (visible != 0) LayerDelObject(1, &editorEntities[i]);
        DeleteClass(editorEntities[i]);
    }
}

int WBCatalogCommit(int target)
{
    int i;
    wbCatalogCandidateBase = 64 - wbCatalogBase;
    wbCatalogCandidateCount = 0;
    if (WBCatalogBuild(target) == 0)
    {
        WBCatalogDiscard(wbCatalogCandidateBase, wbCatalogCandidateCount, 0);
        Trace("WB_EDITOR_SWITCH_FAILED target=" + WBCatalogName(target) + " kept=" + WBEditorCurrentSceneID() + " epoch=" + wbCatalogEpoch);
        return 0;
    }
    if (wbCatalogScene != 0)
        WBCatalogDiscard(wbCatalogBase, editorCount, 1);
    wbCatalogBase = wbCatalogCandidateBase;
    for (i = wbCatalogBase; i < wbCatalogBase + wbCatalogCandidateCount; i++)
        LayerAddObject(1, &editorEntities[i], 100);
    editorCount = wbCatalogCandidateCount;
    wbCatalogScene = target;
    wbCatalogEpoch++;
    Trace("WB_EDITOR_SWITCH_COMMITTED scene=" + WBCatalogName(target) + " epoch=" + wbCatalogEpoch + " objects=" + editorCount);
    return 1;
}

void WBCatalogQueue()
{
    int target;
    int epoch;
    string name;
    name = GetEventData();
    epoch = GetEventData();
    if (epoch != wbCatalogEpoch || wbCatalogScene == 0)
    {
        Trace("WB_EDITOR_SWITCH_REJECTED stale");
        return;
    }
    if (wbCatalogRequest != 0 || wbCatalogBusy != 0)
    {
        Trace("WB_EDITOR_SWITCH_REJECTED busy");
        return;
    }
    target = WBCatalogIndex(name);
    if (target == 0)
    {
        Trace("WB_EDITOR_SWITCH_REJECTED unknown");
        return;
    }
    if (target == wbCatalogScene)
    {
        Trace("WB_EDITOR_SWITCH_REJECTED current");
        return;
    }
    wbCatalogRequest = target;
}

void WBCatalogNext()
{
    int target;
    target = wbCatalogScene + 1;
    if (target > WBCatalogSize()) target = 1;
    Event("WindsBayEditorRequestSceneSwitch", "sl", WBCatalogName(target), wbCatalogEpoch);
}

void WBCatalogTick()
{
    int target;
    int result;
    string name;
    if (wbCatalogRequest == 0) return;
    target = wbCatalogRequest;
    wbCatalogRequest = 0;
    wbCatalogBusy = 1;
    result = WBCatalogCommit(target);
    name = WBCatalogName(target);
    wbCatalogBusy = 0;
    if (result != 0) Event("WindsBayEditorSceneSwitch", "ssll", "committed", name, wbCatalogEpoch, editorCount);
    else Event("WindsBayEditorSceneSwitch", "ssll", "failed", name, wbCatalogEpoch, editorCount);
}

int SpawnEditorObjects()
{
    wbCatalogBase = 64;
    if (WBCatalogCommit(1) == 0) return 0;
    SetEventHandler("WindsBayEditorRequestSceneSwitch", "WBCatalogQueue", 0);
    SetEventHandler("WindsBayEditorRequestInteract", "WBCatalogNext", 0);
    SetEventHandler("frame", "WBCatalogTick", 0);
    return 1;
}

