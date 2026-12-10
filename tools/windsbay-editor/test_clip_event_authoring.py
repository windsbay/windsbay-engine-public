"""Stock marker authoring regressions using first-party frames and PCM."""
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from clip_event_authoring import configure_clip_event
from project_model import MANIFEST, SCENE, Project, ProjectError, json_bytes, read_json, stage_empty
from scene_audio import AUDIO_PATH, configure_audio
from scene_bindings import binding_path
from scene_clip_transitions import configure_transition
from scene_preflight import scene_preflight

EDITOR=Path(__file__).parent
_spec=importlib.util.spec_from_file_location('marker_labs',EDITOR/'reference-clip-audio/make_reference.py')
_author=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_author)
WAV="resource/sounds/authored.wav"
CLIP=binding_path("clip","startup")


def author(root, *, natural=False):
    template=EDITOR/'template'
    manifest=read_json(template/MANIFEST)[0]
    stage_empty(SimpleNamespace(root=template,manifest={**manifest,"id":"marker-prototype"}),root,water=False)
    (root/'resource/animations').mkdir();(root/'resource/sounds').mkdir()
    for name in ("startup","settled"):
        names=[]
        for i,col in enumerate((0xFFCCFFCC,0xFFDD6622,0xFF4488FF,0xFF993399)):
            model=f"{name}{i}"
            _author.frame(root,model,col,1.0+i*.25)
            names.append(model)
        (root/binding_path("clip",name)).write_bytes(json_bytes({"schemaVersion":1,"id":name,"fps":5,"frames":names}))
    _author.tone(root/WAV,365,.20)
    p=Project(root)
    p.add("control","startup0",0,0,0)
    p.bind("control",clip="startup")
    p.save()
    if natural:
        configure_transition(p,"control",alternate="settled",on_complete=True)
    return p


class ClipMarkerTest(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)/"project"
        self.p=author(self.root)
        self.path=self.root/CLIP

    def change(self,op,frame,after=None,**kw):
        return configure_clip_event(self.p,"startup","pulse",op,frame,after,**kw)

    def test_exact_add_dryrun_move_and_remove(self):
        original=self.path.read_bytes()
        plan=self.change("add",1,dry_run=True)
        self.assertFalse(plan["saved"])
        self.assertEqual(self.path.read_bytes(),original)
        self.assertEqual(plan["usedBy"],[{"id":"control","states":["default"]}])
        self.assertEqual(self.change("add",1)["events"],[{"frame":1,"id":"pulse"}])
        self.assertEqual(self.change("move",1,2)["events"],[{"frame":2,"id":"pulse"}])
        self.assertEqual(self.change("remove",2)["events"],[])
        self.assertTrue(scene_preflight(self.p)["ok"])

    def test_same_id_other_frames_are_left_intact(self):
        self.change("add",1);self.change("add",3)
        before=self.path.read_bytes()
        with self.assertRaisesRegex(ProjectError,"destination frame"):
            self.change("move",1,3)
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(self.change("remove",3)["events"],[{"frame":1,"id":"pulse"}])

    def test_existing_audio_stays_exact_and_last_producer_protected(self):
        self.change("add",1)
        configure_audio(self.p,"control","pulse",wav=WAV,gain=.4,clip=True)
        audio=(self.root/AUDIO_PATH).read_bytes()
        scene=(self.root/SCENE).read_bytes()
        self.change("move",1,2)
        before=self.path.read_bytes()
        with self.assertRaisesRegex(ProjectError,"invalidate saved audio"):
            self.change("remove",2)
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual((self.root/AUDIO_PATH).read_bytes(),audio)
        self.assertEqual((self.root/SCENE).read_bytes(),scene)
        configure_audio(self.p,"control","pulse",remove=True,clip=True)
        self.change("remove",2)

    def test_alternate_keeps_reachable_audio_producer(self):
        configure_transition(self.p,"control",alternate="settled",on_complete=True)
        self.change("add",1)
        using=configure_clip_event(self.p,"settled","pulse","add",2)
        self.assertEqual(using["usedBy"], [{"id":"control","states":["alternate"]}])
        configure_audio(self.p,"control","pulse",wav=WAV,gain=.4,clip=True)
        self.change("remove",1)
        with self.assertRaisesRegex(ProjectError,"invalidate saved audio"):
            configure_clip_event(self.p,"settled","pulse","remove",2)

    def test_bounds_noop_absent_and_invalid_id_rejected_without_writes(self):
        before=self.path.read_bytes()
        for op,frame,other in (("add",True,None),("add",4,None),("add",-1,None),
                               ("move",0,2),("remove",1,None)):
            with self.subTest(op=op,frame=frame),self.assertRaises(ProjectError):
                self.change(op,frame,other)
        with self.assertRaises(ProjectError):
            configure_clip_event(self.p,"startup","Bad ID","add",0)
        self.assertEqual(self.path.read_bytes(),before)

    def test_audio_with_nonstock_extension_does_not_author_assumed_event(self):
        from project_model import EXTENSION
        (self.root/EXTENSION).write_bytes(json_bytes({"extensionApiVersion":1,"id":"fixture",
                                                      "script":"fixture.c"}))
        (self.root/'program/fixture.c').write_bytes(b"void WindsBayExtensionReady() {}")
        before=self.path.read_bytes()
        with self.assertRaisesRegex(ProjectError,"custom extension"):
            self.change("add",1)
        self.assertEqual(self.path.read_bytes(),before)

