from pathlib import Path
import tempfile
import unittest
import wave

from clip_event_authoring import configure_clip_event
from project_model import Project, ProjectError, read_json
from scene_audio import AUDIO_PATH, configure_audio, cue_key
from scene_audio_mix import mix_scene_audio
from scene_triggers import configure_trigger
from test_clip_event_authoring import WAV, author


def constant_wav(path, value=4000):
    with wave.open(str(path),"wb") as stream:
        stream.setparams((1,2,48000,0,"NONE","not compressed"))
        stream.writeframes(value.to_bytes(2,"little",signed=True)*36000)


def fixture(root):
    p=author(root,natural=True)
    constant_wav(root/WAV)
    configure_clip_event(p,"startup","pulse","add",1)
    configure_audio(p,"control","pulse",wav=WAV,gain=.4,clip=True)
    for name,x,gain in (("chosen",1,.2),("unselected",3,.075)):
        configure_trigger(p,dict(id=name,cue=name,mode="once",minimum=[x-.25,0,-.8],
                                maximum=[x+.25,2,.8]))
        configure_audio(p,name,"enter",wav=WAV,gain=gain)
    return Project(root)


def files(root):
    return {p.relative_to(root).as_posix():p.read_bytes() for p in root.rglob("*") if p.is_file()}


class MixSceneAudio(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/"project"
        self.p=fixture(self.root)

    def mix(self,edges=(("chosen","enter",.1),),clips=(("control","pulse",.2),),plan=None):
        return mix_scene_audio(Project(self.root),edges,clips,dry_run=plan is None,expected_plan=plan)

    def test_exact_selected_gains_then_restore(self):
        frozen=files(self.root)
        plan=self.mix()
        self.assertEqual(files(self.root),frozen)
        self.assertEqual([(r["owner"],r["before"],r["after"]) for r in plan["gains"]],
                         [("control",.4,.2),("chosen",.2,.1)])
        self.assertTrue(self.mix(plan=plan["planSHA256"])["saved"])
        updated=files(self.root)
        self.assertEqual({k for k in frozen if frozen[k]!=updated[k]},{AUDIO_PATH})
        cues={cue_key(row):row for row in read_json(self.root/AUDIO_PATH)[0]["cues"]}
        self.assertEqual([row["wav"] for row in cues.values()],[WAV]*3)
        self.assertEqual(cues[("edge","unselected","enter")]["gain"],.075)
        reverse=((("chosen","enter",.2),),(("control","pulse",.4),))
        r=self.mix(*reverse)
        self.mix(*reverse,plan=r["planSHA256"])
        self.assertEqual(files(self.root),frozen)
        # Equivalent gains do not canonicalize a hand-formatted descriptor.
        path=self.root/AUDIO_PATH
        raw=path.read_bytes()+b" "
        path.write_bytes(raw)
        n=self.mix(*reverse)
        self.assertFalse(n["changed"])
        self.assertFalse(self.mix(*reverse,plan=n["planSHA256"])["saved"])
        self.assertEqual(path.read_bytes(),raw)

    def test_invalid_second_change_is_atomic_and_ambiguous_request_refused(self):
        frozen=files(self.root)
        for clips,detail in (((("control","typo",.2),),"No existing PCM cue"),
                             ((("control","pulse",float("nan")),),"nonzero"),
                             ((("control","pulse",.00000000001),),"precision"),
                             ((("control","pulse",.2),("control","pulse",.3)),"Duplicate")):
            with self.subTest(clips=clips),self.assertRaisesRegex(ProjectError,detail):
                self.mix(clips=clips)
            self.assertEqual(files(self.root),frozen)

    def test_stale_wav_or_descriptor_cannot_overwrite_and_failed_write_keeps_all_bytes(self):
        from unittest.mock import patch
        a=self.mix()
        path=self.root/WAV
        data=path.read_bytes()
        constant_wav(path,3500)
        modified=files(self.root)
        with self.assertRaisesRegex(ProjectError,"plan SHA-256 differs"):
            self.mix(plan=a["planSHA256"])
        self.assertEqual(files(self.root),modified)
        path.write_bytes(data)
        target=self.root/AUDIO_PATH
        target.write_bytes(target.read_bytes()+b" ")
        with self.assertRaisesRegex(ProjectError,"plan SHA-256 differs"):
            self.mix(plan=a["planSHA256"])
        b=self.mix()
        before=files(self.root)
        with patch("scene_audio_mix.replace_bytes",side_effect=OSError("test I/O failure")), \
                self.assertRaisesRegex(OSError,"test I/O failure"):
            self.mix(plan=b["planSHA256"])
        self.assertEqual(files(self.root),before)


if __name__=="__main__":
    unittest.main()

