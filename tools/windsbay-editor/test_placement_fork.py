"""A validated detached placement fork is not an in-place edit."""
import importlib.util
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from placement_fork import fork_placement
from project_model import MANIFEST, SCENE, Project, ProjectError, read_json, stage_empty
from scene_selection import save_selection

EDITOR = Path(__file__).parent
_spec = importlib.util.spec_from_file_location("fork_first_party_panel", EDITOR / "reference-use-zone/make_reference.py")
_fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fixture)


class PlacementForkTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "original"
        self.dest = self.source.parent / "forked"
        template = EDITOR / "template"
        stage_empty(SimpleNamespace(root=template, manifest=read_json(template / MANIFEST)[0]),
                    self.source, water=False)
        _fixture.panel(self.source, "panel", 1.0, 1.15, 0xFFA0B0B0)
        project = Project(self.source)
        project.add("panel-a", "panel", 0.0, 0.0, 0.0)
        project.add("panel-b", "panel", 1.3, 0.0, 0.0)
        project.save()

    def review(self, object_id="panel-a", directory=None):
        return fork_placement(Project(self.source), object_id, directory or self.dest, dry_run=True)

    def test_exact_id_and_no_write(self):
        before = (self.source / SCENE).read_bytes()
        plan = self.review()
        self.assertEqual((plan["beforeCount"], plan["afterCount"]), (2, 1))
        self.assertEqual(plan["remove"]["id"], "panel-a")
        self.assertTrue(plan["canApply"])
        self.assertFalse(self.dest.exists())
        self.assertEqual((self.source / SCENE).read_bytes(), before)
        with self.assertRaisesRegex(ProjectError, "exact ID"):
            self.review("PANEL-A")

    def test_explicit_mode_and_review_digest(self):
        with self.assertRaisesRegex(ProjectError, "Choose dry run"):
            fork_placement(Project(self.source), "panel-a", self.dest, dry_run=False)
        with self.assertRaisesRegex(ProjectError, "differs"):
            fork_placement(Project(self.source), "panel-a", self.dest, dry_run=False, expected_plan="a"*64)
        self.assertFalse(self.dest.exists())

    def test_named_selection_blocks_apply(self):
        save_selection(Project(self.source), "panel-set", ["panel-a", "panel-b"])
        plan = self.review()
        self.assertEqual(plan["blockers"][0]["resource"], "windsbay.selections.json")
        with self.assertRaisesRegex(ProjectError, "still has references"):
            fork_placement(Project(self.source), "panel-a", self.dest, dry_run=False,
                           expected_plan=plan["planSHA256"])
        self.assertFalse(self.dest.exists())

    def test_destination_inside_source_or_already_present_is_rejected(self):
        with self.assertRaisesRegex(ProjectError, "outside"):
            self.review(directory=self.source / "child")
        self.dest.mkdir()
        (self.dest / "keep").write_bytes(b"untouched")
        with self.assertRaisesRegex(ProjectError, "outside"):
            self.review()
        self.assertEqual((self.dest / "keep").read_bytes(), b"untouched")

    def test_stale_review_with_changed_unused_asset(self):
        plan = self.review()
        _fixture.panel(self.source, "spare", 0.4, 0.7, 0xFF80B0B0)
        with self.assertRaisesRegex(ProjectError, "differs"):
            fork_placement(Project(self.source), "panel-a", self.dest, dry_run=False,
                           expected_plan=plan["planSHA256"])
        self.assertFalse(self.dest.exists())

    def test_unknown_program_is_refused(self):
        (self.source / "program" / "unknown.c").write_text("void other() {}")
        with self.assertRaisesRegex(ProjectError, "exactly the stock"):
            self.review()

    def test_open_other_writer_is_refused(self):
        (self.source / ".windsbay-editor.lock").write_bytes(b"")
        with self.assertRaisesRegex(ProjectError, "editor is saving"):
            self.review()

    @unittest.skipUnless(os.name == "nt", "Windows no-clobber publication")
    def test_new_copy_only_exact_scene_diff(self):
        plan = self.review()
        result = fork_placement(Project(self.source), "panel-a", self.dest, dry_run=False,
                                expected_plan=plan["planSHA256"])
        self.assertTrue(result["saved"])
        original = {p.relative_to(self.source): p.read_bytes() for p in self.source.rglob("*") if p.is_file()}
        detached = {p.relative_to(self.dest): p.read_bytes() for p in self.dest.rglob("*") if p.is_file()}
        self.assertEqual(set(original), set(detached))
        self.assertEqual({name.as_posix() for name in original if original[name] != detached[name]}, {SCENE})
        self.assertEqual([o.id for o in Project(self.dest).objects], ["panel-b"])

