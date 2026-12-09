// Press E in the ordinary stock entry: use its existing interaction channel.
void PairExampleInteract()
{
    float x;
    float y;
    float z;
    string aim;
    x = GetEventData();
    y = GetEventData();
    z = GetEventData();
    if (WBEditorCurrentSceneID() == "primary") aim = "alternate";
    else aim = "primary";
    Event("WindsBayEditorRequestSceneSwitch", "sl", aim, WBEditorCurrentSceneEpoch());
}

void WindsBayExtensionReady()
{
    SetEventHandler("WindsBayEditorRequestInteract", "PairExampleInteract", 0);
}
