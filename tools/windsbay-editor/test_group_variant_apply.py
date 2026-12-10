from pathlib import Path
import tempfile
import unittest

from group_variant_apply import apply_variant
from project_model import Project, ProjectError, SCENE, json_bytes, read_json
from scene_groups import make_group, place_group, relative_path
from test_bsp_panel_authoring import empty
from test_clip_event_authoring import _author

POS=(.2,.15,0.)
YAW=12.
SCALE=1.1


def templates(root):
    empty(root)
    for model,color,extent in (
        ("panel-a",0xffd88311,1.1),("panel-b",0xff1a8aed,1.6),
        ("pole",0xff2cd85c,.9),("witness",0xff909090,.65)):
        _author.frame(root,model,color,extent)
    p=Project(root)
    p.add("anchor","pole",-5,0,0)
    p.add("wing","panel-a",-4.2,0,0)
    p.add("module-unrelated","witness",2.5,0,.2)
    p.save()
    make_group(p,"original",["anchor","wing"])
    a=root/relative_path("original")
    variant=read_json(a)[0]
    variant["id"]="variant"
    variant["objects"][0]["model"]="witness"
    variant["objects"][1]["model"]="panel-b"
    variant["objects"][1]["position"]=[1.6,.1,0]
    variant["objects"][1]["yawDegrees"]=20
    (root/relative_path("variant")).write_bytes(json_bytes(variant))
    return p


def fixture(root):
    p=templates(root)
    place_group(p,"original","module",POS,YAW,SCALE)
    place_group(p,"original","other",(-2,0,1.2),0,1)
    p.save()
    return Project(root)


def files(root):
    return {p.relative_to(root).as_posix():p.read_bytes() for p in root.rglob("*") if p.is_file()}


class ApplyVariantTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/"project"
        self.p=fixture(self.root)

    def convert(self,before="original",after="variant",plan=None,project=None,prefix="module"):
        return apply_variant(project or Project(self.root),before,after,prefix,POS,YAW,SCALE,
                             dry_run=plan is None,expected_plan=plan)

    def test_exact_place_change_only_target_rows_then_reverse_exact(self):
        original=files(self.root)
        prior=Project(self.root).objects
        plan=self.convert()
        self.assertEqual(files(self.root),original)
        self.assertEqual(plan["anchor"],"module-anchor")
        self.assertEqual([r["id"] for r in plan["members"]],["module-anchor","module-wing"])
        self.assertTrue(self.convert(plan=plan["planSHA256"])["saved"])
        current=Project(self.root).objects
        self.assertEqual([obj.id for obj in current],[obj.id for obj in prior])
        self.assertEqual({a.id for a,b in zip(prior,current,strict=True) if a!=b},{"module-anchor","module-wing"})
        self.assertEqual(Project(self.root).find("module-wing").model,"panel-b")
        later=files(self.root)
        self.assertEqual({k for k in later if later[k]!=original[k]},{SCENE})
        reverse=self.convert("variant","original")
        self.convert("variant","original",plan=reverse["planSHA256"])
        self.assertEqual(files(self.root),original)

    def test_manual_edit_no_members_or_ambiguous_template_are_refused(self):
        p=Project(self.root)
        item=p.find("module-wing")
        p.transform(item.id,item.x,item.y+.1,item.z,item.yaw,item.scale)
        p.save()
        changed=files(self.root)
        with self.assertRaisesRegex(ProjectError,"manual edits"):
            self.convert()
        with self.assertRaisesRegex(ProjectError,"instance IDs are missing"):
            self.convert(prefix="missing")
        self.assertEqual(files(self.root),changed)
        target=self.root/relative_path("variant")
        doc=read_json(target)[0]
        doc["objects"].reverse()
        target.write_bytes(json_bytes(doc))
        with self.assertRaisesRegex(ProjectError,"same exact ordered member IDs"):
            self.convert()

    def test_scene_stale_template_stale_asset_and_failed_writer(self):
        from unittest.mock import patch
        a=self.convert()
        target=self.root/relative_path("variant")
        raw=target.read_bytes()
        target.write_bytes(raw+b" ")
        with self.assertRaisesRegex(ProjectError,"plan SHA-256 differs"):
            self.convert(plan=a["planSHA256"])
        target.write_bytes(raw)
        model=self.root/"resource/models/panel-b.gm"
        m=model.read_bytes()
        _author.frame(self.root,"panel-b",0xff104090,1.7)
        with self.assertRaisesRegex(ProjectError,"plan SHA-256 differs"):
            self.convert(plan=a["planSHA256"])
        model.write_bytes(m)
        scene=self.root/SCENE
        scene.write_bytes(scene.read_bytes()+b" ")
        with self.assertRaisesRegex(ProjectError,"revision changed"):
            self.convert(project=self.p)
        b=self.convert()
        before=files(self.root)
        with patch("group_variant_apply.replace_bytes",side_effect=OSError("test I/O failure")), \
                self.assertRaisesRegex(OSError,"test I/O"):
            self.convert(plan=b["planSHA256"])
        self.assertEqual(files(self.root),before)

    def test_would_break_scene_action_refuses_and_does_not_write(self):
        from scene_actions import configure_scene_action
        from scene_triggers import configure_trigger
        p=Project(self.root)
        configure_trigger(p,dict(id="zone",cue="zone",mode="edges",minimum=[0,0,0],maximum=[1,1,1]))
        configure_scene_action(p,dict(trigger="zone",phase="enter",object="module-wing",
                               position=[0,0,0],yawDegrees=0,scale=1,seconds=.1))
        target=self.root/relative_path("variant")
        doc=read_json(target)[0]
        from project_model import json_bytes
        (self.root/"resource/animations").mkdir()
        (self.root/"resource/animations/idle.clip.json").write_bytes(json_bytes(
            {"schemaVersion":1,"id":"idle","fps":1,"frames":["panel-a","panel-b"]}))
        doc["objects"][1]["clip"]="idle"
        target.write_bytes(json_bytes(doc))
        before=files(self.root)
        with self.assertRaisesRegex(ProjectError,"static scene object"):
            self.convert()
        self.assertEqual(files(self.root),before)


if __name__=="__main__":
    unittest.main()

