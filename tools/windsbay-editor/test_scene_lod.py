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


def bind_lod_material(project):
    from material_profiles import create_material
    import struct

    root = project.root
    (root/"resource/textures").mkdir()
    fx = "resource/techniques/tower.fx"
    (root/fx).write_bytes(b"technique WindsBayMask50 { pass Surface { ZEnable = true; ZWriteEnable = true; } }")
    for quality, size, rgb565 in (("low", 8, 0x07e0), ("high", 16, 0xf800)):
        header = [0] * 32
        header[0:6] = [0x20534444, 124, 0x81007, size, size, (size//4)**2*16]
        header[19], header[20], header[21], header[27] = 32, 4, 0x35545844, 0x1000
        block = bytes((255, 0)) + bytes(6) + struct.pack("<HHI", rgb565, 0, 0)
        (root/f"resource/textures/tower-{quality}.dds").write_bytes(
            struct.pack("<32I", *header) + block * (size//4)**2)
    create_material(project, "tower", fx, "WindsBayMask50",
                    "resource/textures/tower-low.dds", "resource/textures/tower-high.dds")
    project.bind("tower", material="tower")
    project.save()


class MaterialLod(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = fixture(self.root/"source")
        bind_lod_material(self.project)

    def test_existing_lod_and_material_create_two_staged_aliases(self):
        from material_profiles import set_texture_quality
        from resource_index import gm_info
        import re

        source = self.project.root
        before = {p: p.read_bytes() for p in source.rglob("*") if p.is_file()}
        configure_lod(self.project, row())
        self.assertTrue(scene_preflight(Project(source))["ok"])
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        qualities = []
        for quality in ("low", "high"):
            set_texture_quality(self.project, quality)
            stage = self.root/quality
            Project(source).materialize(stage)
            manifests = set(read_json(stage/MANIFEST)[0]["requiredResources"])
            aliases = sorted((stage/"resource/models").glob("wb_mtl_*.gm"))
            self.assertEqual(len(aliases), 2)
            models = {gm_info(p)[1]["triangles"]: p for p in aliases}
            self.assertEqual(set(models), {2, 6})
            for p in aliases:
                self.assertIn(f"resource/models/{p.name}", manifests)
                self.assertIn(f"resource/textures/tower-{quality}.dds", gm_info(p)[0])
            self.assertTrue({"resource/textures/tower-low.dds", "resource/textures/tower-high.dds",
                             "resource/techniques/tower.fx", "resource/models/tower_far.gm"} <= manifests)
            script = (stage/"program/editor_objects.c").read_text(encoding="ascii")
            self.assertRegex(script, rf'EditorSpawn\("tower", "{models[6].stem}"')
            self.assertRegex(script, rf'WBEditorBindLod\(0, "tower", "{models[2].stem}".*"WindsBayMask50"\);')
            qualities.append({p.stem for p in aliases})
        self.assertFalse(qualities[0] & qualities[1])

    def test_invalid_fallback_texture_and_non_diffuse_preserve_lod(self):
        source = self.project.root
        configure_lod(self.project, row())
        lod = source/LOD_PATH
        old = lod.read_bytes()
        from material_profiles import set_texture_quality
        set_texture_quality(self.project, "low")
        dds = source/"resource/textures/tower-high.dds"
        raw = dds.read_bytes()
        dds.write_bytes(raw[:-1])
        with self.assertRaises(ProjectError):
            configure_lod(self.project, row(distance=12))
        self.assertEqual(lod.read_bytes(), old)
        dds.write_bytes(raw)
        from project_model import json_bytes
        target = source/"resource/materials/tower.material.json"
        doc = read_json(target)[0]
        del doc["diffuse"]
        doc["technique"] = "Basic"
        fx = source/doc["resource"]
        fx.write_bytes(b"technique Basic { pass Surface { ZEnable = true; } }")
        target.write_bytes(json_bytes(doc))
        with self.assertRaisesRegex(ProjectError, "requires a native v1 Low/High"):
            configure_lod(self.project, row(distance=12))
        self.assertEqual(lod.read_bytes(), old)

    def test_scaled_material_placement_still_rejected(self):
        from dataclasses import replace
        from scene_lod import _validate
        item = self.project.find("tower")
        with self.assertRaisesRegex(ProjectError, "unit-scale"):
            _validate(self.project.root, row(), [replace(item, scale=2)])


if __name__=="__main__":
    unittest.main()

