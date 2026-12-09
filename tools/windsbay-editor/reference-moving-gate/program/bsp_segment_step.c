// Native bounded multi-ray movement, not a body, shape sweep, or dynamics.
native int WindsBayCountLocalFaces(int layer, float x, float y, float z, float hx, float hy, float hz);
native float WindsBayTraceLocalFaces(int layer, float x, float y, float z, float hx, float hy, float hz,
    float ax, float ay, float az, float bx, float by, float bz);
#libriary "WINDSBAY_COLLISION_SCRIPT_LIBRARY"

float WBSegmentAbs(float input)
{
    if (input < 0.0) return 0.0 - input;
    return input;
}

// -1: failed/unavailable collection; 1: segment hit; 0: exact native miss.
// Count first because the historical trace API itself aliases failure and miss.
int WBSegmentSolid(int layer, float y, float ax, float az, float bx, float bz)
{
    float cx;
    float cz;
    float hx;
    float hz;
    float t;
    int count;
    cx = (ax + bx) * 0.5;
    cz = (az + bz) * 0.5;
    hx = WBSegmentAbs(bx - ax) * 0.5 + 0.018;
    hz = WBSegmentAbs(bz - az) * 0.5 + 0.018;
    count = WindsBayCountLocalFaces(layer, cx, y, cz, hx, 0.018, hz);
    if (count < 0) return -1;
    if (count == 0) return 0;
    t = WindsBayTraceLocalFaces(layer, cx, y, cz, hx, 0.018, hz, ax, y, az, bx, y, bz);
    if (t >= 0.0 && t <= 1.0) return 1;
    if (t == 2.0) return 0;
    return -1;
}

int WBPassageStepClear(float x, float z, float endX, float endZ)
{
    float dx;
    float dz;
    float len;
    float width;
    float offX;
    float offZ;
    int lane;
    int valid;
    dx = endX - x;
    dz = endZ - z;
    len = sqrt(dx * dx + dz * dz);
    valid = 0;
    if (len > 0.00001 && len <= 0.25) valid = 1;
    if (valid == 0) return 0;
    // Extend past the proposed point by a small contact margin, at two
    // heights. The three parallel lanes do not approximate vertical physics.
    endX = endX + 0.04 * dx / len;
    endZ = endZ + 0.04 * dz / len;
    for (lane = 0; lane < 3; lane++)
    {
        width = (lane - 1) * 0.14;
        offX = width * dz / len;
        offZ = width * dx / len;
        if (WBSegmentSolid(1, 0.38, x + offX, z - offZ, endX + offX, endZ - offZ) != 0) return 0;
        if (WBSegmentSolid(1, 0.81, x + offX, z - offZ, endX + offX, endZ - offZ) != 0) return 0;
    }
    return 1;
}
