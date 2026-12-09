// Original stock-native example; no Charles, Storm gameplay scripts or external content.
native int WindsBayBeginQuestSave(float hx, float hz, float hyaw, float bx, float bz, float byaw,
    int aboard, int progress, int sourceClaimed, int rewardPaid);
native int WindsBayStageQuestSlot(int slot, int item, int count);
native int WindsBayCommitQuestSave();
native int WindsBayLoadQuestSave();
native int WindsBayQuestSavedValue(int field);
native float WindsBayQuestSavedPose(int field);
// The VM loads all exports of a native script library, not only those used
// below. Declare the existing slice functions before registration as well.
native int WindsBayBeginSliceSave(float hx, float hz, float hyaw, float bx, float bz, float byaw,
    int aboard, int progress, int sourceClaimed, int rewardPaid);
native int WindsBayStageSliceProgress(int routePhase, int markersPassed);
native int WindsBayBeginAsyncSliceSave();
native int WindsBayPollAsyncSliceSave();
native int WindsBayLoadSliceSave();
#libriary "WINDSBAY_QUEST_SCRIPT_LIBRARY"

object sampleHud;
int sampleHudReady;
int sampleProgress;
int sampleBlocked;

void SignalSupplyHud(string status)
{
    string goal;
    string bag;
    if (sampleHudReady == 0) return;
    goal = "Signal Supply | Collect the repair kit";
    bag = "Bag empty";
    if (sampleProgress == 2)
    {
        goal = "Signal Supply | Carry the kit to the terminal";
        bag = "Bag: repair kit x1";
    }
    if (sampleProgress == 3)
    {
        goal = "Signal Supply | Report filed; beacon active";
        bag = "Bag: reward seal x1";
    }
    if (sampleBlocked != 0) goal = "Signal Supply | This save does not belong to the reference profile";
    SendMessage(&sampleHud, "lssss", 1, goal, status, bag, "WASD move / E use / Esc exit");
}

int SignalSupplyLoad()
{
    int result;
    int status;
    int item;
    int i;
    float pose;
    result = WindsBayLoadQuestSave();
    if (result == 0) return 0;
    // Only the reference launcher instance should point here. Also reject
    // foreign/malformed existing saves whose native fields differ from ours.
    if (result != 1) return -1;
    status = WindsBayQuestSavedValue(1);
    if (status != 2 && status != 3) return -1;
    item = 3;
    if (status == 3) item = 4;
    if (WindsBayQuestSavedValue(0) != 0 || WindsBayQuestSavedValue(2) != 1) return -1;
    if (WindsBayQuestSavedValue(4) != item || WindsBayQuestSavedValue(5) != 1) return -1;
    if (status == 2 && WindsBayQuestSavedValue(3) != 0) return -1;
    if (status == 3 && WindsBayQuestSavedValue(3) != 1) return -1;
    for (i = 6; i < 16; i++) if (WindsBayQuestSavedValue(i) != 0) return -1;
    pose = WindsBayQuestSavedPose(3);
    if (pose < 1.249 || pose > 1.251) return -1;
    pose = WindsBayQuestSavedPose(4);
    if (pose < -6.501 || pose > -6.499) return -1;
    pose = WindsBayQuestSavedPose(5);
    if (pose < 0.519 || pose > 0.521) return -1;
    pose = WindsBayQuestSavedPose(0);
    if (status == 2 && pose != 0.0) return -1;
    if (status == 3)
    {
        if (pose < -2.401 || pose > -2.399) return -1;
    }
    pose = WindsBayQuestSavedPose(1);
    if (pose < -0.001 || pose > 0.001) return -1;
    pose = WindsBayQuestSavedPose(2);
    if (pose < 3.14059 || pose > 3.14259) return -1;
    return status;
}

void SignalSupplyRestoreCheckpointView()
{
    // Saved coordinates name the ground interaction point, not the elevated
    // camera. Invert the stock controller's six-unit aim offset and seed the
    // same state it updates every frame; visual state and sound are separate.
    editorViewX = WindsBayQuestSavedPose(0) - 6.0 * sin(wbStartViewYaw);
    editorViewZ = WindsBayQuestSavedPose(1) - 6.0 * cos(wbStartViewYaw);
    WindsBaySetView(editorViewX, wbStartViewY, editorViewZ, wbStartViewPitch, wbStartViewYaw);
}

int SignalSupplyCommit(int progress)
{
    int i;
    int item;
    int reward;
    float playerX;
    // Existing WB-SAVE-2 fields only: foot approach, moored reference berth,
    // source claim, progress and 6 native inventory slots. 3=repair kit; 4=seal.
    item = 3;
    reward = 0;
    playerX = 0.0;
    if (progress == 3)
    {
        item = 4;
        reward = 1;
        playerX = -2.4;
    }
    if (WindsBayBeginQuestSave(playerX, 0.0, 3.14159265, 1.25, -6.5, 0.52, 0, progress, 1, reward) == 0)
        return 0;
    if (WindsBayStageQuestSlot(0, item, 1) == 0)
    {
        Trace("SIGNAL_REFERENCE native slot staging failed: 0");
        return 0;
    }
    for (i = 1; i < 6; i++)
    {
        if (WindsBayStageQuestSlot(i, 0, 0) == 0)
        {
            Trace("SIGNAL_REFERENCE native slot staging failed: " + i);
            return 0;
        }
    }
    if (WindsBayCommitQuestSave() == 0)
    {
        Trace("SIGNAL_REFERENCE native commit refused");
        return 0;
    }
    return 1;
}

