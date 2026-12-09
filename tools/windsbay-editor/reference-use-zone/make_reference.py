"""Create an original operated gate and shutter using only the stock editor."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
EDITOR = HERE.parent
sys.path.insert(0,str(EDITOR))
from bake_actor import encode_gm
from project_export import _plain_path
from project_model import MANIFEST, Project, read_json, stage_empty
from resource_index import gm_info


def edit(*args):
    result = subprocess.run([sys.executable,"-B","-X","utf8",str(EDITOR/"editor.py"),*map(str,args)],
                            capture_output=True,encoding="utf-8",timeout=30)
    if result.returncode:
        raise RuntimeError(result.stderr or result.stdout)
    return json.loads(result.stdout)


def panel(project, name, width, height, color):
    xy = ((-width / 2, 0), (width / 2, 0), (width / 2, height), (-width / 2, height))
    data = [(x,y,0.0,0.0,0.0,1.0,color,float(i in (1,2)),float(i >= 2))
            for i,(x,y) in enumerate(xy)]
    target = project / "resource/models" / (name + ".gm")
    target.write_bytes(encode_gm(name,data,[(0,1,2),(0,2,3)]))
    gm_info(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination",type=Path)
    opt = parser.parse_args()
    target = opt.destination.absolute()
    if os.name!="nt":
        parser.error("Use the existing Windows editor.")
    _plain_path(target.parent,directory=True)
    if os.path.lexists(target):
        parser.error("Choose a new directory.")
    with tempfile.TemporaryDirectory(prefix=".use-zone-",dir=target.parent) as temp:
        project = Path(temp)/"project"
        template = EDITOR/"template"
        manifest,_ = read_json(template/MANIFEST)
        stage_empty(SimpleNamespace(root=template,manifest={**manifest,"id":"windsbay-use-zone-reference"}),
                    project,water=False)
        Project(project).require_editable()
        panel(project,"use_gate",1.3,1.85,0xffd69a4c)
        panel(project,"use_shutter",0.9,1.45,0xff56b1ed)
        panel(project,"use_marker",0.24,0.45,0xff54d68a)
        edit("add",project,"gate","use_gate","--position",0,0,0)
        edit("add",project,"shutter","use_shutter","--position",2.5,0,0)
        edit("add",project,"watch","use_marker","--position",-1.7,0,-0.1)
        edit("configure-start-camera",project,"--position",0,2.8,6,"--yaw",180,"--pitch",25,"--distance",6)
        for name,x,open_x in (("gate",0,1.35),("shutter",2.5,3.8)):
            zone = name+"-control"
            edit("configure-trigger",project,zone,"--cue",zone,
                 "--min",x-0.45,0.0,-0.65,"--max",x+0.45,1.1,0.65,"--use-toggle")
            for phase,dest in (("enter",open_x),("exit",x)):
                edit("configure-scene-action",project,zone,phase,name,"--position",dest,0,0,
                     "--yaw",0,"--scale",1,"--seconds",0.22)
        edit("configure-trigger",project,"watch-zone","--cue","watch-zone",
             "--min",-2.15,0,-0.8,"--max",-1.3,1.1,0.45)
        edit("configure-scene-action",project,"watch-zone","enter","watch","--position",-1.7,0.4,-0.1,
             "--yaw",0,"--scale",1,"--seconds",0.22)
        result = edit("check-scene",project)
        if not result["ok"]:
            raise RuntimeError(result)
        project.rename(target)
    print(json.dumps({"project":str(target),"objects":result["objects"],"usesExtensions":False}))


if __name__=="__main__":
    main()
