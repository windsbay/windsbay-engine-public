"""Author a translating BSP deck, static landing, wall and rider in a new project."""
import argparse
import importlib.util
import os
from pathlib import Path
import shutil
import struct
import tempfile
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
EDITOR = HERE.parent
GROUND = EDITOR / "reference-ground-support"
GATE = EDITOR / "reference-moving-gate"
spec = importlib.util.spec_from_file_location("wb_ground", GROUND / "make_reference.py")
ground = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ground)
from project_export import _plain_path
from project_model import MANIFEST, Project, read_json, stage_empty

def wall(project, bsp):
    path = project / "resource/models/ride_wall.gm"
    pts = [(0,.26,-.36),(0,.26,.36),(0,1.35,.36),(0,1.35,-.36)]
    vertices = [(*p,-1,0,0,0xff983f45,float(i in (1,2)),float(i >= 2)) for i,p in enumerate(pts)]
    data = bytearray(ground.encode_gm("ride_wall",vertices,ground.TRIANGLES))
    if bsp:
        struct.pack_into("<i",data,4,struct.unpack_from("<i",data,4)[0] | 2)
        leaf=bytearray(48)
        # One reserved upright planar leaf. The render and collision vertex
        # positions are identical, including the clear gap under this wall.
        struct.pack_into("<4fI",leaf,0,-1,0,0,0,2 << 24)
        leaf[20:26]=bytes((0,0,0,1,0,0))
        data.extend(struct.pack("<3i",2,4,2))
        data.extend(leaf)
        data.extend(b"".join(struct.pack("<3f",*p) for p in pts))
        data.extend(ground.FACES)
    path.write_bytes(data)
    ground.gm_info(path)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination",type=Path)
    ctrl=parser.add_mutually_exclusive_group()
    ctrl.add_argument("--render-only-deck", action="store_true", help=argparse.SUPPRESS)
    ctrl.add_argument("--render-only-wall", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if os.name!="nt":
        parser.error("Use native Windows.")
    dest=args.destination.absolute()
    _plain_path(dest.parent,directory=True)
    if os.path.lexists(dest):
        parser.error("Choose a new directory.")
    with tempfile.TemporaryDirectory(prefix=".moving-deck-",dir=dest.parent) as temp:
        project=Path(temp)/"project"
        template=EDITOR/"template"
        manifest,_=read_json(template/MANIFEST)
        stage_empty(SimpleNamespace(root=template,manifest={**manifest,"id":"windsbay-moving-platform-reference"}),project,water=False)
        def plane(model,l,r,n,f,color,bsp):
            ground.panel(project,model,[(l,0,n),(l,0,f),(r,0,f),(r,0,n)],color,floor=True,with_bsp=bsp)
        plane("ride_deck",-.62,.62,-.68,.64,0xffbb8750,not args.render_only_deck)
        plane("ride_landing",-.75,1.70,.47,1.82,0xff547f75,True)
        wall(project,not args.render_only_wall)
        ground.panel(project,"ride_marker",[(-.17,.03,0),(.17,.03,0),(.13,.49,0),(-.13,.49,0)],0xff4ce3e0)
        for obj,model,x,y,z in (("deck","ride_deck",0,.04,0),("landing","ride_landing",0,0,0),
            ("barrier","ride_wall",.92,0,0),("rider","ride_marker",0,.04,0)):
            ground.edit("add",project,obj,model,"--position",x,y,z)
        shutil.copyfile(HERE/"program/editor_scene.c",project/"program/editor_scene.c")
        shutil.copyfile(GROUND/"program/ground_support.c",project/"program/ground_support.c")
        # Reuse the stock segment helper without declaring the same native
        # symbols twice in the VM's shared script compilation unit.
        segments=(GATE/"program/bsp_segment_step.c").read_text(encoding="ascii")
        helper=segments[segments.index("float WBSegmentAbs("):segments.index("int WBPassageStepClear(")]
        (project/"program/bsp_segment_step.c").write_text(helper,encoding="ascii",newline="\n")
        Project(project).require_editable()
        result=ground.edit("check-scene",project)
        if not result["ok"]:
            raise RuntimeError(result)
        project.rename(dest)
    print(dest)

if __name__=="__main__":
    main()
