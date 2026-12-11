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
string wbEditorDefaultClip[64];
string wbEditorAlternateClip[64];
string wbEditorStateZone[64];
int wbEditorAltBuilding;
int wbEditorAltStart[64];
int wbEditorAltLength[64];
float wbEditorAltRate[64];
int wbEditorStateActive[64];
int wbEditorStateRequested[64];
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
    wbEditorAltBuilding = 0;
    wbEditorClipId[index] = entityId;
    wbEditorDefaultClip[index] = clip;
    wbEditorClipStart[index] = wbEditorPoseCount;
    wbEditorClipCurrent[index] = wbEditorPoseCount;
    wbEditorClipRate[index] = 1.0 / fps;
    LayerDelObject(1, &editorEntities[current]);
    wbEditorClipCount++;
    Trace("WB_EDITOR_CLIP id=" + entityId + " asset=" + clip + " fps=" + fps);
}

void WBEditorBeginAlternate(string zone, string asset, int fps)
{
    int clip;
    clip = wbEditorClipCount - 1;
    wbEditorAltBuilding = 1;
    wbEditorAltStart[clip] = wbEditorPoseCount;
    wbEditorAltRate[clip] = 1.0 / fps;
    wbEditorStateZone[clip] = zone;
    wbEditorAlternateClip[clip] = asset;
}

void WBEditorReadClipTransition()
{
    int clip;
    string zone;
    string cue;
    string phase;
    zone = GetEventData();
    cue = GetEventData();
    phase = GetEventData();
    if (phase != "enter" && phase != "exit") return;
    // Stage the desired state, never switch while another event is being
    // emitted. Repeated samples in the same zone do not restart a clip.
    for (clip = 0; clip < wbEditorClipCount; clip++)
    {
        if (wbEditorAltLength[clip] > 0 && wbEditorStateZone[clip] != "" && wbEditorStateZone[clip] == zone)
        {
            if (phase == "enter") wbEditorStateRequested[clip] = 1;
            else wbEditorStateRequested[clip] = 0;
        }
    }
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
    if (wbEditorAltBuilding != 0)
    {
        wbEditorAltLength[clip]++;
    }
    else
    {
        if (wbEditorClipLength[clip] == 0) LayerAddObject(1, &wbEditorPoseEntity[slot], 100);
        wbEditorClipLength[clip]++;
    }
    wbEditorPoseCount++;
    return 1;
}

int WBEditorAddClipEvent(int frame, string name)
{
    int clip;
    int start;
    int length;
    clip = wbEditorClipCount - 1;
    if (clip < 0 || frame < 0 || wbEditorEventCount >= 256) return 0;
    start = wbEditorClipStart[clip];
    length = wbEditorClipLength[clip];
    if (wbEditorAltBuilding != 0)
    {
        start = wbEditorAltStart[clip];
        length = wbEditorAltLength[clip];
    }
    if (frame >= length) return 0;
    wbEditorEventClip[wbEditorEventCount] = clip;
    // Same event path; absolute pose separates equal frame numbers by state.
    wbEditorEventFrame[wbEditorEventCount] = start + frame;
    wbEditorEventName[wbEditorEventCount] = name;
    wbEditorEventCount++;
    return 1;
}

void WBEditorEmitClipEvents(int clip, int pose, int frame)
{
    int i;
    for (i = 0; i < wbEditorEventCount; i++)
    {
        if (wbEditorEventClip[i] == clip && wbEditorEventFrame[i] == pose)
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
    // The scene lifecycle attaches the shared interaction handler after spawn succeeds.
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
    int start;
    int end;
    float dt;
    float rate;
    float advance;
    string asset;
    dt = GetDeltaTime() * 0.001;
    if (dt > 0.05) dt = 0.05;
    for (clip = 0; clip < wbEditorClipCount; clip++)
    {
        advance = dt;
        start = wbEditorClipStart[clip];
        end = start + wbEditorClipLength[clip];
        rate = wbEditorClipRate[clip];
        asset = wbEditorDefaultClip[clip];
        if (wbEditorStateRequested[clip] != 0)
        {
            start = wbEditorAltStart[clip];
            end = start + wbEditorAltLength[clip];
            rate = wbEditorAltRate[clip];
            asset = wbEditorAlternateClip[clip];
        }
        if (wbEditorStateRequested[clip] != wbEditorStateActive[clip])
        {
            current = wbEditorClipCurrent[clip];
            LayerDelObject(1, &wbEditorPoseEntity[current]);
            LayerAddObject(1, &wbEditorPoseEntity[start], 100);
            wbEditorClipCurrent[clip] = start;
            wbEditorStateActive[clip] = wbEditorStateRequested[clip];
            wbEditorClipCarry[clip] = 0.0;
            wbEditorClipBirth[clip] = 0;
            Trace("WB_EDITOR_CLIP_STATE id=" + wbEditorClipId[clip] + " clip=" + asset);
        }
        WBEditorPlaceNPC(clip, dt);
        // Start after the extension is ready, so frame zero can reach listeners.
        if (wbEditorClipBirth[clip] == 0)
        {
            wbEditorClipBirth[clip] = 1;
            WBEditorEmitClipEvents(clip, start, 0);
            // This pose was selected during this tick. Its first visible frame
            // must not consume time from before selection, including on reload.
            // Keep the original cadence for ordinary clips without a transition.
            if (wbEditorAltLength[clip] > 0) advance = 0.0;
        }
        wbEditorClipCarry[clip] = wbEditorClipCarry[clip] + advance;
        while (wbEditorClipCarry[clip] >= rate)
        {
            wbEditorClipCarry[clip] = wbEditorClipCarry[clip] - rate;
            current = wbEditorClipCurrent[clip];
            nextPose = current + 1;
            if (nextPose >= end)
            {
                // An authored completion edge holds the last default pose for
                // its full duration. Use the existing state switch next frame
                // so no looping frame-zero event leaks before the alternate.
                if (wbEditorStateActive[clip] == 0 && wbEditorAltLength[clip] > 0 && wbEditorStateZone[clip] == "")
                {
                    wbEditorStateRequested[clip] = 1;
                    wbEditorClipCarry[clip] = 0.0;
                    break;
                }
                nextPose = start;
            }
            LayerDelObject(1, &wbEditorPoseEntity[current]);
            LayerAddObject(1, &wbEditorPoseEntity[nextPose], 100);
            wbEditorClipCurrent[clip] = nextPose;
            // Newly selected GM pose follows the same world patrol transform.
            WBEditorPlaceNPC(clip, 0.0);
            WBEditorEmitClipEvents(clip, nextPose, nextPose - start);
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
