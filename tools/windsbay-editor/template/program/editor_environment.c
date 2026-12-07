int EditorLoadEnvironment()
{
    if (EditorAddWater() == 0) return 0;
    if (EditorLoadModel(&editorQuay, "wb_port") == 0)
    {
        Trace("WB_EDITOR_FAILED quay");
        return 0;
    }
    return 1;
}
