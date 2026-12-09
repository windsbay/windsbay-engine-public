from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from author import ProjectError, generate, install, parse
from types import SimpleNamespace
from project_model import Project, MANIFEST, read_json, stage_empty
from author import EDITOR


class Objectives(unittest.TestCase):
    def setUp(self):
        self.example = Path(__file__).with_name("example.json")
        self.doc = json.loads(self.example.read_text(encoding="utf-8"))

    def test_exact_generation(self):
        title, steps = parse(self.doc)
        script = generate(title, steps)
        self.assertIn('SendMessage(&wbGoalHud, "lssss", 1, "Signal Check"', script)
        self.assertIn('wbGoalLabel[1] = "Acknowledge at the blue station";', script)
        self.assertNotIn("@", script)
        allowed = deepcopy(self.doc)
        allowed["steps"] = [dict(label=f"Target {i}", minXZ=[i*4,0], maxXZ=[i*4+1,1]) for i in range(8)]
        self.assertIn('wbGoalLabel[7]', generate(*parse(allowed)))

    def test_invalid_source(self):
        scenarios = {"empty": [], "many": self.doc["steps"] * 5}
        for name, steps in scenarios.items():
            with self.subTest(name=name), self.assertRaises(ProjectError):
                parse(dict(self.doc, steps=steps))
        rows = ({"minXZ":[-0.90,-.35]}, {"minXZ":[-1.6,-.35]}, {"minXZ":[1.10,.35]},
                {"minXZ":[False,0]}, {"minXZ":[float("nan"),0]}, {"minXZ":[.4001,0]},
                {"minXZ":[-10001,0]}, {"label":'A "quoted" line'}, {"label":"A"*45},
                {"resource":"elsewhere"}, {"label":"A\nNew row"})
        for row in rows:
            with self.subTest(row=row), self.assertRaises(ProjectError):
                data = deepcopy(self.doc)
                data["steps"][1].update(row)
                parse(data)

    def test_no_overwrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"project"
            template = EDITOR/"template"
            manifest = read_json(template/MANIFEST)[0]
            stage_empty(SimpleNamespace(root=template, manifest={**manifest,"id":"test-ordered-objectives"}),p,water=False)
            scene = (p/"windsbay.scene.json").read_bytes()
            target = p/"program/ordered_objectives.c"
            target.write_bytes(b"existing author bytes")
            with self.assertRaises(ProjectError):
                install(p, self.example)
            self.assertEqual(target.read_bytes(),b"existing author bytes")
            self.assertFalse((p/"windsbay.extension.json").exists())
            target.unlink()
            lock = p/".windsbay-editor.lock"
            lock.write_bytes(b"test existing editor")
            with self.assertRaises(ProjectError):
                install(p,self.example)
            self.assertEqual(lock.read_bytes(),b"test existing editor")
            self.assertFalse(target.exists())
            lock.unlink()
            self.assertEqual(install(p,self.example)["steps"],2)
            before = target.read_bytes()
            with self.assertRaises(ProjectError):
                install(p,self.example)
            self.assertEqual(before,target.read_bytes())
            self.assertEqual(scene,(p/"windsbay.scene.json").read_bytes())
            self.assertEqual(Project(p).extension["id"], "ordered-objectives")


if __name__ == "__main__":
    unittest.main()

