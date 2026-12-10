"""Portable editor-command coverage for in-session lighting history."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from editor_ui import EditorWindow
from project_model import MANIFEST, SCENE, Project, ProjectError, read_json, stage_empty
from scene_lighting import FEATURES, LIGHTING_PATH, configure_lighting, read_lighting_snapshot
from services import TEMPLATE


def window(project):
    trace = []
    v = SimpleNamespace(
        busy=False, active=True, invalidate=lambda: trace.append("invalidate"),
        refresh=lambda: trace.append("viewport"),
    )
    w = SimpleNamespace(project=project, runtime_viewport=v, refresh=lambda: trace.append("editor"))
    w.step_scene_history = lambda **kwargs: EditorWindow.step_scene_history(w, **kwargs)
    return w, trace


class LightingHistoryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        manifest, _ = read_json(TEMPLATE / MANIFEST)
        stage_empty(SimpleNamespace(root=TEMPLATE, manifest={**manifest, "id": "lighting-history-test"}),
                    self.root, water=False)
        self.project = Project(self.root)
        self.path = self.root / LIGHTING_PATH
        self.window, self.trace = window(self.project)
        self.flags = dict.fromkeys(FEATURES, False)

    def apply(self, profile):
        current, previous = read_lighting_snapshot(self.root)
        return EditorWindow.apply_scene_lighting(self.window, self.project, profile,
                                                 current, previous, self.flags)

    def test_initial_apply_undo_redo_and_reopen(self):
        scene = (self.root / SCENE).read_bytes()
        self.apply("day")
        stamped = self.path.read_bytes()
        self.assertTrue(self.project.history_changes_lighting())
        EditorWindow.undo(self.window)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.trace, ["invalidate", "editor", "viewport"])
        self.assertTrue(self.project.history_changes_lighting(redo=True))
        EditorWindow.redo(self.window)
        self.assertEqual(self.path.read_bytes(), stamped)
        self.assertEqual((self.root / SCENE).read_bytes(), scene)
        self.assertFalse(self.project.dirty)
        reopened = Project(self.root)
        self.assertFalse(reopened.can_undo or reopened.can_redo)
        self.assertEqual(read_lighting_snapshot(self.root)[1], stamped)

    def test_noop_preserves_exact_bytes_and_redo(self):
        configure_lighting(self.project, "day", **self.flags)
        data, _ = read_lighting_snapshot(self.root)
        previous = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.path.write_bytes(previous)
        self.apply("dusk")
        EditorWindow.undo(self.window)
        self.assertEqual(self.path.read_bytes(), previous)
        self.apply("day")
        self.assertFalse(self.project.can_undo)
        self.assertTrue(self.project.can_redo)
        self.assertEqual(self.path.read_bytes(), previous)

    def test_stale_dialog_and_history_never_override_other_writer(self):
        stale = read_lighting_snapshot(self.root)
        self.apply("day")
        local = self.path.read_bytes()
        configure_lighting(Project(self.root), "overcast", **self.flags)
        external = self.path.read_bytes()
        with self.assertRaisesRegex(ProjectError, "changed on disk"):
            EditorWindow.apply_scene_lighting(self.window, self.project, "dusk", *stale, self.flags)
        with self.assertRaisesRegex(ProjectError, "changed on disk"):
            EditorWindow.undo(self.window)
        self.assertEqual(self.path.read_bytes(), external)
        self.assertTrue(self.project.can_undo)
        self.assertFalse(self.project.can_redo)
        self.path.write_bytes(local)
        EditorWindow.undo(self.window)
        self.assertFalse(self.path.exists())
        configure_lighting(Project(self.root), "dusk", **self.flags)
        other = self.path.read_bytes()
        with self.assertRaisesRegex(ProjectError, "changed on disk"):
            EditorWindow.redo(self.window)
        self.assertEqual(self.path.read_bytes(), other)
        self.assertTrue(self.project.can_redo)

    def test_busy_or_failed_write_does_not_consume_history(self):
        self.apply("day")
        stamped = self.path.read_bytes()
        self.window.runtime_viewport.busy = True
        with self.assertRaisesRegex(ProjectError, "current capture"):
            EditorWindow.undo(self.window)
        self.assertEqual(self.path.read_bytes(), stamped)
        self.window.runtime_viewport.busy = False
        EditorWindow.undo(self.window)
        with patch("scene_lighting.replace_bytes", side_effect=OSError("test failure")):
            with self.assertRaises(OSError):
                EditorWindow.redo(self.window)
        self.assertFalse(self.path.exists())
        self.assertTrue(self.project.can_redo)
        EditorWindow.redo(self.window)
        self.assertEqual(self.path.read_bytes(), stamped)

    def test_compatible_advanced_lighting_is_kept_and_legacy_refused(self):
        configure_lighting(self.project, "day", sun_direction=[.5, .5, 0],
                           point_light=[1, 2, 0, 3, 1, .6, .4, 2], **self.flags)
        before, raw = read_lighting_snapshot(self.root)
        self.apply("dusk")
        after, before_refused = read_lighting_snapshot(self.root)
        self.assertEqual(after, {**before, "profile": "dusk"})
        with self.assertRaisesRegex(ProjectError, "incompatible profile"):
            self.apply("legacy")
        self.assertEqual(self.path.read_bytes(), before_refused)
        EditorWindow.undo(self.window)
        self.assertEqual(self.path.read_bytes(), raw)

    def test_new_operation_invalidates_redo(self):
        self.apply("day")
        EditorWindow.undo(self.window)
        self.apply("overcast")
        self.assertFalse(self.project.can_redo)
        self.assertEqual(read_lighting_snapshot(self.root)[0]["profile"], "overcast")


if __name__ == "__main__":
    unittest.main()

