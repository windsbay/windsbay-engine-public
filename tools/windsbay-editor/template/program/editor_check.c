#include "editor_world.c"

int editorCheckFrame;

void EditorCheck()
{
    editorCheckFrame = editorCheckFrame + 1;
    if (editorCheckFrame == 20)
    {
        if (WindsBayCaptureFrame() != 0) Trace("WB_EDITOR_FRAME");
    }
    if (editorCheckFrame == 90)
    {
        Trace("WB_EDITOR_PASS");
        ExitProgram();
    }
}

void Main()
{
    if (EditorStart() == 0)
    {
        ExitProgram();
        return;
    }
    SetEventHandler("frame", "EditorCheck", 0);
}
