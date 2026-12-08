object wbEditorPoseEntity[128];
int wbEditorPoseCount;
int wbEditorClipCount;
int wbEditorClipStart[64];
int wbEditorClipLength[64];
int wbEditorClipCurrent[64];
float wbEditorClipRate[64];
float wbEditorClipCarry[64];
int wbEditorClipTraced[64];
string wbEditorClipId[64];
int wbEditorClipBirth[64];
int wbEditorEventCount;
int wbEditorEventClip[256];
int wbEditorEventFrame[256];
string wbEditorEventName[256];
int wbEditorNPCCount;
// Zero means the project left the public external position stream in control.
int wbEditorTriggerNPCSlot;
int wbEditorNPCEnabled[64];
float wbEditorNPCBaseX[64];
float wbEditorNPCBaseZ[64];
float wbEditorNPCX[64];
float wbEditorNPCY[64];
float wbEditorNPCZ[64];
float wbEditorNPCOffsetX[64];
float wbEditorNPCOffsetZ[64];
float wbEditorNPCAngle[64];
float wbEditorNPCScale[64];
float wbEditorNPCSeconds[64];
float wbEditorNPCPhase[64];
float wbEditorNPCInteractionR2[64];
string wbEditorNPCCue[64];
// Each clip has a private slot of eight bounded route legs.
int wbEditorNPCLegCount[64];
int wbEditorNPCLegIndex[64];
float wbEditorNPCLegElapsed[64];
float wbEditorNPCLegX[512];
float wbEditorNPCLegZ[512];
float wbEditorNPCLegTravel[512];
float wbEditorNPCLegHold[512];
float wbEditorNPCLegYaw[512];

void WBEditorUseMaterial(string entityId, string material, string technique)
{
    int current;
    current = editorCount - 1;
    SendMessage(&editorEntities[current], "ls", 20510, technique);
    Trace("WB_EDITOR_MATERIAL id=" + entityId + " asset=" + material + " technique=" + technique);
}

void WBEditorBeginClip(string entityId, string clip, int fps)
{
    int index;
    int current;
    index = wbEditorClipCount;
    current = editorCount - 1;
    wbEditorClipId[index] = entityId;
    wbEditorClipStart[index] = wbEditorPoseCount;
    wbEditorClipCurrent[index] = wbEditorPoseCount;
    wbEditorClipRate[index] = 1.0 / fps;
    LayerDelObject(1, &editorEntities[current]);
    wbEditorClipCount++;
    Trace("WB_EDITOR_CLIP id=" + entityId + " asset=" + clip + " fps=" + fps);
}

int WBEditorAddClipFrame(string model, string technique, float x, float y, float z, float yaw, float scale)
{
    int clip;
    int slot;
    float c;
    float s;
    clip = wbEditorClipCount - 1;
    slot = wbEditorPoseCount;
    if (CreateEntity(&wbEditorPoseEntity[slot], "modelr") == 0) return 0;
    if (SendMessage(&wbEditorPoseEntity[slot], "ls", 20500, model) == 0) return 0;
    SendMessage(&wbEditorPoseEntity[slot], "ls", 20510, technique);
    c = cos(yaw) * scale;
    s = sin(yaw) * scale;
    SendMessage(&wbEditorPoseEntity[slot], "lffffffffffff", 20506, x, y, z,
        c, 0.0, 0.0 - s, 0.0, scale, 0.0, s, 0.0, c);
    if (wbEditorClipLength[clip] == 0) LayerAddObject(1, &wbEditorPoseEntity[slot], 100);
    wbEditorClipLength[clip]++;
    wbEditorPoseCount++;
    return 1;
}

int WBEditorAddClipEvent(int frame, string name)
{
    int clip;
    clip = wbEditorClipCount - 1;
    if (clip < 0 || frame < 0 || frame >= wbEditorClipLength[clip] || wbEditorEventCount >= 256)
        return 0;
    wbEditorEventClip[wbEditorEventCount] = clip;
    wbEditorEventFrame[wbEditorEventCount] = frame;
    wbEditorEventName[wbEditorEventCount] = name;
    wbEditorEventCount++;
    return 1;
}

void WBEditorEmitClipEvents(int clip, int frame)
{
    int i;
    for (i = 0; i < wbEditorEventCount; i++)
    {
        if (wbEditorEventClip[i] == clip && wbEditorEventFrame[i] == frame)
        {
            Trace("WB_EDITOR_CLIP_EVENT id=" + wbEditorClipId[clip] + " cue=" + wbEditorEventName[i] + " frame=" + frame);
            // Event name is fixed, only validated scene id/cue/index are data.
            Event("WindsBayEditorClipEvent", "ssl", wbEditorClipId[clip], wbEditorEventName[i], frame);
        }
    }
}

