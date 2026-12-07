native int WindsBaySetView(float x, float y, float z, float pitch, float yaw);
native int WindsBayCaptureFrame();
native int WindsBayHeldKey(int key);
#libriary "WINDSBAY_YARD_SCRIPT_LIBRARY"

int iScriptVersion = 54128;
object Render;
object editorQuay;
object editorWater;
object editorEntities[128];
int editorCount;
float editorViewX = -4.25;
float editorViewZ = 5.2;

int EditorLoadModel(ref entity, string model)
{
    if (CreateEntity(entity, "modelr") == 0) return 0;
    if (SendMessage(entity, "ls", 20500, model) == 0) return 0;
    SendMessage(entity, "ls", 20510, "WindsBayQuay");
    LayerAddObject(1, entity, 100);
    return 1;
}

int EditorSpawn(string id, string model, float x, float y, float z, float yaw)
{
    float c;
    float s;
    if (editorCount >= 128 || id == "" || model == "")
    {
        Trace("WB_EDITOR_FAILED invalid object id=" + id + " model=" + model);
        return 0;
    }
    if (EditorLoadModel(&editorEntities[editorCount], model) == 0)
    {
        Trace("WB_EDITOR_FAILED model id=" + id + " model=" + model);
        return 0;
    }
    c = cos(yaw);
    s = sin(yaw);
    SendMessage(&editorEntities[editorCount], "lffffffffffff", 20506, x, y, z,
        c, 0.0, 0.0 - s, 0.0, 1.0, 0.0, s, 0.0, c);
    editorCount = editorCount + 1;
    Trace("WB_EDITOR_OBJECT id=" + id + " model=" + model + " x=" + x + " y=" + y + " z=" + z + " yaw=" + yaw);
    return 1;
}

#include "editor_objects.c"
#include "editor_extension.c"

int EditorView()
{
    return WindsBaySetView(editorViewX, 4.35, editorViewZ, 0.41, 2.62);
}

int EditorAddWater()
{
    if (CreateEntity(&editorWater, "WindsBayHarborWater") == 0)
    {
        Trace("WB_EDITOR_FAILED water");
        return 0;
    }
    LayerAddObject(1, &editorWater, 90);
    return 1;
}

// Blank projects define their own environment instead of implicitly loading
// the legacy quay. The sample template still loads it unchanged.
#include "editor_environment.c"

int EditorStart()
{
    Render.BackColor = 11582671;
    if (EditorLoadEnvironment() == 0) return 0;
    if (SpawnEditorObjects() == 0)
    {
        Trace("WB_EDITOR_FAILED spawn list");
        return 0;
    }
    if (EditorView() == 0)
    {
        Trace("WB_EDITOR_FAILED camera");
        return 0;
    }
    WindsBayExtensionReady();
    Trace("WB_EDITOR_READY objects=" + editorCount);
    return 1;
}
