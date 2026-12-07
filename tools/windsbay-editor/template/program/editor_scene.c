#include "editor_world.c"

int editorInteractHeld;

void EditorReadInput()
{
    float dt;
    int sideways;
    int forward;
    int interact;
    dt = GetDeltaTime() * 0.001;
    if (dt > 0.05) dt = 0.05;
    sideways = WindsBayHeldKey(68) - WindsBayHeldKey(65);
    forward = WindsBayHeldKey(87) - WindsBayHeldKey(83);
    editorViewX = editorViewX + 2.5 * dt * (cos(2.62) * sideways + sin(2.62) * forward);
    editorViewZ = editorViewZ + 2.5 * dt * (0.0 - sin(2.62) * sideways + cos(2.62) * forward);
    EditorView();
    interact = WindsBayHeldKey(69);
    if (interact != 0 && editorInteractHeld == 0)
    {
        // Ground aim point, not the elevated camera; game scenes can send the
        // same request using their own controlled character position.
        Event("WindsBayEditorRequestInteract", "fff", editorViewX + 6.0 * sin(2.62),
            0.64, editorViewZ + 6.0 * cos(2.62));
    }
    editorInteractHeld = interact;
    if (WindsBayHeldKey(27) != 0)
    {
        Trace("WB_EDITOR_EXIT");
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
    SetEventHandler("frame", "EditorReadInput", 0);
}
