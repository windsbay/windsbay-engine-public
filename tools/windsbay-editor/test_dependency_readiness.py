"""First-party fixture coverage for read-only owner-chain diagnostics."""
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from dependency_readiness import check_scene_dependencies
from material_profiles import remap_gm
from project_model import MANIFEST, SCENE, Project, ProjectError, json_bytes, read_json, stage_empty
from scene_audio import AUDIO_PATH

EDITOR = Path(__file__).parent
def recipe(name):
    spec=importlib.util.spec_from_file_location(name,EDITOR/name/"make_reference.py")
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    return mod
_alpha=recipe("reference-alpha-mask")
_clip=recipe("reference-clip-audio")
BASE="resource/models/main.gm"
FRAME="resource/models/idle1.gm"
ALT="resource/models/active1.gm"
FX="resource/techniques/test-reference.fx"
LOW="resource/textures/test-low.dds"
HIGH="resource/textures/test-high.dds"
WAV="resource/sounds/reference.wav"
MAT="resource/materials/test.material.json"
CLIP="resource/animations/idle.clip.json"


def ledger(root):
    return {f.relative_to(root).as_posix():f.read_bytes() for f in root.rglob("*") if f.is_file()}


def build_fixture(root):
    template=EDITOR/"template"
    m=read_json(template/MANIFEST)[0]
    stage_empty(SimpleNamespace(root=template,manifest=m),root,water=False)
    for folder in ("animations","textures","materials","triggers","sounds"):
        (root/"resource"/folder).mkdir()
    for model in ("main","idle0","idle1","active0","active1"):
        _clip.frame(root,model,0xFFC78924,1.5)
    (root/FX).write_bytes(b"technique WindsBayMask50 { pass Demo { ZEnable = true; } }\n")
    (root/LOW).write_bytes(_alpha.cutout_dds(8))
    (root/HIGH).write_bytes(_alpha.cutout_dds(16))
    write=lambda name,body:(root/name).write_bytes(json_bytes(body))
    write(MAT,{"schemaVersion":1,"id":"test","resource":FX,"technique":"WindsBayMask50",
               "diffuse":{"low":LOW,"high":HIGH}})
    for name in ("idle","active"):
        write(f"resource/animations/{name}.clip.json",{"schemaVersion":1,"id":name,"fps":4,
             "frames":[name+"0",name+"1"],"events":[{"frame":1,"id":"clang"}]})
    _clip.tone(root/WAV,330,.18)
    p=Project(root)
    p.add("subject","main")
    p.bind("subject",material="test",clip="idle")
    p.save()
    write(AUDIO_PATH,{"audioSchemaVersion":1,"cues":[{"object":"subject","event":"clang","wav":WAV,"gain":.4}]})
    return root


class DependencyReadinessTest(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=build_fixture(Path(temp.name)/"project")

    def index(self):
        return {(row["resource"],row["code"]):row for row in check_scene_dependencies(self.root)["dependencyIssues"]}

    def test_clean_report_and_scripts_only_contract(self):
        result=check_scene_dependencies(self.root)
        self.assertTrue(result["ok"])
        self.assertEqual(result["dependencyIssues"],[])
        (self.root/SCENE).unlink()
        (self.root/AUDIO_PATH).unlink()
        result=check_scene_dependencies(self.root)
        self.assertFalse(result["editable_scene"])
        self.assertNotIn("dependencyIssues",result)

    def test_missing_base_and_nested_material_clip_wav_do_not_hide_each_other(self):
        for path in (BASE,LOW,FX,FRAME,WAV):
            (self.root/path).unlink()
        before=ledger(self.root)
        results=self.index()
        self.assertTrue({(path,"missing") for path in (BASE,LOW,FX,FRAME,WAV)} <= set(results))
        self.assertEqual([x["kind"] for x in results[(FRAME,"missing")]["chain"]],
                         ["scene-placement","bound-clip","clip-frame"])
        self.assertEqual(results[(FRAME,"missing")]["chain"][-1]["index"],1)
        self.assertEqual(results[(WAV,"missing")]["chain"][1]["event"],"clang")
        self.assertEqual(results[(LOW,"missing")]["chain"][-1]["profile"],"low")
        self.assertEqual(ledger(self.root),before)
        with self.assertRaises(ProjectError):
            Project(self.root)

    def test_bad_unused_quality_is_not_masked_by_selected_profile(self):
        ini=self.root/"engine.ini"
        ini.write_bytes(b"texture_quality = low\n"+ini.read_bytes())
        (self.root/HIGH).write_bytes(b"bad DDS")
        (self.root/FX).write_bytes(b"// technique WindsBayMask50 {}")
        rows=self.index()
        self.assertEqual(rows[(HIGH,"invalid-diffuse")]["chain"][-1]["profile"],"high")
        self.assertIn((FX,"invalid-effect"),rows)
        self.assertEqual(rows[(FX,"invalid-effect")]["chain"][-1]["technique"],"WindsBayMask50")

    def test_wrong_version_does_not_invent_transitive_edges(self):
        doc=read_json(self.root/MAT)[0]
        doc["schemaVersion"]=2
        (self.root/MAT).write_bytes(json_bytes(doc))
        (self.root/LOW).unlink()
        rows=self.index()
        self.assertIn((MAT,"invalid-material"),rows)
        self.assertNotIn((LOW,"missing"),rows)

    def test_embedded_model_texture_reports_exact_owner_chain(self):
        (self.root/BASE).write_bytes(remap_gm((self.root/BASE).read_bytes(),"test-high.dds"))
        (self.root/HIGH).unlink()
        results=check_scene_dependencies(self.root)["dependencyIssues"]
        chains=[tuple(node["kind"] for node in x["chain"]) for x in results if x["resource"]==HIGH]
        self.assertEqual(set(chains),{("scene-placement","bound-material","diffuse-profile"),
                                       ("scene-placement","base-model","model-texture")})

    def test_declared_project_resource_is_separate_from_placements(self):
        name="resource/ini/required-unavailable.ini"
        doc=read_json(self.root/MANIFEST)[0]
        doc["requiredResources"].append(name)
        (self.root/MANIFEST).write_bytes(json_bytes(doc))
        (self.root/BASE).unlink()
        rows=self.index()
        self.assertIsNone(rows[(name,"missing")]["object"])
        self.assertEqual([n["kind"] for n in rows[(name,"missing")]["chain"]],
                         ["project-manifest","declared-resource"])
        self.assertEqual(rows[(BASE,"missing")]["object"],"subject")

    def test_bad_event_does_not_invent_wav_ownership(self):
        doc=read_json(self.root/AUDIO_PATH)[0];doc["cues"][0]["event"]="not-authored"
        (self.root/AUDIO_PATH).write_bytes(json_bytes(doc))
        (self.root/WAV).unlink()
        report=check_scene_dependencies(self.root)
        self.assertFalse(report["ok"])
        self.assertNotIn((WAV,"missing"),self.index())

