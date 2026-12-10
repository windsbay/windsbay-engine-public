"""Scene library comparison is read-only and names differences precisely."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from project_model import ProjectError, SCENE
from scene_resource_compare import _Fingerprints, compare_scene_resources


class ResourceComparisonTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.fixture("source")
        self.target = self.fixture("target")

    def fixture(self, name):
        root = self.root / name
        (root / "resource/sounds").mkdir(parents=True)
        data = name.encode("ascii")
        (root / SCENE).write_bytes(data)
        return SimpleNamespace(root=root, id=name, saved_data=data, resources=())

    def place(self, project, name, data):
        file = project.root / name
        file.write_bytes(data)
        project.resources += (name,)

    def test_multiple_sides_and_exact_owner(self):
        same = "resource/sounds/equal.wav"
        missing = "resource/sounds/missing.wav"
        different = "resource/sounds/different.wav"
        unique = "resource/sounds/only-target.wav"
        for name in (same, missing, different):
            self.place(self.source, name, b"source")
        self.place(self.target, same, b"source")
        self.place(self.target, different, b"target")
        self.place(self.target, unique, b"target")
        owner = {("clip-audio", "main-cog", "cog-lock")}
        with patch("scene_resource_compare._scene_assets", side_effect=[dict.fromkeys((same, missing, different), owner),
                                                                         {unique: owner, same: owner}]):
            result = compare_scene_resources(self.source, self.target)
        self.assertEqual(result["summary"], {"identical":1,"different":1,"missing":1,
                                             "different-case":0,"unavailable":0})
        self.assertEqual(result["targetOnly"][0]["resource"], unique)
        self.assertIsNone(next(r for r in result["sourceAssets"] if r["resource"] == missing)["target"])
        self.assertEqual(result["sourceAssets"][0]["source"]["usedBy"],
                         [{"kind":"clip-audio","id":"main-cog","eventOrPhase":"cog-lock"}])
        self.assertEqual(result["exitCode"],1)

    def test_case_only_is_not_a_portable_identity(self):
        lower, upper = ("resource/sounds/tone.wav", "resource/sounds/Tone.wav")
        self.place(self.source, lower, b"same")
        self.place(self.target, upper, b"same")
        with patch("scene_resource_compare._scene_assets", side_effect=[{lower: set()}, {upper: set()}]):
            result = compare_scene_resources(self.source, self.target)
        self.assertEqual(result["sourceAssets"][0]["status"],"different-case")
        self.assertFalse(result["targetOnly"])

    def test_stale_saved_scene_rejected(self):
        (self.target.root / SCENE).write_bytes(b"raced")
        with patch("scene_resource_compare._scene_assets", return_value={}):
            with self.assertRaisesRegex(ProjectError, "changed during comparison"):
                compare_scene_resources(self.source, self.target)

    def test_bounded_file_reads_and_nested_rejection(self):
        name = "resource/sounds/big.wav"
        self.place(self.target, name, b"12345678")
        with patch("scene_resource_compare._MAX_FILE", 4):
            with self.assertRaisesRegex(ProjectError, "byte budget"):
                _Fingerprints(self.target.root).read(name)
        child = SimpleNamespace(root=self.target.root/"inner")
        with self.assertRaisesRegex(ProjectError, "separate, non-nested"):
            compare_scene_resources(self.target, child)
