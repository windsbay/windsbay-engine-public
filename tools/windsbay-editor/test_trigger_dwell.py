"""Source-level bounds, wiring and exact legacy checks for native dwell."""
from copy import deepcopy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from project_model import MANIFEST, Project, ProjectError, read_json, stage_empty
from scene_triggers import (
    TRIGGER_PATH, TRIGGER_RUNTIME, compile_trigger_runtime, configure_trigger,
    parse_trigger, read_scene_triggers, trigger_script_calls,
)

def row(**overrides):
    return {"id":"plate","cue":"press","minimum":[-1,0,-1],"maximum":[1,1,1],
            "mode":"edges",**overrides}


class Dwell(unittest.TestCase):
    def test_exact_legacy(self):
        old = parse_trigger(row())
        self.assertNotIn("dwellMs", old)
        self.assertEqual(compile_trigger_runtime([old]),TRIGGER_RUNTIME)
        self.assertEqual(trigger_script_calls([old]),(
            '    WBEditorAddTrigger("plate", "press", -1.00000000, 0.00000000, -1.00000000, 1.00000000, 1.00000000, 1.00000000, 0);',
            '    SetEventHandler("WindsBayEditorTriggerPosition", "WBEditorReadTriggerPosition", 0);',
        ))

    def test_bounds_and_modes(self):
        for delay in (250, 5000):
            self.assertEqual(parse_trigger(row(dwellMs=delay))["dwellMs"],delay)
        for changes in ({"dwellMs":249},{"dwellMs":5001},{"dwellMs":True},{"dwellMs":350.5},
                        {"dwellMs":float("inf")},{"dwellMs":float("nan")},{"dwellMs":"350"},
                        {"dwellMs":350,"mode":"once"},{"dwellMs":350,"mode":"use-toggle"},
                        {"dwellMs":350,"minimum":[float("inf"),0,-1]},
                        {"dwellMs":350,"maximum":[1001,1,1]}):
            with self.subTest(changes=changes), self.assertRaises(ProjectError):
                parse_trigger(row(**changes))

    def test_compose_existing_use_and_off(self):
        layers=[parse_trigger(row(dwellMs=500)),parse_trigger(row(id="switch",mode="use-toggle"))]
        text=compile_trigger_runtime(layers)
        self.assertIn("WBEditorAutoTriggerEnabled(slot)",text)
        self.assertIn("inside = WBEditorQualifyDwell(slot, inside);",text)
        self.assertEqual(text.count("WBEditorResetDwellPending(); return;"),1)
        self.assertIn('    SetEventHandler("frame", "WBEditorTickDwell", 0);',trigger_script_calls(layers))
        no=compile_trigger_runtime(layers[1:])
        self.assertNotIn("WBEditorQualifyDwell",no)

    def test_source_persistence_and_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            t=Path(__file__).parent/"template"
            m=read_json(t/MANIFEST)[0]
            p=Path(tmp)/"source"
            stage_empty(SimpleNamespace(root=t,manifest={**m,"id":"trigger-dwell-reference"}),p,water=False)
            pr=Project(p)
            scene=(p/"windsbay.scene.json").read_bytes()
            configure_trigger(pr,row(dwellMs=350))
            tb=p/TRIGGER_PATH
            before=tb.read_bytes()
            with self.assertRaises(ProjectError):
                configure_trigger(pr,row(dwellMs=-1),replace_existing=True)
            self.assertEqual(tb.read_bytes(),before)
            self.assertEqual(read_scene_triggers(p)[0]["dwellMs"],350)
            self.assertIn("WBEditorSetTriggerDwell(0.350);",pr.object_script())
            self.assertIn("WBEditorResetDwellSlots();",pr.object_script())
            configure_trigger(pr,row(),replace_existing=True)
            self.assertNotIn("dwellMs",read_scene_triggers(p)[0])
            self.assertNotIn("WBEditorResetDwellSlots();",pr.object_script())
            self.assertEqual((p/"windsbay.scene.json").read_bytes(),scene)


if __name__ == "__main__":
    unittest.main()

