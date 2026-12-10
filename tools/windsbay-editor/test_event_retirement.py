"""Retiring an authoring edge cannot write on stale or blocked review."""
from pathlib import Path
from types import SimpleNamespace
import json
import tempfile
import unittest
from unittest.mock import patch

from event_retirement import _blockers, retire_event
from project_model import ProjectError, SCENE
from scene_actions import ACTION_PATH
from scene_triggers import TRIGGER_PATH


class RetirementTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root/"resource/triggers").mkdir(parents=True)
        self.zones = ({"id":"gate-control"}, {"id":"shutter-control"})
        self.actions = (
            {"trigger":"gate-control","phase":"enter","object":"gate"},
            {"trigger":"gate-control","phase":"exit","object":"gate","requiresFlag":"allowed"},
            {"trigger":"shutter-control","phase":"enter","object":"shutter"},
        )
        self.trigger_file = self.root/TRIGGER_PATH
        self.action_file = self.root/ACTION_PATH
        self.trigger_file.write_text(json.dumps({"triggerSchemaVersion":1,"zones":self.zones}))
        self.action_file.write_text(json.dumps({"actionSchemaVersion":1,"actions":self.actions}))
        (self.root/SCENE).write_bytes(b"saved scene")
        self.project = SimpleNamespace(root=self.root,id="test",dirty=False,saved_data=b"saved scene",
                                       objects=(),require_editable=lambda:None)
        for func,value in (("require_stock_trigger_context",None),("read_scene_triggers",self.zones),
                           ("read_scene_actions",self.actions),("read_scene_audio",()),
                           ("read_rows",()),("resolve_transitions",{})):
            p=patch("event_retirement."+func,return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def test_exact_row_and_no_cascade(self):
        before=self.action_file.read_bytes()
        plan=retire_event(self.project,"gate-control",("enter","gate"),dry_run=True)
        self.assertEqual(self.action_file.read_bytes(),before)
        self.assertEqual(plan["remainingCount"],2)
        result=retire_event(self.project,"gate-control",("enter","gate"),dry_run=False,
                            expected_plan=plan["planSHA256"])
        self.assertTrue(result["saved"])
        self.assertEqual(tuple(json.loads(self.action_file.read_bytes())["actions"]),self.actions[1:])
        self.assertEqual(tuple(json.loads(self.trigger_file.read_bytes())["zones"]),self.zones)

    def test_all_direct_dependency_kinds(self):
        clip={"object":"machine","alternate":"work","trigger":"gate-control"}
        cues=({"trigger":"gate-control","phase":"exit","wav":"resource/sounds/beep.wav"},
              {"object":"gate-control","event":"hit","wav":"irrelevant.wav"})
        found=_blockers("gate-control",self.actions,cues,(clip,{"object":"natural","onComplete":True}))
        self.assertEqual([x["kind"] for x in found],["scene-action","scene-action","edge-audio","clip-transition"])
        self.assertEqual(found[-1]["object"],"machine")
        a=retire_event(self.project,"gate-control",dry_run=True)
        self.assertFalse(a["canApply"])
        self.assertEqual(a["exitCode"],1)
        self.assertIsNone(a["afterDescriptorSHA256"])
        with self.assertRaisesRegex(ProjectError,"still has references"):
            retire_event(self.project,"gate-control",dry_run=False,expected_plan=a["planSHA256"])

    def test_stale_lock_and_failed_replace_keep_descriptor(self):
        before=self.action_file.read_bytes()
        a=retire_event(self.project,"gate-control",("exit","gate"),dry_run=True)
        self.trigger_file.write_bytes(self.trigger_file.read_bytes()+b" ")
        with self.assertRaisesRegex(ProjectError,"differs from the reviewed plan"):
            retire_event(self.project,"gate-control",("exit","gate"),dry_run=False,
                         expected_plan=a["planSHA256"])
        b=retire_event(self.project,"gate-control",("exit","gate"),dry_run=True)
        lock=self.root/".windsbay-editor.lock"
        lock.write_bytes(b"busy")
        with self.assertRaises(ProjectError):
            retire_event(self.project,"gate-control",("exit","gate"),dry_run=False,
                         expected_plan=b["planSHA256"])
        self.assertEqual(lock.read_bytes(),b"busy")
        lock.unlink()
        with patch("event_retirement.replace_bytes",side_effect=OSError("test I/O failure")):
            with self.assertRaisesRegex(OSError,"test I/O failure"):
                retire_event(self.project,"gate-control",("exit","gate"),dry_run=False,
                             expected_plan=b["planSHA256"])
        self.assertEqual(self.action_file.read_bytes(),before)
        self.assertFalse(lock.exists())

    def test_last_row_keeps_descriptor(self):
        with patch("event_retirement.read_scene_triggers",return_value=(self.zones[0],)):
            with patch("event_retirement.read_scene_actions",return_value=()):
                a=retire_event(self.project,"gate-control",dry_run=True)
                self.assertTrue(a["canApply"])
                b=retire_event(self.project,"gate-control",dry_run=False,
                               expected_plan=a["planSHA256"])
        self.assertTrue(b["saved"])
        self.assertEqual(json.loads(self.trigger_file.read_bytes()),{"triggerSchemaVersion":1,"zones":[]})
