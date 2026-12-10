from pathlib import Path
import os
import tempfile
import unittest

from project_model import Project, ProjectError, SCENE, read_json
from scene_actions import ACTION_PATH, configure_scene_action
from scene_audio import AUDIO_PATH, configure_audio
from scene_clip_transitions import TRANSITION_PATH, configure_transition
from scene_triggers import TRIGGER_PATH, configure_trigger
from test_clip_event_authoring import WAV, author
from trigger_rename import fork_renamed_trigger


def fixture(root):
    p=author(root)
    p.add("lever","startup0",-1.7,0,0)
    p.save()
    cue="preserved-cue"
    for zone in ("alpha","zulu"):
        configure_trigger(p,dict(id=zone,cue=cue if zone=="alpha" else "other-cue",
            mode="edges",minimum=[.5,0,-.8],maximum=[1.5,2,.8]))
    for phase,x in (("enter",-2.2),("exit",-1.7)):
        configure_scene_action(p,dict(trigger="alpha",phase=phase,object="lever",position=[x,0,0],
                           yawDegrees=0,scale=1,seconds=.1))
    configure_scene_action(p,dict(trigger="zulu",phase="enter",object="lever",position=[-1.25,0,0],
                           yawDegrees=0,scale=1,seconds=.1))
    configure_audio(p,"alpha","enter",wav=WAV,gain=.4)
    configure_transition(p,"control",trigger="alpha",alternate="settled")
    return Project(root)


def content(root):
    return {p.relative_to(root).as_posix():p.read_bytes() for p in root.rglob("*") if p.is_file()}


class RenameTrigger(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.source=self.root/"source"
        self.dest=self.root/"destination"
        self.p=fixture(self.source)

    def test_exact_clone_and_typed_reference_remap(self):
        if os.name!="nt":
            self.skipTest("Stock directory publication requires Windows.")
        frozen=content(self.source)
        a=fork_renamed_trigger(self.p,"alpha","beacon",self.dest,dry_run=True)
        self.assertFalse(a["saved"])
        self.assertEqual({name:d["references"] for name,d in a["edits"].items()},
                         {TRIGGER_PATH:1,ACTION_PATH:2,AUDIO_PATH:1,TRANSITION_PATH:1})
        self.assertFalse(self.dest.exists())
        b=fork_renamed_trigger(self.p,"alpha","beacon",self.dest,dry_run=False,
                               expected_plan=a["planSHA256"])
        self.assertTrue(b["saved"])
        self.assertEqual(content(self.source),frozen)
        after=content(self.dest)
        self.assertEqual(after.keys(),frozen.keys())
        self.assertEqual({k for k in after if after[k]!=frozen[k]},set(a["edits"]))
        self.assertEqual(after[SCENE],frozen[SCENE])
        self.assertEqual(read_json(self.dest/TRIGGER_PATH)[0]["zones"][0]["cue"],"preserved-cue")
        self.assertEqual(read_json(self.dest/ACTION_PATH)[0]["actions"][-1]["trigger"],"zulu")

    def test_wrong_order_unknown_inputs_and_existing_destination(self):
        frozen=content(self.source)
        for new,detail in (("zz-top","ordering"),("zulu","distinct"),("Bad name","distinct")):
            with self.subTest(new=new),self.assertRaisesRegex(ProjectError,detail):
                fork_renamed_trigger(self.p,"alpha",new,self.dest,dry_run=True)
        unknown=self.source/"resource/triggers/unknown.json"
        unknown.write_bytes(b'{"subscriber":"alpha"}')
        with self.assertRaisesRegex(ProjectError,"Unknown JSON sidecar"):
            fork_renamed_trigger(self.p,"alpha","beacon",self.dest,dry_run=True)
        unknown.unlink()
        script=self.source/"program/editor_scene.c"
        script.write_bytes(script.read_bytes()+b"\n// unsupported external event subscriber\n")
        with self.assertRaisesRegex(ProjectError,"stock"):
            fork_renamed_trigger(self.p,"alpha","beacon",self.dest,dry_run=True)
        script.write_bytes(frozen["program/editor_scene.c"])
        self.dest.mkdir()
        (self.dest/"keep.txt").write_bytes(b"already present")
        with self.assertRaisesRegex(ProjectError,"new output directory"):
            fork_renamed_trigger(self.p,"alpha","beacon",self.dest,dry_run=True)
        self.assertEqual(content(self.dest),{"keep.txt":b"already present"})
        self.assertEqual(content(self.source),frozen)

    def test_stale_review_and_failed_copy_never_publish(self):
        a=fork_renamed_trigger(self.p,"alpha","beacon",self.dest,dry_run=True)
        action=self.source/ACTION_PATH
        raw=action.read_bytes()
        action.write_bytes(raw+b" ")
        with self.assertRaisesRegex(ProjectError,"plan SHA-256 differs"):
            fork_renamed_trigger(self.p,"alpha","beacon",self.dest,dry_run=False,
                                 expected_plan=a["planSHA256"])
        self.assertFalse(self.dest.exists())
        self.assertEqual(action.read_bytes(),raw+b" ")
        if os.name=="nt":
            from unittest.mock import patch
            b=fork_renamed_trigger(self.p,"alpha","beacon",self.dest,dry_run=True)
            after=content(self.source)
            with patch("trigger_rename.copyfile",side_effect=OSError("test I/O error")), \
                    self.assertRaisesRegex(OSError,"test I/O error"):
                fork_renamed_trigger(self.p,"alpha","beacon",self.dest,dry_run=False,
                                     expected_plan=b["planSHA256"])
            self.assertFalse(self.dest.exists())
            self.assertEqual(list(self.root.iterdir()),[self.source])
            self.assertEqual(content(self.source),after)


if __name__=="__main__":
    unittest.main()