// A scene requests interaction with the caller's world position. Only the
// nearest visible NPC in its authored range receives the request.
int WBEditorInteractAt(float x, float y, float z)
{
    int clip;
    int closest;
    float dx;
    float dy;
    float dz;
    float distance2;
    float best;
    closest = -1;
    best = 26.0;
    for (clip = 0; clip < wbEditorClipCount; clip++)
    {
        if (wbEditorNPCEnabled[clip] != 0)
        {
            dx = x - wbEditorNPCX[clip];
            dy = y - wbEditorNPCY[clip];
            dz = z - wbEditorNPCZ[clip];
            distance2 = dx*dx + dy*dy + dz*dz;
            if (distance2 <= wbEditorNPCInteractionR2[clip] && distance2 < best)
            {
                best = distance2;
                closest = clip;
            }
        }
    }
    if (closest < 0) return 0;
    Trace("WB_EDITOR_NPC_INTERACT id=" + wbEditorClipId[closest] + " cue=" + wbEditorNPCCue[closest]);
    Event("WindsBayEditorNPCAction", "ss", wbEditorClipId[closest], wbEditorNPCCue[closest]);
    return 1;
}

void WBEditorReadInteract()
{
    float x;
    float y;
    float z;
    x = GetEventData();
    y = GetEventData();
    z = GetEventData();
    WBEditorInteractAt(x, y, z);
}

int WBEditorBindNPC(float x, float y, float z, float scale, float dx, float dz, float angle,
    float seconds, float radius, string cue)
{
    int clip;
    clip = wbEditorClipCount - 1;
    if (clip < 0 || seconds < 0.5 || radius < 0.2 || wbEditorNPCEnabled[clip] != 0)
        return 0;
    wbEditorNPCEnabled[clip] = 1;
    wbEditorNPCBaseX[clip] = x;
    wbEditorNPCBaseZ[clip] = z;
    wbEditorNPCX[clip] = x;
    wbEditorNPCY[clip] = y;
    wbEditorNPCZ[clip] = z;
    wbEditorNPCScale[clip] = scale;
    wbEditorNPCOffsetX[clip] = dx;
    wbEditorNPCOffsetZ[clip] = dz;
    wbEditorNPCAngle[clip] = angle;
    wbEditorNPCSeconds[clip] = seconds;
    wbEditorNPCInteractionR2[clip] = radius * radius;
    wbEditorNPCCue[clip] = cue;
    if (wbEditorNPCCount == 0)
        SetEventHandler("WindsBayEditorRequestInteract", "WBEditorReadInteract", 0);
    wbEditorNPCCount++;
    Trace("WB_EDITOR_NPC_BOUND id=" + wbEditorClipId[clip] + " cue=" + cue);
    return 1;
}

int WBEditorAddNPCWaypoint(float x, float z, float travel, float hold, float yaw)
{
    int clip;
    int slot;
    clip = wbEditorClipCount - 1;
    if (clip < 0 || wbEditorNPCEnabled[clip] == 0 || wbEditorNPCLegCount[clip] >= 8 ||
        travel < 0.5 || hold < 0.0) return 0;
    slot = clip * 8 + wbEditorNPCLegCount[clip];
    wbEditorNPCLegX[slot] = x;
    wbEditorNPCLegZ[slot] = z;
    wbEditorNPCLegTravel[slot] = travel;
    wbEditorNPCLegHold[slot] = hold;
    wbEditorNPCLegYaw[slot] = yaw;
    wbEditorNPCLegCount[clip]++;
    return 1;
}

float WBEditorAdvanceNPCRoute(int clip, float elapsed)
{
    int leg;
    int slot;
    float current;
    float travel;
    float duration;
    float ratio;
    float startX;
    float startZ;
    leg = wbEditorNPCLegIndex[clip];
    slot = clip * 8 + leg;
    current = wbEditorNPCLegElapsed[clip] + elapsed;
    travel = wbEditorNPCLegTravel[slot];
    duration = travel + wbEditorNPCLegHold[slot];

    // Report arrival exactly once, including when a leg has no dwell.
    if (wbEditorNPCLegElapsed[clip] < travel && current >= travel)
    {
        wbEditorNPCX[clip] = wbEditorNPCBaseX[clip] + wbEditorNPCLegX[slot];
        wbEditorNPCZ[clip] = wbEditorNPCBaseZ[clip] + wbEditorNPCLegZ[slot];
        Event("WindsBayEditorNPCWaypoint", "sl", wbEditorClipId[clip], leg + 1);
    }
    // Tick dt is <= .05s and each travel is >= .5s; at most one
    // completed leg per tick. Carry overflow to the next leg.
    if (current >= duration)
    {
        current = current - duration;
        leg++;
        if (leg >= wbEditorNPCLegCount[clip]) leg = 0;
        slot = clip * 8 + leg;
        travel = wbEditorNPCLegTravel[slot];
    }
    wbEditorNPCLegIndex[clip] = leg;
    wbEditorNPCLegElapsed[clip] = current;
    startX = 0.0;
    startZ = 0.0;
    if (leg > 0)
    {
        startX = wbEditorNPCLegX[slot - 1];
        startZ = wbEditorNPCLegZ[slot - 1];
    }
    ratio = current / travel;
    if (ratio > 1.0) ratio = 1.0;
    wbEditorNPCX[clip] = wbEditorNPCBaseX[clip] + startX + (wbEditorNPCLegX[slot] - startX) * ratio;
    wbEditorNPCZ[clip] = wbEditorNPCBaseZ[clip] + startZ + (wbEditorNPCLegZ[slot] - startZ) * ratio;
    return wbEditorNPCLegYaw[slot];
}

