"""Source-only tests for optional named prerequisites on native actions."""
import unittest

from project_model import ProjectError, parse_object
from scene_actions import SCENE_ACTION_RUNTIME, compile_scene_action_runtime, parse_action, scene_action_calls
from scene_lifecycle import lifecycle_script


class SceneActionConditionTest(unittest.TestCase):
    def setUp(self):
        self.target = parse_object({"id": "gate", "model": "gate", "position": [0, 0, 0], "yawDegrees": 0})
        self.objects = {"gate": self.target}
        self.row = dict(trigger="approach", phase="enter", object="gate", position=[2, 0, 0],
                        yawDegrees=0, scale=1, seconds=0.25)

    def test_exact_ungated_path(self):
        action = parse_action(self.row, {"approach": "once"}, self.objects)
        calls = scene_action_calls((action,), (self.target,))
        self.assertNotIn("Condition", "\n".join(calls))
        self.assertEqual(compile_scene_action_runtime(False), SCENE_ACTION_RUNTIME)
        self.assertNotIn("WBEditorSetActionCondition", lifecycle_script(calls, False, False, True))

    def test_flag_is_safe_id(self):
        for value in (None, True, 1, [], "", "Mixed", "a" * 49, "bad.flag", "a\n", "a\"b", "флаг"):
            with self.subTest(value=value), self.assertRaises(ProjectError):
                parse_action(dict(self.row, requiresFlag=value), {"approach": "edges"}, self.objects)

    def test_no_one_shot_condition(self):
        with self.assertRaisesRegex(ProjectError, "edges"):
            parse_action(dict(self.row, requiresFlag="reported"), {"approach": "once"}, self.objects)

    def test_condition_is_action_specific(self):
        gated = parse_action(dict(self.row, requiresFlag="reported"), {"approach": "edges"}, self.objects)
        exit_action = parse_action(dict(self.row, phase="exit"), {"approach": "edges"}, self.objects)
        calls = scene_action_calls((gated, exit_action), (self.target,))
        calls = "\n".join(calls)
        self.assertIn('WBEditorInitActionCondition("reported");\n    WBEditorAddSceneAction("approach", "enter"', calls)
        self.assertIn('WBEditorInitActionCondition("");\n    WBEditorAddSceneAction("approach", "exit"', calls)
        runtime = compile_scene_action_runtime(True)
        self.assertIn("wbActionConditionValue[wbActionCount] = 0;", runtime)
        self.assertIn("&& WBEditorAllowAction(slot) != 0", runtime)
        self.assertIn("generation != wbSceneEpoch", lifecycle_script((), False, False, True, conditions=True))


if __name__ == "__main__":
    unittest.main()
