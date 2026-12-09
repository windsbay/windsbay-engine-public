#include "editor_world.c"
#include "bsp_segment_step.c"

int passageEpoch;
int passageTarget;
int passagePose;
int passageWait;
int passageE;
int passageR;
int passageU;
int passageOldHit;
int passageShiftedHit;
int passageFlatHit;
float passageTransition;
float passageX;
float passageZ;

int PassageOwned(int epoch)
{
    if (epoch <= 0 || epoch != passageEpoch || epoch != wbSceneEpoch) return 0;
    if (wbSceneActive == 0 || wbScenePending != 0 || editorCount != 3) return 0;
    if (IsEntity(editorEntities[0]) == 0 || IsEntity(editorEntities[1]) == 0) return 0;
    return 1;
}

void PassageReset()
{
    passageEpoch = wbSceneEpoch;
    passagePose = 0;
    passageTarget = 1;
    passageWait = 5;
    passageTransition = 1.0;
    passageX = 0.0;
    passageZ = -2.0;
}

void PassageSceneChanged()
{
    string state;
    int epoch;
    int count;
    state = GetEventData(); epoch = GetEventData(); count = GetEventData();
    passageEpoch = 0;
    passageTarget = 0;
    passagePose = 0;
    if (state == "loaded" && count == 3 && epoch == wbSceneEpoch) PassageReset();
}

void PassageSendPose(int slot, float x, float z, float yaw)
{
    float c;
    float s;
    c = cos(yaw);
    s = sin(yaw);
    SendMessage(&editorEntities[slot], "lffffffffffff", 20506,
        x, 0.0, z, c, 0.0, 0.0 - s, 0.0, 1.0, 0.0, s, 0.0, c);
}

// Verify at the current native layer, never from a saved proxy Boolean.
int PassagePoseMatches(int pose)
{
    passageOldHit = WBSegmentSolid(1, 0.81, 0.0, -0.25, 0.0, 0.68);
    passageShiftedHit = WBSegmentSolid(1, 0.81, 2.60, -1.42, 2.60, -0.82);
    passageFlatHit = WBSegmentSolid(1, 0.81, 2.60, -0.75, 2.60, -0.45);
    if (passageFlatHit != 0) return 0;
    if (pose == 1 && passageOldHit == 1 && passageShiftedHit == 0) return 1;
    if (pose == 2 && passageOldHit == 0 && passageShiftedHit == 1) return 1;
    return 0;
}

int PassageRequest(int epoch)
{
    if (PassageOwned(epoch) == 0 || passagePose == 0 || passageTarget != 0) return 0;
    if (PassagePoseMatches(passagePose) == 0) return 0;
    if (passagePose == 1) passageTarget = 2;
    else passageTarget = 1;
    // Do not close a panel across the traveler. There is no push/crush system.
    if (passageTarget == 1 && WBSegmentAbs(passageZ - 0.25) < 0.45)
    {
        passageTarget = 0;
        return 0;
    }
    passagePose = 0;
    passageWait = 5;
    passageTransition = 0.0;
    Trace("WB_PASSAGE_COMMAND epoch=" + passageEpoch + " target=" + passageTarget);
    return 1;
}

void PassageConfirmPose()
{
    float elapsedStep;
    float ratio;
    if (PassageOwned(passageEpoch) == 0 || passageTarget == 0 || passageWait <= 0) return;
    if (passageTransition < 1.0)
    {
        elapsedStep = GetDeltaTime() * 0.001;
        if (elapsedStep > 0.05) elapsedStep = 0.05;
        passageTransition = passageTransition + elapsedStep / 0.32;
        if (passageTransition > 1.0) passageTransition = 1.0;
        ratio = passageTransition;
        if (passageTarget == 1) ratio = 1.0 - ratio;
        PassageSendPose(0, 2.20 * ratio, 0.25 - 0.85 * ratio, 0.94 * ratio);
        return;
    }
    // Confirm real geometry after the stock model reaches its global pose.
    // The displaced oblique slice must hit but the pure-translation slice
    // must miss; waiting a fixed frame alone can never certify a pose.
    if (PassagePoseMatches(passageTarget) != 0)
    {
        passagePose = passageTarget;
        passageTarget = 0;
        Trace("WB_PASSAGE_CONFIRMED epoch=" + passageEpoch + " pose=" + passagePose +
              " old=" + passageOldHit + " shifted=" + passageShiftedHit + " flat=" + passageFlatHit);
        return;
    }
    passageWait--;
    if (passageWait == 0)
        Trace("WB_PASSAGE_UNCONFIRMED epoch=" + passageEpoch + " target=" + passageTarget);
    // A missing/non-realized panel cannot open the movement path. Reload
    // through the existing lifecycle to recover to the authored closed pose.
}

int PassageMove(int epoch, float dx, float dz)
{
    float x;
    float z;
    if (PassageOwned(epoch) == 0 || passagePose == 0 || passageTarget != 0) return -1;
    if (PassagePoseMatches(passagePose) == 0) return -1;
    x = passageX + dx;
    z = passageZ + dz;
    if (x < -0.76 || x > 0.76 || z < -2.55 || z > 2.55) return 0;
    if (WBPassageStepClear(passageX, passageZ, x, z) == 0) return 0;
    passageX = x;
    passageZ = z;
    PassageSendPose(1, passageX, passageZ, 0.0);
    return 1;
}

void PassageInput()
{
    int key;
    float dt;
    int lateral;
    int forward;
    PassageConfirmPose();
    key = WindsBayHeldKey(69);
    if (key != 0 && passageE == 0) PassageRequest(passageEpoch);
    passageE = key;
    key = WindsBayHeldKey(85);
    if (key != 0 && passageU == 0) Event("WindsBayEditorRequestSceneLifecycle", "l", 1);
    passageU = key;
    key = WindsBayHeldKey(82);
    if (key != 0 && passageR == 0) Event("WindsBayEditorRequestSceneLifecycle", "l", 2);
    passageR = key;
    if (WindsBayHeldKey(27) != 0) { ExitProgram(); return; }
    dt = GetDeltaTime() * 0.001;
    if (dt > 0.05) dt = 0.05;
    lateral = WindsBayHeldKey(68) - WindsBayHeldKey(65);
    forward = WindsBayHeldKey(87) - WindsBayHeldKey(83);
    if (lateral != 0 || forward != 0)
        PassageMove(passageEpoch, dt * 1.5 * lateral, dt * 1.5 * forward);
}

void Main()
{
    if (EditorStart() == 0) { ExitProgram(); return; }
    if (WindsBaySetView(1.4, 3.1, 6.0, 0.506, -3.002) == 0) { ExitProgram(); return; }
    PassageReset();
    SetEventHandler("WindsBayEditorSceneLifecycle", "PassageSceneChanged", 0);
    SetEventHandler("frame", "PassageInput", 0);
}
