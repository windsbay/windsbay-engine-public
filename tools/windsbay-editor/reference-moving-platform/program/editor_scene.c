#include "editor_world.c"
#include "ground_support.c"
#include "bsp_segment_step.c"

int rideEpoch;
int rideAttached;
int rideReady;
int ridePending;
int rideRetries;
int rideWarm;
int rideE;
int rideQ;
int rideR;
float deckX;
float targetX;
float riderX;
float riderY;
float riderZ;

void RidePose(int slot, float x, float y, float z)
{
    SendMessage(&editorEntities[slot], "lffffffffffff", 20506, x, y, z,
        1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0);
}

int RideOwned(int generation)
{
    if (generation <= 0 || generation != rideEpoch || generation != wbSceneEpoch ||
        wbSceneActive == 0 || wbScenePending != 0 || editorCount != 4) return 0;
    if (IsEntity(editorEntities[0]) == 0 || IsEntity(editorEntities[1]) == 0 ||
        IsEntity(editorEntities[2]) == 0 || IsEntity(editorEntities[3]) == 0) return 0;
    return 1;
}

// This authored reference reserves the 0.04 height band for the traveling
// deck; landing is separate at zero. The native API exposes hit depth, not
// collider identity. Do not mount arbitrary geometry at the reserved height.
int RideDeck(float x, float z)
{
    return WBFloorRay(1,x,z,0.050,0.030);
}

int RideSupport(float x, float z, int mode)
{
    int lane;
    int hit;
    float dx;
    float dz;
    for (lane = 0; lane < 5; lane++)
    {
        dx = 0.0; dz = 0.0;
        if (lane == 1) dx = -0.15;
        if (lane == 2) dx = 0.15;
        if (lane == 3) dz = -0.12;
        if (lane == 4) dz = 0.12;
        hit = 0;
        if (mode != 2) hit = RideDeck(x + dx,z + dz);
        if (mode != 1 && hit == 0)
            hit = WBFloorRay(1,x + dx,z + dz,0.010,-0.010);
        if (hit != 1) return 0;
    }
    return 1;
}

int RidePath(float x, float z, float ex, float ez)
{
    float dx;
    float dz;
    float len;
    float side;
    float ox;
    float oz;
    int lane;
    dx = ex-x; dz = ez-z;
    if (WBFloorCoordinate(dx) == 0 || WBFloorCoordinate(dz) == 0) return 0;
    len = sqrt(dx*dx+dz*dz);
    if (len < 0.00001 || len > 0.24) return 0;
    ex = ex + 0.035*dx/len; ez = ez + 0.035*dz/len;
    for (lane = 0; lane < 3; lane++)
    {
        side = (lane-1)*0.14; ox=side*dz/len; oz=side*dx/len;
        if (WBSegmentSolid(1,0.38,x+ox,z-oz,ex+ox,ez-oz) != 0) return 0;
        if (WBSegmentSolid(1,0.81,x+ox,z-oz,ex+ox,ez-oz) != 0) return 0;
    }
    return 1;
}

int RideWalk(int generation, float dx, float dz)
{
    float x;
    float z;
    if (RideOwned(generation) == 0 || rideReady == 0 || ridePending != 0) return -1;
    if (rideAttached != 0 && RideSupport(riderX,riderZ,1) == 0)
    {
        rideAttached = 0; rideReady = 0;
        return -1;
    }
    if (RideSupport(riderX,riderZ,0) == 0) return -1;
    x = riderX + dx; z = riderZ + dz;
    if (RidePath(riderX,riderZ,x,z) == 0 || RideSupport(x,z,0) == 0) return 0;
    riderX = x; riderZ = z;
    rideAttached = RideSupport(x,z,1);
    riderY = 0.0;
    if (RideDeck(x,z) == 1) riderY = 0.04;
    RidePose(3,riderX,riderY,riderZ);
    return 1;
}

int RideRequest(int generation, int direction)
{
    if (RideOwned(generation) == 0 || rideReady == 0 || ridePending != 0) return -1;
    if (direction != 1 && direction != -1) return -1;
    if (RideDeck(deckX,0.0) != 1)
    {
        rideAttached = 0; rideReady = 0;
        return -1;
    }
    if (rideAttached != 0)
    {
        if (RideSupport(riderX,riderZ,1) == 0)
        {
            rideAttached = 0; rideReady = 0;
            return -1;
        }
        // Check a subdivided physical path is not a capsule sweep. The stock
        // BSP trace sections here are only for the authored upright wall.
        if (RidePath(riderX,riderZ,riderX + 0.20*direction,riderZ) == 0) return 0;
    }
    // A mixed footprint is not a safely parked rider. A stationary
    // landing must fully support the rider before moving away unloaded.
    if (rideAttached == 0 && RideSupport(riderX,riderZ,2) == 0) return 0;
    targetX = deckX + 0.20*direction;
    if (targetX < -0.21 || targetX > 1.01) return 0;
    ridePending = direction;
    rideRetries = 4;
    RidePose(0,targetX,0.04,0.0);
    return 1;
}

