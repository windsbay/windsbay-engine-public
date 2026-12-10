"""Recover an unsaved placement without silently resetting saved runtime settings."""
import importlib.util
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from material_profiles import remap_gm
from project_model import SCENE, Project, ProjectError
from scene_input import INPUT_PATH, configure_input, show_input
from scene_lod import LOD_PATH, configure_lod, read_lod
import session_recovery as recovery
from test_scene_lod import fixture, row

EDITOR=Path(__file__).parent
_spec=importlib.util.spec_from_file_location('recover_reference_alpha',EDITOR/'reference-alpha-mask/make_reference.py')
_alpha=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_alpha)
FAR='resource/models/tower_far.gm'
DDS='resource/textures/recover-lod.dds'


def authored(root):
    project=fixture(root)
    (root/DDS).parent.mkdir()
    (root/DDS).write_bytes(_alpha.cutout_dds(16))
    (root/FAR).write_bytes(remap_gm((root/FAR).read_bytes(),Path(DDS).name))
    configure_input(project,interact="F",forward="I",left="J",right="L",back="K")
    configure_lod(project,row())
    return project


def ledger(root):
    return {f.relative_to(root).as_posix():f.read_bytes() for f in root.rglob('*') if f.is_file()}


@unittest.skipUnless(os.name=="nt","Detached recovery is scoped to the Windows stock editor.")
class RecoveryRuntimeTest(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home=Path(temp.name)
        self.root=home/"original"
        self.copy=home/"detached"
        self.project=authored(self.root)
        self.profile=recovery.SessionRecovery(home/"editor-profile")
        self.project.transform("tower",.25,0,0,0)
        self.assertTrue(self.profile.snapshot(self.project,"tower"))
        self.digest=self.profile.inspect(self.project).snapshot_sha256

    def test_exact_input_lod_and_model_texture_survive_fork(self):
        before=ledger(self.root)
        receipt=self.profile.fork(Project(self.root),self.copy,self.digest)
        self.assertTrue(receipt["sourceUnchanged"])
        self.assertEqual(ledger(self.root),before)
        reopened=Project(self.copy)
        self.assertEqual(reopened.find("tower").x,.25)
        self.assertEqual(Project(self.root).find("tower").x,0)
        self.assertEqual(show_input(reopened)["effective"],
                         dict(interact="F",forward="I",left="J",right="L",back="K"))
        self.assertEqual(read_lod(self.copy,reopened.objects)[0]["farModel"],"tower_far")
        for name in (INPUT_PATH,LOD_PATH,FAR,DDS):
            self.assertEqual((self.copy/name).read_bytes(),before[name])

    def test_input_changed_after_copy_is_refused_without_publication(self):
        clone=recovery._write_detached
        def race(project,dest):
            result=clone(project,dest)
            configure_input(Project(self.root),left="N")
            return result
        with patch("session_recovery._write_detached",side_effect=race):
            with self.assertRaisesRegex(ProjectError,"Saved input or LOD settings changed"):
                self.profile.fork(Project(self.root),self.copy,self.digest)
        self.assertFalse(self.copy.exists())
        self.assertEqual(show_input(Project(self.root))["effective"]["left"],"N")

    def test_nested_lod_payload_changed_after_copy_is_refused(self):
        clone=recovery._write_detached
        def race(project,dest):
            result=clone(project,dest)
            (self.root/DDS).write_bytes(_alpha.cutout_dds(8))
            return result
        with patch("session_recovery._write_detached",side_effect=race):
            with self.assertRaisesRegex(ProjectError,"Recovery source changed.*recover-lod.dds"):
                self.profile.fork(Project(self.root),self.copy,self.digest)
        self.assertFalse(self.copy.exists())
        self.assertEqual((self.root/DDS).read_bytes(),_alpha.cutout_dds(8))

    def test_missing_lod_texture_blocks_current_recovery(self):
        (self.root/DDS).unlink()
        with self.assertRaisesRegex(ProjectError,"recover-lod.dds"):
            self.profile.fork(Project(self.root),self.copy,self.digest)
        self.assertFalse(self.copy.exists())
        self.assertFalse((self.root/DDS).exists())

    def test_no_new_sidecar_when_neither_authored(self):
        (self.root/INPUT_PATH).unlink()
        (self.root/LOD_PATH).unlink()
        self.profile.fork(Project(self.root),self.copy,self.digest)
        self.assertFalse((self.copy/INPUT_PATH).exists())
        self.assertFalse((self.copy/LOD_PATH).exists())
        self.assertFalse((self.copy/FAR).exists())
        self.assertFalse((self.copy/DDS).exists())

