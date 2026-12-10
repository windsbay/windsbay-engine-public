from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from editor_ui import EditorWindow
from project_model import SCENE, Project, ProjectError
from scene_groups import GroupRow
from scene_preflight import scene_preflight
from test_group_variant_apply import templates
from test_scene_history import editor_session


def place_row(root):
    templates(root)  # Original saved scene does not use variant's panel-b.
    p = Project(root)
    win, trace = editor_session(p)
    win.current = lambda: p
    win.discard_recovery = lambda _: None
    win.root = None
    win.camera_center = (0, 0)
    pose = GroupRow((-0.8, 0, 0.1), 0.0, 1.0, 2, 1.8)
    def accept(_root, _asset, _center, *, reference, preview_plan):
        return SimpleNamespace(result=pose, reviewed_pose=pose, reviewed_items=preview_plan(pose))
    with patch("editor_ui.GroupPlacementDialog", side_effect=accept):
        created = EditorWindow.choose_place_group(win, SimpleNamespace(
            kind="group", asset_id="variant", placeable=True))
    return p, win, trace, created


def snapshot(p, win):
    return (tuple(p.objects), tuple(p.history), tuple(p.redo_stack), win.selection,
            (p.root / SCENE).read_bytes())


class GroupPlacementHistory(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        self.p, self.win, self.trace, self.created = place_row(self.root)
        self.path = self.root / "resource/models/panel-b.gm"

    def test_batch_redo_refusal_keeps_history_selection_and_file(self):
        p, win = self.p, self.win
        self.assertEqual(len(self.created), 4)
        self.assertEqual(len(p.history), 1)
        self.assertEqual(len(p.objects), 7)
        EditorWindow.undo(win)
        self.assertEqual(len(p.objects), 3)
        win.selection = "wing"
        before = snapshot(p, win)
        asset = self.path.read_bytes()
        self.path.unlink()
        self.trace.clear()
        with self.assertRaisesRegex(ProjectError, r"group placement.*panel-b"):
            EditorWindow.redo(win)
        self.assertEqual(snapshot(p, win), before)
        self.assertEqual(self.trace, [])
        self.path.write_bytes(asset)
        EditorWindow.redo(win)
        self.assertEqual(tuple(p.objects[-4:]), self.created)
        self.assertEqual((self.root / SCENE).read_bytes(), before[-1])
        self.assertEqual(self.trace, ["invalidate","editor","native-frame"])

    def test_undo_of_already_saved_group_allows_removing_missing_member(self):
        p, win = self.p, self.win
        EditorWindow.save(win)
        saved = (self.root / SCENE).read_bytes()
        reopened = Project(self.root)
        self.assertEqual(reopened.objects, p.objects)
        self.assertFalse(reopened.can_undo or reopened.can_redo)
        asset = self.path.read_bytes()
        self.path.unlink()
        EditorWindow.undo(win)
        self.assertEqual(len(p.objects), 3)
        self.assertEqual((self.root / SCENE).read_bytes(), saved)
        EditorWindow.save(win)
        plain = Project(self.root)
        self.assertEqual(len(plain.objects), 3)
        self.assertFalse(plain.can_undo or plain.can_redo)
        before = snapshot(p, win)
        with self.assertRaisesRegex(ProjectError, r"group placement.*panel-b"):
            EditorWindow.redo(win)
        self.assertEqual(snapshot(p, win), before)
        self.path.write_bytes(asset)
        EditorWindow.redo(win)
        EditorWindow.save(win)
        self.assertEqual(Project(self.root).objects, reopened.objects)
        self.assertEqual((self.root / SCENE).read_bytes(), saved)
        self.assertTrue(scene_preflight(Project(self.root))["ok"])

    def test_stale_scene_refuses_and_new_branch_drops_group_redo(self):
        p, win = self.p, self.win
        EditorWindow.undo(win)
        scene = self.root / SCENE
        saved = scene.read_bytes()
        scene.write_bytes(saved + b" ")
        before = snapshot(p, win)
        with self.assertRaisesRegex(ProjectError, "Saved scene changed on disk"):
            EditorWindow.redo(win)
        self.assertEqual(snapshot(p, win), before)
        scene.write_bytes(saved)
        p.transform("wing", 0, 0, 1, 0)
        self.assertFalse(p.can_redo)
        self.assertEqual(len(p.objects), 3)

