// Separate named pair checkpoint sample; no quest, inventory, or game scripts.
native int WindsBayReadPairCheckpoint(string project, string layout, string eventName);
native int WindsBayCommitPairCheckpoint(string project, string layout, string eventName,
    int expectedRevision, string scene, int progress);
native int WindsBayPairCheckpointRevision();
native int WindsBayPairCheckpointProgress();
native string WindsBayPairCheckpointScene();
#libriary "WINDSBAY_PAIR_CHECKPOINT_SCRIPT_LIBRARY"

string checkpointEvent = "observatory-visited";
string checkpointProject;
string checkpointLayout;
string checkpointPrevious;
string checkpointRequested;
int checkpointRevision;
int checkpointMilestone;
int checkpointBlocked;
int checkpointRestoring;

void PairCheckpointSwitch()
{
    string result;
    string name;
    int epoch;
    int count;
    int stored;
    int milestone;
    result = GetEventData(); name = GetEventData(); epoch = GetEventData(); count = GetEventData();
    if (checkpointRequested == "" || name != checkpointRequested) return;
    if (result != "committed" || WBEditorCurrentSceneID() != name || WBEditorCurrentSceneEpoch() != epoch)
    {
        Trace("WB_CHECKPOINT_SWITCH_FAILED scene=" + name);
        checkpointRequested = "";
        checkpointRestoring = 0;
        return;
    }
    checkpointRequested = "";
    if (checkpointRestoring != 0)
    {
        checkpointRestoring = 0;
        Trace("WB_CHECKPOINT_RESTORED scene=" + name + " event=" + checkpointEvent +
              " progress=" + checkpointMilestone + " revision=" + checkpointRevision);
        return;
    }
    milestone = checkpointMilestone;
    if (name == "alternate") milestone = 1;
    stored = WindsBayCommitPairCheckpoint(checkpointProject, checkpointLayout, checkpointEvent,
                                         checkpointRevision, name, milestone);
    if (stored <= 0)
    {
        Trace("WB_CHECKPOINT_WRITE_REFUSED code=" + stored + " scene=" + name);
        // Keep the durable state authoritative. Return to the prior scene if
        // its stock asset stage still succeeds; never write a new checkpoint
        // during rollback or admit more input until reopening the project.
        checkpointBlocked = 1;
        Event("WindsBayEditorRequestSceneSwitch", "sl", checkpointPrevious, WBEditorCurrentSceneEpoch());
        return;
    }
    checkpointRevision = stored;
    checkpointMilestone = milestone;
    Trace("WB_CHECKPOINT_COMMITTED scene=" + name + " event=" + checkpointEvent +
          " progress=" + checkpointMilestone + " revision=" + checkpointRevision);
}

void PairCheckpointInteract()
{
    float x;
    float y;
    float z;
    x = GetEventData(); y = GetEventData(); z = GetEventData();
    if (checkpointBlocked != 0 || checkpointRequested != "") return;
    checkpointPrevious = WBEditorCurrentSceneID();
    if (checkpointPrevious == "primary") checkpointRequested = "alternate";
    else checkpointRequested = "primary";
    Event("WindsBayEditorRequestSceneSwitch", "sl", checkpointRequested, WBEditorCurrentSceneEpoch());
}

void WindsBayExtensionReady()
{
    int status;
    string scene;
    checkpointProject = WBEditorScenePairProject();
    checkpointLayout = WBEditorScenePairLayout();
    SetEventHandler("WindsBayEditorSceneSwitch", "PairCheckpointSwitch", 0);
    SetEventHandler("WindsBayEditorRequestInteract", "PairCheckpointInteract", 0);
    status = WindsBayReadPairCheckpoint(checkpointProject, checkpointLayout, checkpointEvent);
    if (status == 0)
    {
        Trace("WB_CHECKPOINT_NEW scene=primary event=" + checkpointEvent + " progress=0 revision=0");
        return;
    }
    if (status != 1)
    {
        checkpointBlocked = 1;
        Trace("WB_CHECKPOINT_READ_REFUSED code=" + status);
        return;
    }
    scene = WindsBayPairCheckpointScene();
    checkpointRevision = WindsBayPairCheckpointRevision();
    checkpointMilestone = WindsBayPairCheckpointProgress();
    if (scene == "primary")
    {
        Trace("WB_CHECKPOINT_RESTORED scene=primary event=" + checkpointEvent +
              " progress=" + checkpointMilestone + " revision=" + checkpointRevision);
        return;
    }
    if (scene != "alternate" || checkpointMilestone != 1)
    {
        checkpointBlocked = 1;
        Trace("WB_CHECKPOINT_SAMPLE_INCOMPATIBLE");
        return;
    }
    checkpointRestoring = 1;
    checkpointRequested = scene;
    Event("WindsBayEditorRequestSceneSwitch", "sl", checkpointRequested, WBEditorCurrentSceneEpoch());
}
