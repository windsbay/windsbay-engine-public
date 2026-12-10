"""Stock camera key maps remain project-local and work with legacy v1 exports."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from project_model import MANIFEST, Project, ProjectError, read_json, stage_empty
from scene_camera import configure_start_camera
from scene_input import INPUT_PATH, configure_input, read_input, runtime_input_script, show_input, validate_input

EDITOR = Path(__file__).parent
CONTROL = "program/editor_scene.c"


class StockInputTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "source"
        template = EDITOR / "template"
        stage_empty(SimpleNamespace(root=template, manifest=read_json(template / MANIFEST)[0]),
                    self.root, water=False)
        self.project = Project(self.root)
        self.control = self.root / CONTROL
        self.original = self.control.read_bytes()
        self.legacy = {"inputSchemaVersion": 1, "interact": "F", "forward": "I"}

    def test_default_no_sidecar(self):
        self.assertIsNone(read_input(self.root))
        self.assertEqual(show_input(self.project), {
            "authored": None, "effective": dict(interact="E", forward="W", left="A", right="D", back="S"),
            "fixed": {"exit": "Escape"},
        })
        self.assertIsNone(runtime_input_script(self.root, None))

    def test_legacy_and_full_map_roundtrip(self):
        self.assertEqual(configure_input(self.project, interact="f", forward="I"), self.legacy)
        legacy_controller = runtime_input_script(self.root, read_input(self.root))
        self.assertIn(b"WB_EDITOR_INPUT_V1", legacy_controller)
        data = configure_input(self.project, left="j", right="L", back="K")
        self.assertEqual(data, {"inputSchemaVersion": 2, "interact": "F", "forward": "I",
                                "left": "J", "right": "L", "back": "K"})
        self.assertEqual(read_input(self.root), data)
        self.assertEqual(self.control.read_bytes(), self.original)
        new_controller = runtime_input_script(self.root, data)
        self.control.write_bytes(legacy_controller)
        self.assertEqual(runtime_input_script(self.root, data), new_controller)
        self.control.write_bytes(new_controller)
        self.assertEqual(runtime_input_script(self.root, data), new_controller)
        self.assertEqual(runtime_input_script(self.root, self.legacy), legacy_controller)

    def test_partial_inputs_are_preserved(self):
        configure_input(self.project, left="J", right="L", back="K")
        configure_input(self.project, back="M")
        self.assertEqual(show_input(self.project)["effective"],
                         dict(interact="E", forward="W", left="J", right="L", back="M"))

    def test_collision_rejects_all_and_swap_is_atomic(self):
        path = self.root / INPUT_PATH
        configure_input(self.project, interact="F", forward="I")
        before = path.read_bytes()
        for kw in (dict(left="D"), dict(back="F"), dict(left="I", right="L", back="K"),
                   dict(left="K", right="K"), dict(forward="A")):
            with self.subTest(kw=kw), self.assertRaisesRegex(ProjectError, "collision"):
                configure_input(self.project, **kw)
            self.assertEqual(path.read_bytes(), before)
        swapped = configure_input(self.project, left="D", right="A")
        self.assertEqual(swapped, {"inputSchemaVersion": 2, "interact": "F", "forward": "I",
                                   "left": "D", "right": "A", "back": "S"})
        reused = configure_input(self.project, left="J", interact="D")
        self.assertEqual((reused["left"], reused["interact"]), ("J", "D"))

    def test_explicit_reset_matches_original_bytes(self):
        configure_input(self.project, left="J", right="L", back="K", interact="F", forward="I")
        self.control.write_bytes(runtime_input_script(self.root, read_input(self.root)))
        data = configure_input(self.project, reset=True)
        self.assertEqual(data, {"inputSchemaVersion": 1, "interact": "E", "forward": "W"})
        self.assertEqual(runtime_input_script(self.root, data), self.original)
        self.assertEqual(runtime_input_script(self.root, None), self.original)

    def test_generated_keeps_edges_and_fixed_escape(self):
        data = configure_input(self.project, left="J", right="L", back="K")
        output = runtime_input_script(self.root, data)
        self.assertIn(b"WindsBayHeldKey(editorBoundRightKey) - WindsBayHeldKey(editorBoundLeftKey)", output)
        self.assertIn(b"WindsBayHeldKey(editorBoundForwardKey) - WindsBayHeldKey(editorBoundBackKey)", output)
        self.assertIn(b"if (WindsBayHeldKey(27) != 0)", output)
        self.assertIn(b"interact != 0 && editorInteractHeld == 0", output)

    def test_malformed_descriptors_fail(self):
        for bad in ({"inputSchemaVersion": True, **dict(interact="E", forward="W")},
                    {**self.legacy, "left": "J"},
                    {**self.legacy, "inputSchemaVersion": 2, "left": "J"},
                    {**self.legacy, "inputSchemaVersion": 3},
                    {**self.legacy, "interact": "A"}):
            with self.subTest(bad=bad), self.assertRaises(ProjectError):
                validate_input(bad)

    def test_invalid_key_or_reset_combination_never_writes(self):
        for key in ("Escape", "Ctrl+A", "65", "é", "ı", "  ", 65):
            with self.subTest(key=key), self.assertRaises(ProjectError):
                configure_input(self.project, left=key)
        with self.assertRaises(ProjectError):
            configure_input(self.project, right="L", reset=True)
        self.assertFalse((self.root / INPUT_PATH).exists())
        self.assertEqual(self.control.read_bytes(), self.original)

    def test_custom_source_and_corrupt_marker_fail_closed(self):
        data = configure_input(self.project, left="J", right="L")
        valid = runtime_input_script(self.root, data)
        for invalid in (valid + b"\n// custom tail\n",
                        valid.replace(b"WB_EDITOR_INPUT_V2", b"WB_EDITOR_INPUT_V3"),
                        valid.replace(b"editorBoundLeftKey = 74", b"editorBoundLeftKey = 91"),
                        valid.replace(b"WindsBayHeldKey(editorBoundBackKey)", b"WindsBayHeldKey(83)")):
            self.control.write_bytes(invalid)
            with self.assertRaises(ProjectError):
                runtime_input_script(self.root, data)

    def test_camera_and_v2_then_reset_preserve_camera_controller(self):
        from scene_camera import apply_staged_start_camera
        configure_start_camera(self.project, dict(position=[0, 2, 6], yawDegrees=180, pitchDegrees=22, distance=6))
        apply_staged_start_camera(self.root)
        camera = self.control.read_bytes()
        self.assertIn(b"sin(wbStartViewYaw) * forward", camera)
        data = configure_input(self.project, left="J", right="L", back="K")
        self.control.write_bytes(runtime_input_script(self.root, data))
        self.assertIn(b"sin(wbStartViewYaw) * forward", self.control.read_bytes())
        self.assertEqual(runtime_input_script(self.root, configure_input(self.project, reset=True)), camera)

