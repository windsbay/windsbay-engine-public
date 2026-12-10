"""Stock placement and lighting share guarded editor history, not saved drafts."""
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from editor_ui import EditorWindow
from project_model import MANIFEST, SCENE, Project, ProjectError, locked_project, read_json, stage_empty
from scene_lighting import FEATURES, LIGHTING_PATH, read_lighting_snapshot

EDITOR = Path(__file__).parent
_spec = importlib.util.spec_from_file_location("history_first_party_panel", EDITOR / "reference-use-zone/make_reference.py")
_fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fixture)


def editor_session(project):
    trace = []
    viewport = SimpleNamespace(busy=False, active=True, invalidate=lambda: trace.append("invalidate"),
                               refresh=lambda: trace.append("native-frame"))
    window = SimpleNamespace(project=project, runtime_viewport=viewport, refresh=lambda: trace.append("editor"),
                             selection="placard", status=SimpleNamespace(set=lambda _:None),
                             snap_steps=lambda: dict(grid=0.0, angle=0.0, scale_step=0.0))
    window.step_scene_history = lambda **kw: EditorWindow.step_scene_history(window, **kw)
    return window, trace


class SceneHistoryTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        template = EDITOR / "template"
        stage_empty(SimpleNamespace(root=template, manifest=read_json(template / MANIFEST)[0]),
                    self.root, water=False)
        _fixture.panel(self.root,"copied_panel",1.3,1.8,0xFFD49D46)
        p = Project(self.root)
        p.add("placard", "copied_panel", -1, 0, 0)
        p.add("neighbor", "copied_panel", 1, 0, 0)
        p.save()
        self.p = Project(self.root)
        self.win, self.trace = editor_session(self.p)
        self.saved = (self.root / SCENE).read_bytes()
        self.flags = dict.fromkeys(FEATURES,False)

    def transform(self, x, y, z, yaw, scale):
        self.win.values = [SimpleNamespace(get=lambda v=v:str(v)) for v in (x,y,z,yaw,scale)]
        return EditorWindow.apply_transform(self.win)

    def lighting(self, profile):
        return EditorWindow.apply_scene_lighting(self.win,self.p,profile,
                                                  *read_lighting_snapshot(self.root),self.flags)

    def snapshot(self):
        return tuple(self.p.objects), tuple(self.p.history), tuple(self.p.redo_stack), (self.root/SCENE).read_bytes()

    def test_numeric_transform_and_lighting_step_chronology(self):
        origin = tuple(self.p.objects)
        first = self.transform(-0.2,0.2,-0.5,35,1.2)
        self.lighting("dusk")
        dusk = (self.root/LIGHTING_PATH).read_bytes()
        last = self.transform(0.1,0.3,-0.6,65,1.3)
        self.trace.clear()
        EditorWindow.undo(self.win)
        self.assertEqual(self.p.find("placard"),first)
        self.assertEqual((self.root/LIGHTING_PATH).read_bytes(),dusk)
        EditorWindow.undo(self.win)
        self.assertFalse((self.root/LIGHTING_PATH).exists())
        self.assertEqual(self.p.find("placard"),first)
        EditorWindow.undo(self.win)
        self.assertEqual(tuple(self.p.objects),origin)
        self.assertFalse(self.p.dirty)
        for _ in range(3):
            EditorWindow.redo(self.win)
        self.assertEqual(self.p.find("placard"),last)
        self.assertEqual(self.p.find("neighbor"),origin[1])
        self.assertEqual(self.trace,["invalidate","editor","native-frame"]*6)
        self.assertEqual((self.root/SCENE).read_bytes(),self.saved)
        self.assertEqual((self.root/LIGHTING_PATH).read_bytes(),dusk)
        self.assertTrue(self.p.dirty)
        self.p.save()
        reopened=Project(self.root)
        self.assertEqual(tuple(reopened.objects),tuple(self.p.objects))
        self.assertFalse(reopened.can_undo or reopened.can_redo)

    def test_stale_saved_scene_refuses_undo_and_redo_without_steps(self):
        self.transform(-0.2,0.2,-0.5,35,1.2)
        disk=Project(self.root)
        disk.transform("neighbor",2,0,0,0);disk.save()
        before=self.snapshot()
        self.trace.clear()
        with self.assertRaisesRegex(ProjectError,"Saved scene changed on disk"):
            EditorWindow.undo(self.win)
        self.assertEqual(before,self.snapshot())
        self.assertEqual(self.trace,[])
        (self.root/SCENE).write_bytes(self.saved)
        EditorWindow.undo(self.win)
        # A semantically identical payload but different exact bytes also invalidates history.
        (self.root/SCENE).write_bytes(self.saved+b" ")
        before=self.snapshot()
        self.trace.clear()
        with self.assertRaisesRegex(ProjectError,"Saved scene changed on disk"):
            EditorWindow.redo(self.win)
        self.assertEqual(before,self.snapshot())
        self.assertEqual(self.trace,[])

    def test_stale_scene_also_guards_lighting_on_shared_timeline(self):
        self.transform(-0.2,0.2,-0.5,35,1.2)
        self.lighting("day")
        daylight=(self.root/LIGHTING_PATH).read_bytes()
        (self.root/SCENE).write_bytes(self.saved+b" ")
        before=self.snapshot()
        with self.assertRaisesRegex(ProjectError,"Saved scene changed on disk"):
            EditorWindow.undo(self.win)
        self.assertEqual(before,self.snapshot())
        self.assertEqual((self.root/LIGHTING_PATH).read_bytes(),daylight)

    def test_same_revision_save_rebases_history_without_clearing_it(self):
        transformed=self.transform(-0.2,0.2,-0.5,35,1.2)
        self.p.save()
        checkpoint=(self.root/SCENE).read_bytes()
        EditorWindow.undo(self.win)
        self.assertTrue(self.p.dirty)
        self.assertEqual((self.root/SCENE).read_bytes(),checkpoint)
        EditorWindow.redo(self.win)
        self.assertEqual(self.p.find("placard"),transformed)
        self.assertFalse(self.p.dirty)
        self.assertEqual((self.root/SCENE).read_bytes(),checkpoint)

    def test_busy_or_held_lock_rejects_but_noop_empty_does_not_refresh(self):
        self.win.runtime_viewport.busy=True
        self.assertFalse(EditorWindow.step_scene_history(self.win))
        self.assertEqual(self.trace,[])
        self.transform(-0.2,0.2,-0.5,35,1.2)
        before=self.snapshot()
        self.trace.clear()
        with self.assertRaisesRegex(ProjectError,"current capture"):
            EditorWindow.undo(self.win)
        self.assertEqual(before,self.snapshot())
        self.assertEqual(self.trace,[])
        self.win.runtime_viewport.busy=False
        with locked_project(self.root):
            with self.assertRaises(ProjectError):
                EditorWindow.undo(self.win)
        self.assertEqual(before,self.snapshot())
        EditorWindow.undo(self.win)
        self.assertTrue(self.p.can_redo)

    def test_noop_preserves_redo_successful_branch_discards_mixed_future(self):
        self.transform(-0.2,0.2,-0.5,35,1.2)
        self.lighting("dusk")
        EditorWindow.undo(self.win);EditorWindow.undo(self.win)
        old=self.snapshot()
        self.transform(-1,0,0,0,1)
        self.assertEqual(old,self.snapshot())
        self.transform(-1.5,0.12,0,10,1)
        self.assertFalse(self.p.can_redo)
        self.assertEqual(len(self.p.history),1)
        self.assertFalse((self.root/LIGHTING_PATH).exists())

    def test_inactive_view_updates_without_native_request(self):
        self.transform(-0.2,0.2,-0.5,35,1.2)
        self.trace.clear()
        self.win.runtime_viewport.active=False
        EditorWindow.undo(self.win)
        self.assertEqual(self.trace,["invalidate","editor"])

    def test_scene_missing_guard_does_not_consume_history(self):
        self.transform(-0.2,0.2,-0.5,35,1.2)
        before=(tuple(self.p.objects),tuple(self.p.history),tuple(self.p.redo_stack))
        (self.root/SCENE).unlink()
        with self.assertRaisesRegex(ProjectError,"Saved scene changed on disk"):
            EditorWindow.undo(self.win)
        self.assertEqual(before,(tuple(self.p.objects),tuple(self.p.history),tuple(self.p.redo_stack)))
        self.assertFalse((self.root/SCENE).exists())