void WBEditorPlaceNPC(int clip, float elapsed)
{
    float phase;
    float ratio;
    float yaw;
    float c;
    float s;
    float scale;
    int slot;
    if (wbEditorNPCEnabled[clip] == 0) return;
    if (wbEditorNPCLegCount[clip] > 0)
    {
        yaw = WBEditorAdvanceNPCRoute(clip, elapsed);
    }
    else
    {
        phase = wbEditorNPCPhase[clip] + elapsed / wbEditorNPCSeconds[clip];
        if (phase >= 2.0) phase = phase - 2.0;
        wbEditorNPCPhase[clip] = phase;
        ratio = phase;
        yaw = wbEditorNPCAngle[clip];
        if (phase >= 1.0)
        {
            ratio = 2.0 - phase;
            yaw = yaw + 3.14159265;
        }
        wbEditorNPCX[clip] = wbEditorNPCBaseX[clip] + wbEditorNPCOffsetX[clip] * ratio;
        wbEditorNPCZ[clip] = wbEditorNPCBaseZ[clip] + wbEditorNPCOffsetZ[clip] * ratio;
    }
    scale = wbEditorNPCScale[clip];
    c = cos(yaw) * scale;
    s = sin(yaw) * scale;
    slot = wbEditorClipCurrent[clip];
    SendMessage(&wbEditorPoseEntity[slot], "lffffffffffff", 20506,
        wbEditorNPCX[clip], wbEditorNPCY[clip], wbEditorNPCZ[clip],
        c, 0.0, 0.0 - s, 0.0, scale, 0.0, s, 0.0, c);
}

void WBEditorTickClips()
{
    int clip;
    int current;
    int nextPose;
    int end;
    float dt;
    dt = GetDeltaTime() * 0.001;
    if (dt > 0.05) dt = 0.05;
    for (clip = 0; clip < wbEditorClipCount; clip++)
    {
        WBEditorPlaceNPC(clip, dt);
        // Start after the extension is ready, so frame zero can reach listeners.
        if (wbEditorClipBirth[clip] == 0)
        {
            wbEditorClipBirth[clip] = 1;
            WBEditorEmitClipEvents(clip, 0);
        }
        wbEditorClipCarry[clip] = wbEditorClipCarry[clip] + dt;
        while (wbEditorClipCarry[clip] >= wbEditorClipRate[clip])
        {
            wbEditorClipCarry[clip] = wbEditorClipCarry[clip] - wbEditorClipRate[clip];
            current = wbEditorClipCurrent[clip];
            nextPose = current + 1;
            end = wbEditorClipStart[clip] + wbEditorClipLength[clip];
            if (nextPose >= end) nextPose = wbEditorClipStart[clip];
            LayerDelObject(1, &wbEditorPoseEntity[current]);
            LayerAddObject(1, &wbEditorPoseEntity[nextPose], 100);
            wbEditorClipCurrent[clip] = nextPose;
            // Newly selected GM pose follows the same world patrol transform.
            WBEditorPlaceNPC(clip, 0.0);
            WBEditorEmitClipEvents(clip, nextPose - wbEditorClipStart[clip]);
            if (wbEditorClipTraced[clip] == 0)
            {
                wbEditorClipTraced[clip] = 1;
                Trace("WB_EDITOR_CLIP_FRAME id=" + wbEditorClipId[clip]);
            }
        }
    }
    // Sample exactly once after the selected patrol and any pose swap use its
    // authoritative world transform. An unconfigured scene emits no sample.
    if (wbEditorTriggerNPCSlot > 0)
    {
        clip = wbEditorTriggerNPCSlot - 1;
        Event("WBInternalEditorNPCPosition", "fff",
            wbEditorNPCX[clip], wbEditorNPCY[clip], wbEditorNPCZ[clip]);
    }
}