void SignalSupplyRestoreVisual()
{
    // Pure state projection, also used on a fresh load. Sound has a separate
    // edge; restarting a completed checkpoint never awards or chimes again.
    int filed;
    filed = 0;
    if (sampleProgress == 3 && sampleBlocked == 0) filed = 1;
    // The trigger alone is not proof of filing. Publish only validated
    // authoritative progress from the commit or native read.
    WBEditorSetActionCondition("supply-reported", WBEditorActionConditionEpoch(), filed);
    if (filed != 0)
        Event("WindsBayEditorTriggerPosition", "fff", 20.0, 0.0, 0.0);
    else Event("WindsBayEditorTriggerPosition", "fff", 40.0, 0.0, 0.0);
}

void SignalSupplyInteract()
{
    float x;
    float y;
    float z;
    x = GetEventData();
    y = GetEventData();
    z = GetEventData();
    if (sampleBlocked != 0)
    {
        Trace("SIGNAL_REFERENCE blocked input=1");
        return;
    }
    if (x < -0.68 || x > 0.68)
    {
        if (x < -3.08 || x > -1.72) return;
    }
    if (y < 0.0 || y > 1.4 || z < -0.68 || z > 0.68) return;
    if (x >= -0.68 && x <= 0.68)
    {
        if (sampleProgress != 0)
        {
            SignalSupplyHud("The kit has already been collected.");
            Trace("SIGNAL_REFERENCE duplicate source=1");
            return;
        }
        if (SignalSupplyCommit(2) == 0)
        {
            SignalSupplyHud("Could not save. The kit remains at the supply stand.");
            Trace("SIGNAL_REFERENCE write-failed progress=2");
            return;
        }
        sampleProgress = 2;
        SignalSupplyHud("Repair kit collected and saved. Move right to the terminal.");
        Event("WindsBayEditorTriggerPosition", "fff", 10.0, 0.0, 0.0);
        SignalSupplyRestoreVisual();
        Trace("SIGNAL_REFERENCE saved progress=2 slot=3 count=1");
        return;
    }
    if (sampleProgress == 0)
    {
        SignalSupplyHud("Bring the repair kit from the supply stand first.");
        Trace("SIGNAL_REFERENCE no-kit");
        return;
    }
    if (sampleProgress != 2)
    {
        SignalSupplyHud("The reward seal has already been issued.");
        Trace("SIGNAL_REFERENCE duplicate reward=1");
        return;
    }
    if (SignalSupplyCommit(3) == 0)
    {
        SignalSupplyHud("Could not save. Keep the kit and try the terminal again.");
        Trace("SIGNAL_REFERENCE write-failed progress=3");
        return;
    }
    sampleProgress = 3;
    SignalSupplyHud("Kit delivered. One reward seal issued and saved.");
    Event("WindsBayEditorTriggerPosition", "fff", 10.0, 0.0, 0.0);
    SignalSupplyRestoreVisual();
    Trace("SIGNAL_REFERENCE saved progress=3 slot=4 count=1");
}

void SignalSupplySceneLifecycle()
{
    string phase;
    int generation;
    int count;
    phase = GetEventData();
    generation = GetEventData();
    count = GetEventData();
    if (phase != "loaded" || generation != WBEditorActionConditionEpoch()) return;
    sampleProgress = SignalSupplyLoad();
    sampleBlocked = 0;
    if (sampleProgress < 0)
    {
        sampleProgress = 0;
        sampleBlocked = 1;
    }
    SignalSupplyRestoreVisual();
}

void WindsBayExtensionReady()
{
    sampleProgress = SignalSupplyLoad();
    if (sampleProgress < 0)
    {
        sampleBlocked = 1;
        sampleProgress = 0;
    }
    if (sampleProgress > 0) SignalSupplyRestoreCheckpointView();
    sampleHudReady = CreateEntity(&sampleHud, "WindsBayQuestHud");
    if (sampleHudReady != 0) LayerAddObject(1, &sampleHud, 180);
    SignalSupplyHud("Press E at the supply stand to start.");
    if (sampleProgress == 2) SignalSupplyHud("Checkpoint loaded. Deliver the saved repair kit.");
    if (sampleProgress == 3) SignalSupplyHud("Checkpoint loaded. No reward will be reissued.");
    if (sampleBlocked != 0) SignalSupplyHud("Use a dedicated empty reference instance, not another save folder.");
    SignalSupplyRestoreVisual();
    SetEventHandler("WindsBayEditorRequestInteract", "SignalSupplyInteract", 0);
    SetEventHandler("WindsBayEditorSceneLifecycle", "SignalSupplySceneLifecycle", 0);
    Trace("SIGNAL_REFERENCE ready progress=" + sampleProgress + " blocked=" + sampleBlocked);
}
