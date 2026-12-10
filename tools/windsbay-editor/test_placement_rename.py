from pathlib import Path
import os
from tempfile import TemporaryDirectory
import unittest

from placement_rename import fork_renamed_placement
from project_model import Project, ProjectError, SCENE, read_json
from scene_actions import ACTION_PATH, configure_scene_action
from scene_lod import LOD_PATH, configure_lod
from scene_selection import SELECTIONS, describe_selection, save_selection
from test_scene_lod import fixture as lod_fixture, row as lod_row
from test_trigger_rename import content, fixture as action_fixture


class PlacementRename(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "source"
        self.dest = self.root / "result"
        self.p = action_fixture(self.source)
        save_selection(self.p, "mechanisms", ["control", "lever"])

    def rename(self, new="winch", old="lever", **kwargs):
        return fork_renamed_placement(Project(self.source), old, new, self.dest, **kwargs)

    def test_exact_scene_selection_trigger_targets_and_unchanged_source(self):
        before = content(self.source)
        plan = self.rename(dry_run=True)
        self.assertEqual({name: row["references"] for name,row in plan["edits"].items()},
                         {SCENE: 1, SELECTIONS: 1, ACTION_PATH: 3})
        self.assertFalse(self.dest.exists())
        self.assertEqual(content(self.source), before)
        if os.name != "nt":
            self.skipTest("Stock directory publication requires Windows.")
        self.assertTrue(self.rename(dry_run=False, expected_plan=plan["planSHA256"])["saved"])
        after = content(self.dest)
        self.assertEqual(before.keys(), after.keys())
        self.assertEqual({k for k in after if after[k]!=before[k]}, set(plan["edits"]))
        self.assertEqual(content(self.source), before)
        clone = Project(self.dest)
        self.assertEqual([o.id for o in clone.objects], ["control", "winch"])
        self.assertEqual(describe_selection(clone, "mechanisms")["ids"], ["control", "winch"])
        self.assertEqual([a["object"] for a in read_json(self.dest / ACTION_PATH)[0]["actions"]], ["winch"]*3)
        with self.assertRaisesRegex(ProjectError, "new output directory"):
            self.rename(dry_run=False, expected_plan=plan["planSHA256"])
        self.assertEqual(content(self.dest), after)

    def test_lod_target_is_remapped_but_model_asset_foreign_ids_are_not(self):
        src = self.root / "lod"
        project = lod_fixture(src)
        configure_lod(project, lod_row())
        before = content(src)
        args = (project, "tower", "beacon", self.dest)
        plan = fork_renamed_placement(*args, dry_run=True)
        self.assertEqual(set(plan["edits"]), {SCENE, LOD_PATH})
        if os.name != "nt":
            self.skipTest("Stock directory publication requires Windows.")
        fork_renamed_placement(*args, dry_run=False, expected_plan=plan["planSHA256"])
        self.assertEqual(read_json(self.dest / LOD_PATH)[0], lod_row(object="beacon"))
        self.assertEqual(Project(self.dest).objects[0].model, "tower_near")
        self.assertEqual(content(src), before)

    def test_collisions_unsupported_clip_and_changed_bytes(self):
        before = content(self.source)
        for old,new in (("lever","CONTROL"),("lever","LEVER"),("control","boat"),("LEVER","boat")):
            with self.subTest(old=old,new=new), self.assertRaises(ProjectError):
                self.rename(new, old, dry_run=True)
        plan = self.rename(dry_run=True)
        path = self.source / SCENE
        path.write_bytes(before[SCENE]+b" ")
        with self.assertRaisesRegex(ProjectError,"plan SHA-256 differs"):
            self.rename(dry_run=False, expected_plan=plan["planSHA256"])
        self.assertFalse(self.dest.exists())
        self.assertEqual(content(self.source), {**before, SCENE:before[SCENE]+b" "})

    def test_reject_save_custom_script_and_unknown_reference(self):
        before = content(self.source)
        save = self.source / "profile"
        save.mkdir()
        (save / "unopened.dat").write_bytes(b"synthetic test checkpoint")
        with self.assertRaisesRegex(ProjectError,"recovery or save data"):
            self.rename(dry_run=True)
        (save / "unopened.dat").unlink()
        save.rmdir()
        script = self.source / "program/editor_scene.c"
        script.write_bytes(script.read_bytes()+b"\n// unsupported external subscriber\n")
        with self.assertRaisesRegex(ProjectError,"stock"):
            self.rename(dry_run=True)
        script.write_bytes(before["program/editor_scene.c"])
        ini = self.source / "engine.ini"
        ini.write_bytes(before["engine.ini"].replace(b"run = editor_scene.c", b"run = custom.c"))
        with self.assertRaisesRegex(ProjectError, "stock engine.ini routing"):
            self.rename(dry_run=True)
        ini.write_bytes(before["engine.ini"])
        unknown = self.source / "resource/triggers/unknown.json"
        unknown.write_text('{"custom": "lever"}')
        with self.assertRaisesRegex(ProjectError,"Unknown JSON sidecar"):
            self.rename(dry_run=True)
        unknown.unlink()
        self.assertEqual(content(self.source), before)
        self.assertFalse(self.dest.exists())

    def test_refuse_change_that_reorders_targets_on_same_native_event(self):
        self.p.add("post", "startup0", 2, 0, 0)
        self.p.save()
        configure_scene_action(self.p, dict(trigger="alpha", phase="enter", object="post",
            position=[3,0,0], yawDegrees=0, scale=1, seconds=.1))
        with self.assertRaisesRegex(ProjectError,"stock action order"):
            self.rename("winch", dry_run=True)
        self.assertFalse(self.dest.exists())

