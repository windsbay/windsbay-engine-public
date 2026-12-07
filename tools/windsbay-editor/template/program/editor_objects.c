// Sample objects. An editor export replaces this file with its own spawn list.
int SpawnEditorObjects()
{
    if (EditorSpawn("dispatch-board", "wb_quest_station", -0.75, 0.64, -1.65, 2.6) == 0) return 0;
    if (EditorSpawn("supply-chest", "wb_quest_chest", 0.8, 0.64, -0.95, 2.6) == 0) return 0;
    if (EditorSpawn("repair-table", "wb_quest_workbench", 0.9, 0.64, 0.8, 2.1) == 0) return 0;
    return 1;
}
