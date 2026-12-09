// Native support samples for bounded flat BSP scenes, not a body sweep.
native int WindsBayCountLocalFaces(int layer, float x, float y, float z, float hx, float hy, float hz);
native float WindsBayTraceLocalFaces(int layer, float x, float y, float z, float hx, float hy, float hz,
    float ax, float ay, float az, float bx, float by, float bz);
#libriary "WINDSBAY_COLLISION_SCRIPT_LIBRARY"

float wbFloorSample;
float wbFloorHigh;
float wbFloorLow;

float WBFloorAbs(float input)
{
    if (input < 0.0) return 0.0 - input;
    return input;
}

int WBFloorCoordinate(float n)
{
    if (n >= -1000.0 && n <= 1000.0) return 1;
    return 0;
}

// -1 = unavailable/invalid; 0 = no support; 1 = exact native hit.
// The result is a measured world coordinate, not inferred from render bounds.
int WBFloorRay(int layer, float x, float z, float high, float low)
{
    float middle;
    float halfY;
    float result;
    int count;
    if (WBFloorCoordinate(x) == 0 || WBFloorCoordinate(z) == 0 ||
        WBFloorCoordinate(high) == 0 || WBFloorCoordinate(low) == 0) return -1;
    if (layer < 0 || layer >= 32 || high <= low || high - low > 2.0) return -1;
    middle = (high + low) * 0.5;
    halfY = (high - low) * 0.5 + 0.008;
    count = WindsBayCountLocalFaces(layer, x, middle, z, 0.012, halfY, 0.012);
    if (count < 0) return -1;
    if (count == 0) return 0;
    result = WindsBayTraceLocalFaces(layer, x, middle, z, 0.012, halfY, 0.012, x, high, z, x, low, z);
    if (result == 2.0) return 0;
    if (result >= 0.0 && result <= 1.0)
    {
        wbFloorSample = high + (low - high) * result;
        return 1;
    }
    return -1;
}

int WBFloorFootprint(int layer, float x, float z, float feetY)
{
    int lane;
    int hit;
    float dx;
    float dz;
    float top;
    float bottom;
    top = feetY + 0.75;
    bottom = feetY - 0.80;
    // Centre plus four offsets: do not snap to a single isolated hit.
    for (lane = 0; lane < 5; lane++)
    {
        dx = 0.0; dz = 0.0;
        if (lane == 1) dx = -0.15;
        if (lane == 2) dx = 0.15;
        if (lane == 3) dz = -0.12;
        if (lane == 4) dz = 0.12;
        hit = WBFloorRay(layer, x + dx, z + dz, top, bottom);
        if (hit != 1) return hit;
        if (lane == 0)
        {
            wbFloorHigh = wbFloorSample;
            wbFloorLow = wbFloorSample;
        }
        if (wbFloorSample > wbFloorHigh) wbFloorHigh = wbFloorSample;
        if (wbFloorSample < wbFloorLow) wbFloorLow = wbFloorSample;
    }
    return 1;
}
