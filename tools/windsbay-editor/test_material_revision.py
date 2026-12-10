"""Review and commit only one previously validated native material."""
from pathlib import Path
from types import SimpleNamespace
import json
import tempfile
import unittest
from unittest.mock import patch

from material_revision import update_material
from project_model import ProjectError, SCENE


class MaterialRevisionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for folder in ("materials","textures","techniques"):
            (self.root/"resource"/folder).mkdir(parents=True)
        self.scene = self.root/SCENE
        self.scene.write_bytes(b"saved scene")
        self.target = self.root/"resource/materials/screen-film.material.json"
        self.fx = "resource/techniques/test.fx"
        self.low = "resource/textures/low.dds"
        self.high = "resource/textures/high.dds"
        self.current = {"schemaVersion":1,"id":"screen-film","technique":"Opaque",
                        "resource":self.fx,"diffuse":{"low":self.low,"high":self.high}}
        self.target.write_text(json.dumps(self.current,indent=2),encoding="utf-8")
        for p in (self.fx,self.low,self.high):
            (self.root/p).write_bytes(b"fixture")
        (self.root/"engine.ini").write_bytes(b"texture_quality = low\n")
        item = SimpleNamespace(id="screen",material="screen-film",
                               as_data=lambda:{"id":"screen","material":"screen-film"})
        self.project = SimpleNamespace(root=self.root,id="test",dirty=False,saved_data=b"saved scene",
                                       objects=(item,),require_editable=lambda:None)
        mock = patch("material_revision.validate_material_definition",
                     return_value=(None,None,None,{"low":(4,4),"high":(8,8)}))
        self.addCleanup(mock.stop)
        self.validator = mock.start()

    def update(self, plan=None, technique="Masked"):
        return update_material(self.project,"screen-film",self.fx,technique,self.low,self.high,
                               dry_run=plan is None,expected_plan=plan)

    def test_exact_input_binding_and_preserve_object_hash(self):
        original = self.target.read_bytes()
        a=self.update()
        self.assertEqual(self.target.read_bytes(),original)
        (self.root/self.high).write_bytes(b"changed")
        with self.assertRaisesRegex(ProjectError,"differs from the reviewed plan"):
            self.update(a["planSHA256"])
        self.assertEqual(self.target.read_bytes(),original)
        (self.root/self.high).write_bytes(b"fixture")
        b=self.update(a["planSHA256"])
        self.assertEqual(a["affectedSavedObjects"],b["affectedSavedObjects"])
        self.assertEqual(a["savedSceneSHA256"],b["savedSceneSHA256"])
        self.assertEqual(self.scene.read_bytes(),b"saved scene")
        self.assertEqual(json.loads(self.target.read_text())["technique"],"Masked")
        self.assertTrue(b["saved"])

    def test_diffuse_only_and_noop_keeps_whitespace(self):
        original=self.target.read_bytes()
        a=self.update(technique="Opaque")
        self.assertFalse(a["changed"])
        self.assertFalse(self.update(a["planSHA256"],technique="Opaque")["saved"])
        self.assertEqual(self.target.read_bytes(),original)
        self.current.pop("diffuse")
        self.target.write_text(json.dumps(self.current),encoding="utf-8")
        with self.assertRaisesRegex(ProjectError,"Low/High diffuse"):
            self.update()

    def test_dirty_and_lock_do_not_write(self):
        a=self.update()
        self.scene.write_bytes(b"external editor saved")
        with self.assertRaisesRegex(ProjectError,"changed or is unsaved"):
            self.update(a["planSHA256"])
        self.assertEqual(json.loads(self.target.read_text())["technique"],"Opaque")
        self.scene.write_bytes(b"saved scene")
        lock=self.root/".windsbay-editor.lock"
        lock.write_bytes(b"busy")
        self.assertEqual(self.update()["planSHA256"],a["planSHA256"])
        with self.assertRaises(ProjectError):
            self.update(a["planSHA256"])
        self.assertEqual(lock.read_bytes(),b"busy")
        self.assertEqual(json.loads(self.target.read_text())["technique"],"Opaque")

    def test_failed_publication_keeps_original(self):
        a=self.update()
        original=self.target.read_bytes()
        with patch("material_revision.replace_bytes",side_effect=OSError("test I/O failure")):
            with self.assertRaisesRegex(OSError,"test I/O failure"):
                self.update(a["planSHA256"])
        self.assertEqual(self.target.read_bytes(),original)
        self.assertFalse((self.root/".windsbay-editor.lock").exists())
