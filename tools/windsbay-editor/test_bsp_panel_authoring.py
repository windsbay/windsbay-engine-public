from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from bsp_panel_authoring import create_bsp_panel, panel_bytes
from project_model import MANIFEST, Project, ProjectError, read_json, stage_empty
from scene_bsp import inspect_scene_bsp
from resource_index import gm_info


def empty(root):
    template=Path(__file__).parent/"template"
    manifest=read_json(template/MANIFEST)[0]
    stage_empty(SimpleNamespace(root=template,manifest={**manifest,"id":"bsp-panel-test"}),root,water=False)
    return Project(root)


class AuthorBspPanel(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/"project"
        self.project=empty(self.root)

    def test_exact_native_profiles_without_scene_or_resource_replacement(self):
        originals={p:p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        for name,plane,dim in (("wide-wall","wall",(1.6,1.3)),("low-floor","floor",(5.0,2.4))):
            report=create_bsp_panel(self.project,name,plane,*dim)
            file=self.root/report["resource"]
            self.assertEqual(file.read_bytes(),panel_bytes(name,plane,*dim))
            self.assertEqual(gm_info(file)[1]["triangles"],2)
        self.project=Project(self.root)
        for name in ('wide-wall','low-floor'):
            self.project.add(name,name,0,0,0)
        self.assertEqual({p:p.read_bytes() for p in originals},originals)
        self.project.save()
        self.assertTrue(inspect_scene_bsp(Project(self.root),["low-floor","wide-wall"])["ok"])

    def test_invalid_args_and_collision_leave_exact_bytes(self):
        models=self.root/"resource/models"
        for args in (("normal","slope",4,4),("normal","wall",0.0,4),
                     ("normal","wall",4,50.01),("normal","floor",float("nan"),4),
                     ("normal","floor",True,4),("normal","floor",float("inf"),4),
                     ("normal","wall",4,-1),("con","wall",2,3),("../escape","wall",2,3)):
            with self.subTest(args=args), self.assertRaises(ProjectError):
                create_bsp_panel(self.project,*args)
            self.assertEqual(list(models.iterdir()),[])
        prior=models/"Occupied.GM"
        prior.write_bytes(b"untouched")
        with self.assertRaisesRegex(ProjectError,"already exists"):
            create_bsp_panel(self.project,"occupied","wall",2,3)
        self.assertEqual(list(models.iterdir()),[prior])
        self.assertEqual(prior.read_bytes(),b"untouched")

    def test_existing_stock_lock_prevents_any_asset_write(self):
        lock=self.root/".windsbay-editor.lock"
        lock.write_bytes(b"other editor")
        with self.assertRaises(ProjectError):
            create_bsp_panel(self.project,"after-lock","wall",1,1)
        self.assertEqual(lock.read_bytes(),b"other editor")
        self.assertFalse((self.root/"resource/models/after-lock.gm").exists())


if __name__=="__main__":
    unittest.main()

