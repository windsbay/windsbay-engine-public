"""Author original flat BSP floor panels for the stock native runtime."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace

HERE=Path(__file__).resolve().parent
EDITOR=HERE.parent
sys.path.insert(0,str(EDITOR))
from bake_actor import encode_gm
from project_export import _plain_path
from project_model import MANIFEST, Project, read_json, stage_empty
from resource_index import gm_info


def edit(*args):
    p=subprocess.run([sys.executable,"-B","-X","utf8",str(EDITOR/"editor.py"),*map(str,args)],
                     capture_output=True,encoding="utf-8",timeout=30)
    if p.returncode:
        raise RuntimeError(p.stderr or p.stdout)
    return json.loads(p.stdout)


TRIANGLES=((0,1,2),(0,2,3))
FACES=bytes(index for face in TRIANGLES for i in face for index in (i,0,0))


def panel(project, name, coords, rgba, *, floor=False, with_bsp=False):
    normal=(0,1,0) if floor else (0,0,1)
    points=[(*p,*normal,rgba,float(i in (1,2)),float(i >= 2)) for i,p in enumerate(coords)]
    raw=bytearray(encode_gm(name,points,TRIANGLES))
    if with_bsp:
        # Exact source and collision vertices are shared. One flat leaf
        # only; this procedure does not purport to bake arbitrary BSPs.
        assert floor and all(y == 0 for x,y,z in coords)
        struct.pack_into("<i",raw,4,struct.unpack_from("<i",raw,4)[0] | 2)
        leaf=bytearray(48)
        struct.pack_into("<4fI",leaf,0,0,1,0,0,2 << 24)
        leaf[20:26]=bytes((0,0,0,1,0,0))
        raw.extend(struct.pack("<3i",2,4,2))
        raw.extend(leaf)
        raw.extend(b"".join(struct.pack("<3f",*p) for p in coords))
        raw.extend(FACES)
    target=project/"resource/models"/(name+".gm")
    target.write_bytes(raw)
    gm_info(target)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination",type=Path)
    parser.add_argument("--render-only",action="store_true",help="identical visible planes with no BSP provider (negative control)")
    opt=parser.parse_args()
    if os.name!="nt":
        parser.error("Use the native Windows editor.")
    dest=opt.destination.absolute()
    _plain_path(dest.parent,directory=True)
    if os.path.lexists(dest):
        parser.error("Choose a new directory.")
    with tempfile.TemporaryDirectory(prefix=".floor-support-",dir=dest.parent) as temp:
        project=Path(temp)/"project"
        template=EDITOR/"template"
        manifest,_=read_json(template/MANIFEST)
        stage_empty(SimpleNamespace(root=template,manifest={**manifest,"id":"windsbay-ground-support-reference"}),project,water=False)
        for obj,model,y,start,end,color in (
                ("starting-floor","floor_base",0,-3.0,-0.2,0xff556f80),
                ("low-step","floor_step",.18,-.2,.95,0xffbd9c5e),
                ("landing-floor","floor_landing",-.12,.95,2.1,0xff4b8b65),
                ("high-edge","floor_high",.53,2.1,3.0,0xff9f5d47)):
            coords=[(-1.22,0,start),(-1.22,0,end),(1.22,0,end),(1.22,0,start)]
            panel(project,model,coords,color,floor=True,with_bsp=not opt.render_only)
            edit("add",project,obj,model,"--position",0,y,0)
        panel(project,"floor_traveler",[(-.17,.03,0),(.17,.03,0),(.13,.49,0),(-.13,.49,0)],0xff4ce3e0)
        edit("add",project,"traveler","floor_traveler","--position",0,0,-1.65)
        for n in ("ground_support.c","editor_scene.c"):
            shutil.copyfile(HERE/"program"/n,project/"program"/n)
        Project(project).require_editable()
        result=edit("check-scene",project)
        if not result["ok"]:
            raise RuntimeError(result)
        hashes={x.relative_to(project).as_posix():hashlib.sha256(x.read_bytes()).hexdigest()
                for x in sorted(project.rglob("*")) if x.is_file()}
        project.rename(dest)
    print(json.dumps({"project":str(dest),"renderOnly":opt.render_only,"objects":result["objects"],"sourceFiles":hashes},indent=2))


if __name__=="__main__":
    main()
