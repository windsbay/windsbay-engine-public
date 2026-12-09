// Capture the real scene frame if the existing diagnostic script-capture flag
// has been set by the user or isolated test. Ordinary preview needs no capture.
int sunStationFrames;

void SunStationFrame()
{
    sunStationFrames++;
    if (sunStationFrames == 42)
    {
        if (WindsBayCaptureFrame() != 0) Trace("WB_SUN_STATION_CAPTURE");
    }
}

void WindsBayExtensionReady()
{
    SetEventHandler("frame", "SunStationFrame", 0);
}
