from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from material_profiles import set_texture_quality
from project_model import Project, ProjectError
from resource_index import gm_info
from scene_lod import configure_lod
from test_scene_lod import bind_lod_material, fixture, row
from test_trigger_rename import content


class TextureQualityPreflight(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source"
        self.p = fixture(self.source)

    def test_legacy_ini_only(self):
        before = content(self.source)
        plan = set_texture_quality(self.p, "low", dry_run=True)
        self.assertEqual(plan, dict(textureQuality="low", currentQuality="high", saved=False, affected=[]))
        self.assertEqual(content(self.source), before)
        set_texture_quality(self.p, "low")
        after = content(self.source)
        self.assertEqual(set(after), set(before))
        self.assertEqual({name for name in after if after[name]!=before[name]}, {"engine.ini"})

    def test_review_uses_exact_stock_near_and_far_alias(self):
        bind_lod_material(self.p)
        configure_lod(self.p, row())
        before = content(self.source)
        for level in ("low", "high"):
            plan = set_texture_quality(self.p, level, dry_run=True)
            self.assertEqual(content(self.source), before)
            for binding in plan["affected"]:
                self.assertEqual(binding["object"], "tower")
                self.assertIn(binding["state"], ("default", "far"))
                self.assertTrue(binding["requested"]["texture"].endswith(f"-{level}.dds"))
            self.assertEqual(len(plan["affected"]), 2)
            result = set_texture_quality(self.p, level)
            self.assertEqual(result["affected"], plan["affected"])
            stage = self.root / level
            Project(self.source).materialize(stage)
            for info in plan["affected"]:
                requested = info["requested"]
                generated = stage / "resource/models" / (requested["stagedModel"]+".gm")
                self.assertIn(requested["texture"], gm_info(generated)[0])
            self.assertEqual(set(content(self.source)), set(before))
            self.assertTrue(all(v == content(self.source)[k] for k,v in before.items() if k != "engine.ini"))
            before = content(self.source)

    def test_inactive_corrupted_dds_and_occupied_alias_are_nondestructive(self):
        bind_lod_material(self.p)
        high = self.source/"resource/textures/tower-high.dds"
        valid = high.read_bytes()
        high.write_bytes(valid[:-1])
        corrupted = content(self.source)
        for dry_run in (True, False):
            with self.assertRaisesRegex(ProjectError, "high DDS"):
                set_texture_quality(self.p, "low", dry_run=dry_run)
            self.assertEqual(content(self.source), corrupted)
        high.write_bytes(valid)
        plan = set_texture_quality(self.p, "low", dry_run=True)
        name = plan["affected"][0]["requested"]["stagedModel"]
        (self.source/"resource/models"/(name+".gm")).write_bytes(b"not the staged stock alias")
        occupied = content(self.source)
        with self.assertRaisesRegex(ProjectError, "Existing generated material alias"):
            set_texture_quality(self.p, "low")
        self.assertEqual(content(self.source), occupied)

