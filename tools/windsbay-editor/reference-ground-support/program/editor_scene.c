#include "editor_world.c"
#include "ground_support.c"

float floorX;
float floorY;
float floorZ;
float floorV;
int floorGrounded;
int floorReady;
int floorEpoch;
int floorPending;
int floorInteractionHeld;

int WBFloorActorsLive()
{
    int i;
    if (wbSceneActive == 0 || editorCount != 5) return 0;
    for (i = 0; i < 5; i++)
        if (IsEntity(editorEntities[i]) == 0) return 0;
    return 1;
}

void WBFloorPresent()
{
    SendMessage(&editorEntities[4], "lffffffffffff", 20506, floorX, floorY, floorZ,
        1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0);
}

int WBFloorInitialize(int generation)
{
    floorReady = 0;
    floorGrounded = 0;
    floorV = 0.0;
    floorX = 0.0;
    floorY = 0.0;
    floorZ = -1.65;
    floorEpoch = 0;
    if (WBFloorActorsLive() == 0 || WBFloorFootprint(1, floorX, floorZ, floorY) != 1) return 0;
    if (WBFloorAbs(wbFloorHigh - floorY) > 0.02 || wbFloorHigh - wbFloorLow > 0.02) return 0;
    floorY = wbFloorHigh;
    floorReady = 1;
    floorGrounded = 1;
    floorEpoch = generation;
    WBFloorPresent();
    return 1;
}

// A rejection never moves or teleports the traveler. This controller only
// authorizes short same-layer steps within a supported flat-footprint envelope.
int WBFloorRequest(int generation, float dx, float dz)
{
    float len;
    float nx;
    float nz;
    float rise;
    if (floorReady == 0 || generation != floorEpoch || floorGrounded == 0 ||
        WBFloorActorsLive() == 0) return -1;
    if (WBFloorCoordinate(dx) == 0 || WBFloorCoordinate(dz) == 0) return -1;
    len = sqrt(dx * dx + dz * dz);
    if (len <= 0.00001 || len > 0.25) return -1;
    // A formerly grounded snapshot is not enough if its actual native
    // support has since left the query layer. Refuse rather than coast.
    if (WBFloorFootprint(1, floorX, floorZ, floorY) != 1 ||
        WBFloorAbs(wbFloorHigh - floorY) > 0.02)
    {
        floorReady = 0;
        floorGrounded = 0;
        floorV = 0.0;
        return -1;
    }
    nx = floorX + dx;
    nz = floorZ + dz;
    // Endpoint samples can both be supported across a short open seam.
    // Check one intermediate footprint with the same envelope. This is
    // still a bounded sample, not a continuous body or support sweep.
    if (WBFloorFootprint(1, floorX + 0.5 * dx, floorZ + 0.5 * dz, floorY) != 1) return 0;
    rise = wbFloorHigh - floorY;
    if (rise > 0.24 || rise < -0.36 || wbFloorHigh - wbFloorLow > 0.36) return 0;
    if (WBFloorFootprint(1, nx, nz, floorY) != 1) return 0;
    rise = wbFloorHigh - floorY;
    if (rise > 0.24 || rise < -0.36 || wbFloorHigh - wbFloorLow > 0.36) return 0;
    floorX = nx;
    floorZ = nz;
    if (rise < -0.03)
    {
        // A real lower floor has been measured, not a guessed target height.
        floorGrounded = 0;
        floorV = 0.0;
    }
    else floorY = wbFloorHigh;
    WBFloorPresent();
    return 1;
}

int WBFloorApplyFall(int generation, float dt)
{
    float next;
    if (floorReady == 0 || generation != floorEpoch || WBFloorActorsLive() == 0) return -1;
    if (floorGrounded != 0) return 0;
    if (WBFloorCoordinate(dt) == 0 || dt <= 0.0 || dt > 0.05) return -1;
    if (WBFloorFootprint(1, floorX, floorZ, floorY) != 1 ||
        wbFloorHigh > floorY + 0.001 || wbFloorHigh - wbFloorLow > 0.36)
    {
        floorReady = 0;
        floorV = 0.0;
        return -1;
    }
    floorV = floorV - 3.75 * dt;
    next = floorY + floorV * dt;
    if (next <= wbFloorHigh)
    {
        next = wbFloorHigh;
        floorV = 0.0;
        floorGrounded = 1;
    }
    floorY = next;
    WBFloorPresent();
    return 1;
}

void WBFloorSceneLifecycle()
{
    string mode;
    int epoch;
    int count;
    mode = GetEventData(); epoch = GetEventData(); count = GetEventData();
    if (mode == "loaded")
    {
        WBFloorInitialize(epoch);
        Trace("WB_FLOOR_LIFECYCLE loaded epoch=" + epoch + " ready=" + floorReady);
    }
    else
    {
        floorReady = 0;
        floorGrounded = 0;
        floorV = 0.0;
        floorEpoch = 0;
    }
}

void WBFloorInput()
{
    int request;
    int side;
    int fore;
    float dt;
    dt = GetDeltaTime() * 0.001;
    if (dt > 0.05) dt = 0.05;
    if (floorGrounded == 0) WBFloorApplyFall(floorEpoch,dt);
    else
    {
        side = WindsBayHeldKey(68) - WindsBayHeldKey(65);
        fore = WindsBayHeldKey(87) - WindsBayHeldKey(83);
        if (side != 0) WBFloorRequest(floorEpoch,1.35 * dt * side,0.0);
        if (fore != 0) WBFloorRequest(floorEpoch,0.0,1.35 * dt * fore);
    }
    request = WindsBayHeldKey(82);
    if (request != 0 && floorInteractionHeld == 0)
        Event("WindsBayEditorRequestSceneLifecycle", "l", 2);
    floorInteractionHeld = request;
    if (WindsBayHeldKey(27) != 0) ExitProgram();
}

void Main()
{
    if (EditorStart() == 0)
    {
        ExitProgram();
        return;
    }
    WindsBaySetView(3.55,4.4,-5.7,0.56,-0.47);
    WBFloorInitialize(wbSceneEpoch);
    Trace("WB_FLOOR_LIFECYCLE initial epoch=" + wbSceneEpoch + " ready=" + floorReady);
    SetEventHandler("WindsBayEditorSceneLifecycle", "WBFloorSceneLifecycle", 0);
    SetEventHandler("frame", "WBFloorInput", 0);
}