void RideUpdate()
{
    float moved;
    float sign;
    if (RideOwned(rideEpoch) == 0)
    {
        rideAttached = 0; rideReady = 0; ridePending = 0;
        return;
    }
    if (rideWarm > 0)
    {
        rideWarm--;
        if (rideWarm == 0)
        {
            rideAttached = RideSupport(riderX,riderZ,1);
            rideReady = rideAttached;
            Trace("WB_RIDE_READY epoch=" + rideEpoch + " attached=" + rideAttached);
        }
        return;
    }
    if (ridePending == 0)
    {
        if (rideAttached != 0 && RideSupport(riderX,riderZ,1) == 0)
        {
            rideAttached = 0; rideReady = 0;
        }
        return;
    }
    // Old trailing sentinel must have cleared and the new leading one
    // must hit. No rider displacement on command acceptance alone.
    sign = ridePending;
    moved = targetX-deckX;
    if (RideDeck(deckX-0.56*sign,0.0) != 0 || RideDeck(targetX+0.56*sign,0.0) != 1)
    {
        Trace("WB_RIDE_PENDING old=" + RideDeck(deckX-0.56*sign,0.0) + " new=" + RideDeck(targetX+0.56*sign,0.0));
        rideRetries--;
        if (rideRetries > 0) return;
    }
    if (RideDeck(deckX-0.56*sign,0.0) != 0 || RideDeck(targetX+0.56*sign,0.0) != 1)
    {
        rideAttached = 0; rideReady = 0; ridePending = 0;
        return;
    }
    if (rideAttached != 0)
    {
        if (RideSupport(riderX+moved,riderZ,1) == 0 ||
            RidePath(riderX,riderZ,riderX+moved,riderZ) == 0)
        {
            rideAttached = 0; rideReady = 0; ridePending = 0;
            return;
        }
        riderX = riderX+moved;
        RidePose(3,riderX,riderY,riderZ);
    }
    deckX = targetX;
    ridePending = 0;
}

void RideReset(int generation)
{
    rideEpoch = generation; rideAttached = 0; rideReady = 0; ridePending = 0;
    rideWarm = 0; rideRetries = 0; deckX = 0.0; targetX = 0.0;
    riderX = 0.0; riderY = 0.04; riderZ = 0.0;
    if (generation > 0) rideWarm = 5;
}

void RideLifecycle()
{
    string mode;
    int generation;
    int count;
    mode = GetEventData(); generation = GetEventData(); count = GetEventData();
    RideReset(0);
    if (mode == "loaded" && count == 4 && generation == wbSceneEpoch) RideReset(generation);
}

void RideInput()
{
    int key;
    float dt;
    int lateral;
    int forward;
    RideUpdate();
    key = WindsBayHeldKey(69);
    if (key != 0 && rideE == 0) RideRequest(rideEpoch,1);
    rideE = key;
    key = WindsBayHeldKey(81);
    if (key != 0 && rideQ == 0) RideRequest(rideEpoch,-1);
    rideQ = key;
    key = WindsBayHeldKey(82);
    if (key != 0 && rideR == 0) Event("WindsBayEditorRequestSceneLifecycle","l",2);
    rideR = key;
    lateral = WindsBayHeldKey(68)-WindsBayHeldKey(65);
    forward = WindsBayHeldKey(87)-WindsBayHeldKey(83);
    dt = GetDeltaTime()*0.001;
    if (dt > 0.05) dt = 0.05;
    if (lateral != 0 || forward != 0) RideWalk(rideEpoch,dt*lateral,dt*forward);
    if (WindsBayHeldKey(27) != 0) ExitProgram();
}

void Main()
{
    if (EditorStart() == 0) { ExitProgram(); return; }
    WindsBaySetView(2.8,3.8,-4.8,0.51,-0.51);
    RideReset(wbSceneEpoch);
    SetEventHandler("WindsBayEditorSceneLifecycle","RideLifecycle",0);
    SetEventHandler("frame","RideInput",0);
}
