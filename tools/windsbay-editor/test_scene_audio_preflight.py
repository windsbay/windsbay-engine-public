from pathlib import Path
import tempfile,unittest,wave
from project_model import ProjectError,json_bytes
from scene_audio import AUDIO_PATH,read_scene_audio,scene_audio_issues
from scene_preflight import scene_issue_owner

class SceneAudioPreflightTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        (self.root/'resource/sounds').mkdir(parents=True)
        (self.root/'resource/triggers').mkdir()
        self.zones=[{'id':'door','mode':'edge'},{'id':'dock','mode':'edge'}]
        self.a={'trigger':'door','phase':'enter','wav':'resource/sounds/door.wav','gain':0.5}
        self.b={'trigger':'dock','phase':'exit','wav':'resource/sounds/dock.wav','gain':0.2}

    def write(self,*rows):
        p=self.root/AUDIO_PATH
        p.write_bytes(json_bytes({'audioSchemaVersion':1,'cues':list(rows)}))
        return p

    def valid(self,row):
        with wave.open(str(self.root/row['wav']),'wb') as f:
            f.setparams((1,2,16000,0,'NONE','not compressed'))
            f.writeframes(bytes(320))

    def test_two_missing_wavs_remain_distinct_and_report_is_read_only(self):
        desc=self.write(self.a,self.b)
        before=desc.read_bytes()
        issues=scene_audio_issues(self.root,self.zones)
        self.assertEqual([(i['resource'],i['kind'],i['trigger'],i['phase']) for i in issues],[
            (self.a['wav'],'audio-wav','door','enter'),(self.b['wav'],'audio-wav','dock','exit')])
        self.assertTrue(all(i['object'] is None for i in issues))
        self.assertTrue(all(str(self.root) not in i['detail'] for i in issues))
        self.assertEqual(desc.read_bytes(),before)
        with self.assertRaises(ProjectError):
            read_scene_audio(self.root,self.zones)

    def test_invalid_wav_and_invalid_row_do_not_suppress_one_another(self):
        (self.root/self.a['wav']).write_bytes(b'Not RIFF')
        self.write(self.a,{**self.b,'wav':'resource/sounds/../outside.wav'})
        x,y=scene_audio_issues(self.root,self.zones)
        self.assertEqual((x['kind'],x['resource']),('audio-wav',self.a['wav']))
        self.assertEqual((y['kind'],y['resource']),('audio-cue',AUDIO_PATH))
        self.assertIn('Invalid scene WAV',x['detail'])

    def test_rendered_owners_keep_navigation_id_and_preserve_display_alias(self):
        issue={"object":"box","event":"lock","displayObject":"Scene B / box"}
        self.assertEqual(scene_issue_owner(issue),"Scene B / box / lock")
        self.assertEqual(issue["object"],"box")
        self.assertTrue(scene_issue_owner({"object":None,"trigger":"door","phase":"enter"}).endswith("door / enter"))

    def test_strict_validation_and_readback_respect_duplicate_cue_key(self):
        self.valid(self.a)
        self.write(self.a,self.a)
        self.assertEqual(len(scene_audio_issues(self.root,self.zones)),1)
        with self.assertRaisesRegex(ProjectError,'only one matching'):
            read_scene_audio(self.root,self.zones)

    def test_clean_and_empty_keep_the_existing_result_shape(self):
        self.assertEqual(scene_audio_issues(self.root,self.zones),[])
        self.valid(self.a)
        self.valid(self.b)
        self.write(self.b,self.a)
        self.assertEqual(scene_audio_issues(self.root,self.zones),[])
        self.assertEqual(read_scene_audio(self.root,self.zones),(self.b,self.a))

if __name__=='__main__':
    unittest.main()

