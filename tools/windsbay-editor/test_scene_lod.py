from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from bake_actor import encode_gm
from project_model import MANIFEST, Project, ProjectError, read_json, stage_empty
from scene_lod import LOD_PATH, configure_lod, read_lod
from scene_preflight import scene_preflight
from scene_pair import _require_static

HERE = Path(__file__).parent


def fixture(p):
    t = HERE/"template"
    m = read_json(t/MANIFEST)[0]
    stage_empty(SimpleNamespace(root=t, manifest={**m,"id":"lod-reference-test"}),p,water=False)
    # First-party two-sided render panels. Near contains two extra accent panels.
    for model, panels in {
        "tower_near": [(0,2,0xffc7a049),(-1.25,1.3,0xff7a5725),(1.25,1.3,0xff7a5725)],
        "tower_far": [(0,2,0xff3d8ac2)],
    }.items():
        vertices=[]
        triangles=[]
        for x,h,color in panels:
            i=len(vertices)
            for s,y,u,v in ((-.48,0,0,1),(.48,0,1,1),(.48,h,1,0),(-.48,h,0,0)):
                vertices.append((x+s,y,0,0,0,1,color,u,v))
            triangles.extend(((i,i+1,i+2),(i,i+2,i+3)))
        (p/"resource/models"/(model+".gm")).write_bytes(encode_gm(model,vertices,triangles))
    project=Project(p)
    project.add("tower","tower_near",0,0,0)
    project.save()
    return project


def row(**overrides):
    return {"lodSchemaVersion":1,"object":"tower","farModel":"tower_far",
            "distance":9,"hysteresis":1,**overrides}


class NativeLod(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/"project"
        self.project=fixture(self.root)

    def test_exact_legacy_and_compiled(self):
        legacy=self.project.object_script()
        self.assertNotIn("WBEditorBindLod",legacy)
        scene=(self.root/"windsbay.scene.json").read_bytes()
        first=configure_lod(self.project,row())
        self.assertEqual(first["triangles"],{"near":6,"far":2})
        stable=(self.root/LOD_PATH).read_bytes()
        self.assertEqual(first,configure_lod(self.project,row()))
        self.assertEqual(stable,(self.root/LOD_PATH).read_bytes())
        self.assertEqual(scene,(self.root/"windsbay.scene.json").read_bytes())
        self.assertTrue(scene_preflight(Project(self.root))["ok"])
        self.assertIn("WBEditorUnloadLod",self.project.object_script())
        self.assertIn("100.00000000, 64.00000000, 6, 2", self.project.object_script())
        with self.assertRaisesRegex(ProjectError,"static scene-pair|Static scene-pair"):
            _require_static(Project(self.root))
        configure_lod(self.project,None)
        self.assertEqual(self.project.object_script(),legacy)

    def test_invalid_is_non_destructive(self):
        configure_lod(self.project,row())
        path=self.root/LOD_PATH
        raw=path.read_bytes()
        for bad in (row(object="typo"),row(farModel="tower_near"),row(farModel="../tower_far"),
                    row(distance=float("nan")),row(distance=True),row(distance=0),row(distance=400),
                    row(hysteresis=0),row(hysteresis=5),row(extra="unknown"),row(lodSchemaVersion=2)):
            with self.subTest(bad=bad), self.assertRaises(ProjectError):
                configure_lod(self.project,bad)
            self.assertEqual(raw,path.read_bytes())

    def test_missing_and_invalid_far_asset(self):
        configure_lod(self.project,row())
        model=self.root/"resource/models/tower_far.gm"
        asset=model.read_bytes()
        model.unlink()
        self.assertFalse(scene_preflight(Project(self.root))["ok"])
        model.write_bytes(b"partial original author model")
        self.assertFalse(scene_preflight(Project(self.root))["ok"])
        model.write_bytes(asset)
        self.assertTrue(scene_preflight(Project(self.root))["ok"])

    def test_stock_scope(self):
        controller=self.root/"program/editor_scene.c"
        raw=controller.read_bytes()
        controller.write_bytes(raw+b"\n// custom instrumented controller\n")
        with self.assertRaisesRegex(ProjectError,"stock"):
            configure_lod(self.project,row())
        controller.write_bytes(raw)
        configure_lod(self.project,row())
        self.assertIsNotNone(read_lod(self.root,self.project.objects))


if __name__=="__main__":
    unittest.main()

