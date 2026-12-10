from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from project_model import MANIFEST, Project, ProjectError, json_bytes, read_json, stage_empty
from scene_catalog import materialize_catalog, read_catalog, require_catalog_revision
from scene_pair import materialize_pair
from services import _export_publication
from test_scene_pair_project import _author


def fixture(root):
    template=Path(__file__).parent/"template"
    manifest=read_json(template/MANIFEST)[0]
    stage_empty(SimpleNamespace(root=template,manifest={**manifest,"id":"static-catalog-reference"}),
                root,water=False)
    for model,w,h,color in (("primary",1.3,1.7,0xffddb255),("middle",1.1,1.5,0xff4488ff),
                             ("final",.9,1.4,0xff77dd44),("accent",.62,1.08,0xffee6666),
                             ("late",.74,1.0,0xffeeeeee)):
        _author.panel(root,model,w,h,color)
    p=Project(root)
    p.add("primary-a","primary",0,0,0)
    p.save()
    folder=root/"snapshots";folder.mkdir()
    def snapshot(file,items):
        (folder/file).write_bytes(json_bytes(dict(sceneSchemaVersion=1,objects=[
            dict(id=name,model=model,position=[x,0,0],yawDegrees=0.0) for name,model,x in items])))
    snapshot("middle.scene.json",[("b1","middle",-0.6),("b2","accent",.6)])
    snapshot("final.scene.json",[("c1","final",-1.0),("c2","accent",0),("c3","late",1.0)])
    return p,(("middle",folder/"middle.scene.json"),("final",folder/"final.scene.json"))


class StaticCatalogTest(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.p,self.scenes=fixture(self.root/"source")

    def test_existing_scene_v1_files_and_old_pair_stay_distinct(self):
        catalog=read_catalog(self.p,self.scenes)
        stage=self.root/"stage"
        self.p.materialize(stage)
        result=materialize_catalog(stage,catalog)
        self.assertEqual(list(result),["middle","final"])
        m=read_json(stage/MANIFEST)[0]
        self.assertIn("resource/windsbay-scene-catalog/final.scene.json",m["requiredResources"])
        self.assertIn("resource/models/late.gm",m["requiredResources"])
        self.assertEqual(read_json(stage/"resource/windsbay-scene-catalog/final.scene.json")[0]["sceneSchemaVersion"],1)
        script=(stage/"program/editor_objects.c").read_text()
        self.assertIn("64 - wbCatalogBase",script)
        self.assertNotIn("WBEditorScenePairLayout",script)
        old=self.root/"old"
        self.p.materialize(old)
        materialize_pair(old,catalog.snapshots[0].items)
        legacy=(old/"program/editor_objects.c").read_text()
        self.assertIn("WBEditorScenePairLayout",legacy)
        self.assertNotIn("WBCatalog",legacy)
        self.assertFalse((self.p.root/"resource/windsbay-scene-catalog").exists())

    def test_duplicates_names_reserved_paths_and_missing_resource(self):
        (n,a),(m,b)=self.scenes
        for rows,reason in (
            (((n,a),),"2-7"),
            ((("primary",a),(m,b)),"distinct lowercase"),
            (((n,a),(n,b)),"distinct lowercase"),
            (((n,a),(m,a)),"distinct saved"),
        ):
            with self.subTest(rows=rows),self.assertRaisesRegex(ProjectError,reason):
                read_catalog(self.p,rows)
        a.write_bytes(b.read_bytes())
        with self.assertRaisesRegex(ProjectError,"distinct saved placements"):
            read_catalog(self.p,self.scenes)
        (self.p.root/"resource/models/late.gm").unlink()
        with self.assertRaisesRegex(ProjectError,"preflight"):
            read_catalog(Project(self.p.root),self.scenes)

    def test_late_snapshot_or_resource_change_denies_publication(self):
        plan=read_catalog(self.p,self.scenes)
        with _export_publication(self.p,catalog=plan):
            self.assertTrue((self.p.root/".windsbay-editor.lock").is_file())
        self.assertFalse((self.p.root/".windsbay-editor.lock").exists())
        snap=self.scenes[1][1]
        data=snap.read_bytes()
        snap.write_bytes(data+b" ")
        with self.assertRaisesRegex(ProjectError,"snapshot changed"):
            with _export_publication(self.p,catalog=plan):
                self.fail("stale C must not publish")
        snap.write_bytes(data)
        _author.panel(self.p.root,"late",1.0,.4,0xffeeeeee)
        with self.assertRaisesRegex(ProjectError,"resource changed"):
            require_catalog_revision(self.p,plan)
        stage=self.root/"stage"
        self.p.materialize(stage)
        with self.assertRaisesRegex(ProjectError,"Staged catalog assets differ"):
            materialize_catalog(stage,plan)
        self.assertFalse((stage/"resource/windsbay-scene-catalog").exists())


if __name__=="__main__":
    unittest.main()

