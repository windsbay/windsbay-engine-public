# Native local collision queries

LOCAL_COLLIDE snapshots BSP collision faces in a bounded box on an engine layer.
SetBox expects three positive half extents and a rigid transform; it returns
the number of clipped faces, zero for an empty box, or -1 for invalid or
incomplete queries (including a buffer limit of 8,192 faces). Test-only calls
return a presence flag without keeping any faces. GetFace enumerates clipped
world-space polygons. Trace reports the nearest two-sided point of intersection
as a fraction of the finite segment (0 through 1); a miss is 2. A zero-length
segment is a miss. The box boundary and ray endpoints allow at most 0.00001
world units of contact tolerance for legacy BSP float transforms. Endpoint
tolerance also cannot exceed 0.0001 of the segment length. Query instances
must stay on the engine thread.

Native scripts can use an axis-aligned box and do not need to hold a C++ object:

    native int WindsBayCountLocalFaces(int layer, float x, float y, float z, float hx, float hy, float hz);
    native float WindsBayTraceLocalFaces(int layer, float x, float y, float z, float hx, float hy, float hz,
        float ax, float ay, float az, float bx, float by, float bz);
    #libriary "WINDSBAY_COLLISION_SCRIPT_LIBRARY"

The first XYZ is the world-space box center; hx, hy and hz are half extents.
The two final XYZ triples are the world-space segment endpoints. Only actual
BSP colliders on that layer contribute. Render-only models are not implicitly
made collidable. The API does not move bodies, implement step-up, or introduce
a new physics provider.
