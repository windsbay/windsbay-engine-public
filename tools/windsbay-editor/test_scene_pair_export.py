"""Publication guards for a guarded ZIP of two separately authored static scenes."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from project_model import MANIFEST, Project, ProjectError, locked_project, read_json, stage_empty
from scene_pair_project import read_alternate_project
from services import _export_publication
from test_scene_pair_project import _author


class AlternateExportTest(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home=Path(temp.name)
        template=Path(__file__).parent/'template'
        manifest=read_json(template/MANIFEST)[0]
        self.a=home/'primary';self.b=home/'other';self.output=home/'internal.zip'
        for root,model,x in ((self.a,"base",0),(self.b,"alternate",1)):
            stage_empty(SimpleNamespace(root=template,manifest={**manifest,"id":root.name}),root,water=False)
            _author.panel(root,model,1,1.8,0xFFDE9855)
            project=Project(root);project.add(root.name,model,x);project.save()
        self.project=Project(self.a)
        self.plan=read_alternate_project(self.project,self.b,self.output)

    def test_exact_revisions_lock_both_writers_only_in_publication_window(self):
        locks=[root/'.windsbay-editor.lock' for root in (self.a,self.b)]
        self.assertFalse(any(path.exists() for path in locks))
        with _export_publication(self.project,self.plan):
            self.assertTrue(all(path.is_file() for path in locks))
        self.assertFalse(any(path.exists() for path in locks))

    def test_busy_alternate_writer_refuses_and_drops_other_lock(self):
        with locked_project(self.b):
            with self.assertRaises(ProjectError):
                with _export_publication(self.project,self.plan):
                    self.fail("A busy B must not allow publication")
            self.assertFalse((self.a/'.windsbay-editor.lock').exists())

    def test_alternate_revision_changes_do_not_reach_publish(self):
        alternate=Project(self.b)
        alternate.transform(self.b.name,1.5,0,0,0);alternate.save()
        with self.assertRaisesRegex(ProjectError,"Saved alternate scene changed"):
            with _export_publication(self.project,self.plan):
                self.fail("A stale B must not allow publication")

    def test_changes_to_shared_primary_slot_are_detected(self):
        rel="resource/models/alternate.gm"
        (self.a/rel).write_bytes((self.b/rel).read_bytes())
        with self.assertRaisesRegex(ProjectError,"Primary resource sharing changed"):
            with _export_publication(self.project,self.plan):
                self.fail("The review did not have this shared file")
        shared=read_alternate_project(self.project.__class__(self.a),self.b,self.output)
        _author.panel(self.a,"alternate",.7,1.3,0xFF444777)
        with self.assertRaisesRegex(ProjectError,"conflicts with primary bytes"):
            with _export_publication(self.project,shared):
                self.fail("Conflicting shared bytes must block publication")

    def test_exact_same_named_shared_source_still_allowed(self):
        rel="resource/models/alternate.gm"
        (self.a/rel).write_bytes((self.b/rel).read_bytes())
        current=Project(self.a)
        plan=read_alternate_project(current,self.b,self.output)
        self.assertEqual(plan.shared,{rel})
        with _export_publication(current,plan):
            self.assertFalse(self.output.exists())

