from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest

from project_model import MANIFEST, Project, ProjectError, read_json, stage_empty
from scene_bsp import inspect_scene_bsp, inspect_gm_bsp
from resource_index import gm_info


HERE = Path(__file__).parent


def reference(folder, filename):
    spec = spec_from_file_location(folder.replace("-", "_"), HERE/folder/filename)
    mod = module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fixture(root):
    template = HERE/"template"
    manifest = read_json(template/MANIFEST)[0]
    stage_empty(SimpleNamespace(root=template, manifest={**manifest,"id":"bsp-inspection-test"}),root, water=False)
    passage = reference("reference-moving-gate", "make_passage.py")
    ramp = reference("reference-ramp-traversal", "make_reference.py")
    points = [(-.92,0,0),(.92,0,0),(.92,1.65,0),(-.92,1.65,0)]
    passage.make_panel(root,"gate",points,0xFFD58D26,collision=True)
    passage.make_panel(root,"ghost",points,0xFF3FC9CF,collision=False)
    ramp.base.panel(root,"floor",[(-1,0,-1),(-1,0,1),(1,0,1),(1,0,-1)],
                    0xFF435866,floor=True,with_bsp=True)
    ramp.ramp(root,"ramp",0,2,.8,0xFF435866,True)
    p = Project(root)
    for name,x,z in (("gate",0,0),("ghost",3,0),("floor",-6,0),("ramp",6,0),
                     ("gate-copy",-3,0)):
        p.add(name,"gate" if name=="gate-copy" else name,x,0,z)
    p.save()
    return Project(root)


class SceneBsp(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/"project"
        self.project=fixture(self.root)
        self.gate=self.root/"resource/models/gate.gm"
        self.before=self.gate.read_bytes()
        self.bsp_start=self.before.index(struct.pack("<3i",2,4,2),72)

    def test_scoped_report_and_required_placement(self):
        result=inspect_scene_bsp(self.project,["gate","ramp"])
        status={p["object"]:p["status"] for p in result["placements"]}
        self.assertTrue(result["ok"])
        self.assertFalse(result["runtimeOwnershipVerified"])
        self.assertEqual(status,dict(gate="verified-planar-leaf",ghost="no-bsp",floor="verified-planar-leaf",
                                     ramp="verified-planar-leaf",**{"gate-copy":"verified-planar-leaf"}))
        self.assertFalse(inspect_scene_bsp(self.project,["ghost"])["ok"])
        with self.assertRaises(ProjectError):
            inspect_scene_bsp(self.project,["GATE"])
        with self.assertRaises(ProjectError):
            inspect_scene_bsp(self.project,["gate","gate"])
        self.assertEqual(self.gate.read_bytes(),self.before)

    def test_malformed_bsp_gm_info_previously_accepted(self):
        start=self.bsp_start
        tests=[(self.before[:-1],"extend beyond"),
               (self.before[:start+32]+bytes([8])+self.before[start+33:],"face list"),
               (self.before[:-1]+bytes([220]),"missing or repeated vertices"),
               (self.before[:start+12]+struct.pack("<f",float("nan"))+self.before[start+16:],"non-finite")]
        for data, reason in tests:
            self.gate.write_bytes(data)
            self.assertEqual(gm_info(self.gate)[1]["triangles"],2)
            result=inspect_scene_bsp(self.project,[])
            self.assertFalse(result["ok"])
            invalid={p["object"]:p["reason"] for p in result["placements"] if p["status"]=="corrupt"}
            self.assertEqual(set(invalid),{"gate","gate-copy"})
            self.assertIn(reason,invalid["gate"])
            self.assertEqual(self.gate.read_bytes(),data)

    def test_complex_root_is_unverified_and_does_not_claim_corruption(self):
        data=bytearray(self.before)
        struct.pack_into("<I",data,self.bsp_start+12+16,(2<<24)|(1<<23))
        self.gate.write_bytes(data)
        self.assertEqual(inspect_gm_bsp(self.gate)["status"],"unsupported")
        self.assertTrue(inspect_scene_bsp(self.project,[])["ok"])
        self.assertFalse(inspect_scene_bsp(self.project,["gate"])["ok"])


if __name__=="__main__":
    unittest.main()

