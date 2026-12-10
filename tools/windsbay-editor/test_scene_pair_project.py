"""Detached alternate-project closure tests; no GUI or binary execution."""
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from project_model import MANIFEST, SCENE, Project, ProjectError, read_json, stage_empty
from scene_pair_project import materialize_alternate_project, read_alternate_project

EDITOR=Path(__file__).parent
_spec=importlib.util.spec_from_file_location('pair_author_panel',EDITOR/'reference-use-zone/make_reference.py')
_author=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_author)


class AlternateProjectTest(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.a=self.create("primary","main",0)
        self.b=self.create("alternate","secondary",1)
        self.stage=self.root/"stage"

    def create(self,name,model,x):
        root=self.root/name; template=EDITOR/'template'
        stage_empty(SimpleNamespace(root=template,manifest={**read_json(template/MANIFEST)[0],"id":name}),
                    root,water=False)
        _author.panel(root,model,1,1.8,0xFFDE9855)
        p=Project(root);p.add(name,model,x);p.save()
        return root

    def plan(self, directory=None):
        return read_alternate_project(Project(self.a),self.b,directory or self.root)

    def test_only_used_assets_are_staged(self):
        _author.panel(self.b,"unused",.5,.7,0xFF234567)
        original=(self.a/SCENE).read_bytes(),(self.b/SCENE).read_bytes()
        plan=self.plan()
        self.assertEqual([x.relative for x in plan.assets],["resource/models/secondary.gm"])
        Project(self.a).materialize(self.stage)
        materialize_alternate_project(self.stage,plan)
        self.assertTrue((self.stage/"resource/models/secondary.gm").exists())
        self.assertFalse((self.stage/"resource/models/unused.gm").exists())
        self.assertFalse((self.a/"resource/models/secondary.gm").exists())
        self.assertEqual(original,((self.a/SCENE).read_bytes(),(self.b/SCENE).read_bytes()))

    def test_matching_name_and_bytes_can_share(self):
        rel="resource/models/secondary.gm"
        (self.a/rel).write_bytes((self.b/rel).read_bytes())
        plan=self.plan()
        Project(self.a).materialize(self.stage)
        materialize_alternate_project(self.stage,plan)
        self.assertEqual((self.stage/rel).read_bytes(),(self.a/rel).read_bytes())

    def test_same_name_different_bytes_refuses(self):
        _author.panel(self.a,"secondary",.65,.8,0xFF447766)
        with self.assertRaisesRegex(ProjectError,"conflicts with primary bytes"):
            self.plan()

    def test_changed_alternate_bytes_refuse_after_review(self):
        plan=self.plan()
        _author.panel(self.b,"secondary",.65,.8,0xFF447766)
        Project(self.a).materialize(self.stage)
        with self.assertRaisesRegex(ProjectError,"resource changed"):
            materialize_alternate_project(self.stage,plan)

    def test_saved_alternate_changed_refuses_after_review(self):
        plan=self.plan()
        p=Project(self.b);p.transform("alternate",1.3,0,0,0);p.save()
        Project(self.a).materialize(self.stage)
        with self.assertRaisesRegex(ProjectError,"Saved alternate scene changed"):
            materialize_alternate_project(self.stage,plan)

    def test_same_or_nested_and_pair_staging_into_original_rejected(self):
        with self.assertRaisesRegex(ProjectError,"separate non-nested"):
            read_alternate_project(Project(self.a),self.a,self.root)
        with self.assertRaisesRegex(ProjectError,"outside the alternate project"):
            self.plan(self.b/"previews")
        with self.assertRaisesRegex(ProjectError,"detached destination"):
            materialize_alternate_project(self.a,self.plan())

