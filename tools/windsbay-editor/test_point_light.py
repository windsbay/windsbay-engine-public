"""Validate point authoring, exact staged settings, and unchanged old scenes."""
from copy import deepcopy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from project_model import MANIFEST, Project, ProjectError, read_json, stage_empty
from scene_lighting import (
    FEATURES, LIGHTING_PATH, apply_staged_lighting, configure_lighting, validated_lighting,
)
from services import scene_uses_authored_point

BASE=dict(lightingSchemaVersion=1, profile="day", **{k: False for k in FEATURES})
POINT=dict(position=[-2,1.1,.8], radius=1.6, linearRgb=[1,.5,.25], intensity=3)


class PointLight(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/"project"
        t=Path(__file__).parent/"template"
        manifest=read_json(t/MANIFEST)[0]
        stage_empty(SimpleNamespace(root=t,manifest={**manifest,"id":"point-light-unit"}),self.root,water=False)
        self.project=Project(self.root)
        self.base=self.root/"engine.ini"
        self.features={k:False for k in FEATURES}

    def test_strict_bounds(self):
        self.assertEqual(validated_lighting(dict(BASE,pointLight=POINT))["pointLight"],POINT)
        for changes in ({"position":[0,1]}, {"position":[float("nan"),1,0]}, {"position":[-1000.1,1,0]},
                        {"position":[True,1,0]}, {"radius":0.099}, {"radius":100.1}, {"radius":float("inf")},
                        {"linearRgb":[1.01,0,0]}, {"linearRgb":[0,0,0]}, {"linearRgb":[1,0,-0.01]},
                        {"intensity":.009}, {"intensity":8.01}, {"intensity":False},
                        {"intensity":float("nan")}, {"unknown":3}):
            with self.subTest(changes=changes), self.assertRaises(ProjectError):
                validated_lighting(dict(BASE,pointLight={**POINT,**changes}))
        for changes in ({"profile":"legacy"}, {"sunShadows":True}, {"contactShadows":True},
                        {"harborWater":True}, {"harborWater":True,"harborShore":True}):
            with self.subTest(changes=changes), self.assertRaises(ProjectError):
                validated_lighting(dict(BASE,pointLight=POINT,**changes))

    def test_no_source_ini_write_and_legacy_clear(self):
        authored=configure_lighting(self.project,"day",point_light=(-2,1.1,.8,1.6,1,.5,.25,3),**self.features)
        self.assertEqual(authored["pointLight"],POINT)
        raw=self.base.read_bytes()
        destination=self.root.parent/"stage"
        self.project.materialize(destination)
        self.assertEqual(self.base.read_bytes(),raw)
        stage_ini=destination/"engine.ini"
        staged=stage_ini.read_bytes()
        self.assertIn(b"d3d11_point_light = -2,1.1,0.8,1.6,1,0.5,0.25,3",staged)
        apply_staged_lighting(destination)
        self.assertEqual(stage_ini.read_bytes(),staged)
        configure_lighting(self.project,"day",**self.features)
        self.assertFalse(scene_uses_authored_point(self.root))
        second=self.root.parent/"second"
        self.project.materialize(second)
        self.assertNotIn(b"d3d11_point_light",(second/"engine.ini").read_bytes())

    def test_ini_guard_boundary(self):
        self.assertFalse(scene_uses_authored_point(self.root))
        self.base.write_bytes(b"\xef\xbb\xbf   D3D11_POINT_LIGHT = 1,2,2,3,1,1,1,2\r\n" + self.base.read_bytes())
        self.assertTrue(scene_uses_authored_point(self.root))
        self.base.write_bytes(b"[test]\r\nd3d11_point_light = 1,2,2,3,1,1,1,2\r\n")
        self.assertFalse(scene_uses_authored_point(self.root))

    def test_existing_sun_compatible(self):
        self.assertIn("sunDirection",validated_lighting(dict(BASE,sunDirection=[0,1,0])))
        self.assertIn("pointLight",validated_lighting(dict(BASE,sunDirection=[0,1,0],pointLight=POINT)))


if __name__=="__main__":
    unittest.main()

