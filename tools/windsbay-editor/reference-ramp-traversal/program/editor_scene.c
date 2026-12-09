#include "editor_world.c"
#include "ground_support.c"

float rampHeights[9];
float rampCenter;
float rampY;
float rampZ;
int rampReady;
int rampEpoch;
int rampReloadHeld;

int WBRampFootprint(float z, float y)
{
    int row;
    int col;
    int i;
    float dz;
    float dx;
    // At 0.6 rise/run the 0.12 m longitudinal lattice rise is 0.072 m.
    // Small numeric slop is fixed, not a speed-dependent climb allowance.
    for (row = 0; row < 3; row++)
        for (col = 0; col < 3; col++)
        {
            i = row * 3 + col;
            dz = (row - 1) * 0.12;
            dx = (col - 1) * 0.15;
            if (WBFloorRay(1,dx,z + dz,y + 0.30,y - 0.30) != 1) return 0;
            rampHeights[i] = wbFloorSample;
            if (row > 0 && WBFloorAbs(rampHeights[i] - rampHeights[i - 3]) > 0.073) return 0;
            if (col > 0 && WBFloorAbs(rampHeights[i] - rampHeights[i - 1]) > 0.091) return 0;
            // Bound diagonal edges too; separately bounded axes alone are weaker.
            if (row > 0 && col > 0 && WBFloorAbs(rampHeights[i] - rampHeights[i - 4]) > 0.117) return 0;
            if (row > 0 && col < 2 && WBFloorAbs(rampHeights[i] - rampHeights[i - 2]) > 0.117) return 0;
        }
    rampCenter = rampHeights[4];
    return 1;
}

int WBRampLive()
{
    int i;
    if (wbSceneActive == 0 || editorCount != 5) return 0;
    for (i = 0; i < 5; i++)
        if (IsEntity(editorEntities[i]) == 0) return 0;
    return 1;
}

void WBRampPresent()
{
    SendMessage(&editorEntities[4], "lffffffffffff", 20506, 0.0, rampY, rampZ,
        1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0);
}

int WBRampStep(int generation,float dz)
{
    float fromY;
    float halfY;
    float next;
    if (rampReady == 0 || generation != rampEpoch || WBRampLive() == 0 ||
        WBFloorCoordinate(dz) == 0 || WBFloorAbs(dz) < 0.00001 || WBFloorAbs(dz) > 0.20) return -1;
    if (WBRampFootprint(rampZ,rampY) == 0 || WBFloorAbs(rampCenter - rampY) > 0.002)
    {
        rampReady = 0;
        return -1;
    }
    fromY = rampCenter;
    if (WBRampFootprint(rampZ + dz * 0.5,fromY) == 0) return 0;
    halfY = rampCenter;
    if (WBFloorAbs(halfY - fromY) > WBFloorAbs(dz) * 0.30 + 0.001) return 0;
    next = rampZ + dz;
    if (WBRampFootprint(next,halfY) == 0) return 0;
    if (WBFloorAbs(rampCenter - halfY) > WBFloorAbs(dz) * 0.30 + 0.001) return 0;
    rampY = rampCenter;
    rampZ = next;
    WBRampPresent();
    return 1;
}

void WBRampInitialize(int epoch)
{
    rampReady = 0;
    rampEpoch = 0;
    rampZ = -1.7;
    rampY = 0.0;
    if (WBRampLive() == 0 || WBRampFootprint(rampZ,rampY) == 0) return;
    rampY = rampCenter;
    rampReady = 1;
    rampEpoch = epoch;
    WBRampPresent();
    Trace("WB_RAMP_READY " + epoch);
}

void WBRampSceneLifecycle()
{
    string mode;
    int epoch;
    int count;
    mode = GetEventData(); epoch = GetEventData(); count = GetEventData();
    rampReady = 0;
    rampEpoch = 0;
    if (mode == "loaded") WBRampInitialize(epoch);
}

void WBRampInput()
{
    int reload;
    int forward;
    float dt;
    dt = GetDeltaTime() * 0.001;
    if (dt > 0.05) dt = 0.05;
    forward = WindsBayHeldKey(87) - WindsBayHeldKey(83);
    if (forward != 0) WBRampStep(rampEpoch,1.4 * dt * forward);
    reload = WindsBayHeldKey(82);
    if (reload != 0 && rampReloadHeld == 0)
        Event("WindsBayEditorRequestSceneLifecycle", "l", 2);
    rampReloadHeld = reload;
    if (WindsBayHeldKey(27) != 0) ExitProgram();
}

void Main()
{
    if (EditorStart() == 0) { ExitProgram(); return; }
    WindsBaySetView(3.55,4.4,-5.7,0.56,-0.47);
    WBRampInitialize(wbSceneEpoch);
    SetEventHandler("WindsBayEditorSceneLifecycle", "WBRampSceneLifecycle", 0);
    SetEventHandler("frame", "WBRampInput", 0);
}
