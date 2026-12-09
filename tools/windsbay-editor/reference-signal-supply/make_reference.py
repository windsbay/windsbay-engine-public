"""Create Signal Supply from the stock empty WindsBay editor. No network or runtime binaries."""
from pathlib import Path
import argparse
import hashlib
import json
import math
import os
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import wave

HERE = Path(__file__).resolve().parent
EDITOR = HERE.parent
sys.path.insert(0,str(EDITOR))
from bake_actor import encode_gm
from project_export import _plain_path
from project_model import MANIFEST, Project, json_bytes, read_json, stage_empty
from resource_index import gm_info

IDENTITY = "windsbay-signal-supply-reference"
MATERIAL_FX = b"""technique ReferencePaint
{
    pass Surface
    {
        ZEnable = true;
        ZWriteEnable = true;
        CullMode = none;
        Lighting = false;
        AlphaBlendEnable = false;
        AlphaTestEnable = false;
        ColorOp[0] = SelectArg1;
        ColorArg1[0] = texture;
        ColorOp[1] = disable;
    }
}
"""


def call(command,*args):
    # Use the same public editor entry as an author rehearsing these steps.
    p=subprocess.run([sys.executable,"-B","-X","utf8",str(EDITOR/"editor.py"),command,*map(str,args)],
                     capture_output=True,encoding="utf8",timeout=45)
    if p.returncode:
        raise RuntimeError(f"Editor {command}: {p.stderr.strip() or p.stdout.strip()}")
    return json.loads(p.stdout)


def panel(root, name, width, height, tilt, rgba):
    # Original procedural two-sided panel; independently authored geometry.
    vertices=[]
    for x,y,u,v in ((-width/2,0,0,1),(width/2,0,1,1),(width/2,height,1,0),(-width/2,height,0,0)):
        vertices.append((x*math.cos(tilt)-y*math.sin(tilt),x*math.sin(tilt)+y*math.cos(tilt),0,
                         0,0,1,rgba,u,v))
    path=root/"resource/models"/f"{name}.gm"
    path.write_bytes(encode_gm(name,vertices,[(0,1,2),(0,2,3)]))
    gm_info(path)
    return name


def dds(n, color):
    h=[0]*32
    h[0],h[1],h[2],h[3],h[4],h[5]=0x20534444,124,0x81007,n,n,(n//4)**2*8
    h[19],h[20],h[21],h[27]=32,4,struct.unpack("<I",b"DXT1")[0],0x1000
    return struct.pack("<32I",*h)+struct.pack("<HHI",color,0,0)*(n//4)**2


def short_tone(path):
    rate=22050
    size=4410
    with wave.open(str(path),"wb") as stream:
        stream.setparams((1,2,rate,size,"NONE","not compressed"))
        stream.writeframes(b"".join(struct.pack("<h",round(math.sin(i*2*math.pi*660/rate)*1000*
             min(1,i/440,(size-i-1)/440))) for i in range(size)))


def assets(project):
    root=project/"resource"
    for folder in ("textures","animations","sounds"):
        (root/folder).mkdir()
    path="resource/techniques/reference_paint.fx"
    (project/path).write_bytes(MATERIAL_FX)
    low="resource/textures/reference_low.dds"
    high="resource/textures/reference_high.dds"
    (project/low).write_bytes(dds(4,0xe4a0))
    (project/high).write_bytes(dds(8,0xe4a0))
    sound="resource/sounds/reference_confirm.wav"
    short_tone(project/sound)
    panel(project,"reference_supply",.85,1.15,0,0xffffffff)
    panel(project,"reference_terminal",.8,1.38,0,0xff4d99ba)
    panel(project,"reference_gate",1.15,.85,0,0xff786249)
    for state,colors in (("hold",(0xffb53a25,0xffcc5935)),("live",(0xff4eb65f,0xff71d39a))):
        frames=[panel(project,f"reference_{state}_{i}",.36,.82,.12*i,color) for i,color in enumerate(colors)]
        (root/"animations"/f"reference_{state}.clip.json").write_bytes(json_bytes(dict(schemaVersion=1,
            id=f"reference_{state}",fps=3,frames=frames,events=[dict(frame=0,id=f"signal-{state}")])))
    return path,low,high,sound


def author(project):
    path,low,high,sound=assets(project)
    for name,model,x,y,z in (("supply","reference_supply",0,0,0),("terminal","reference_terminal",-2.4,0,0),
                            ("gate","reference_gate",-1.2,0,-1.95),("beacon","reference_hold_0",-1.25,1.1,-2.15)):
        call("add",project,name,model,"--position",x,y,z)
    call("create-material",project,"reference-paint","--fx",path,"--technique","ReferencePaint",
         "--low",low,"--high",high)
    call("bind",project,"supply","--material","reference-paint")
    call("bind",project,"beacon","--clip","reference_hold")
    for name,x in (("confirmation",10),("report-filed",20)):
        call("configure-trigger",project,name,"--cue",name,"--min",x-.4,-.4,-.4,"--max",x+.4,.4,.4)
    for edge,x,z,yaw in (("enter",-1.2,-2.85,65),("exit",-1.2,-1.95,0)):
        condition = ("--requires-flag","supply-reported") if edge == "enter" else ()
        call("configure-scene-action",project,"report-filed",edge,"gate","--position",x,0,z,
             "--yaw",yaw,"--scale",1,"--seconds",.24,*condition)
    call("configure-clip-transition",project,"beacon","report-filed","reference_live")
    call("configure-scene-audio",project,"confirmation","enter","--wav",sound,"--gain",.2)
    call("configure-start-camera",project,"--position",0,2.8,6,"--yaw",180,"--pitch",25,"--distance",6)
    call("configure-lighting",project,"day")
    call("install-extension",project,HERE/"extension")
    return call("check-scene",project)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination",type=Path,help="New Windows authoring directory")
    args=parser.parse_args()
    if os.name!="nt":
        parser.error("The stock native recipe currently targets Windows.")
    dest=args.destination.absolute()
    _plain_path(dest.parent,directory=True)
    if os.path.lexists(dest):
        parser.error("Choose a destination that does not exist.")
    with tempfile.TemporaryDirectory(prefix=".signal-supply-",dir=dest.parent) as temporary:
        project=Path(temporary)/"project"
        # Public source omits the optional binary quay sample. Use the same
        # empty-skeleton whitelist as the stock editor, with no sample assets.
        template=EDITOR/"template"
        manifest,_=read_json(template/MANIFEST)
        stage_empty(SimpleNamespace(root=template,manifest={**manifest,"id":IDENTITY}),project,water=False)
        Project(project).require_editable()
        inspection=author(project)
        if not inspection["ok"]:
            raise RuntimeError("The authored reference did not pass the native editor preflight.")
        hashes={path.relative_to(project).as_posix():hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(project.rglob("*")) if path.is_file()}
        project.rename(dest) # Windows atomically refuses a newly occupied destination.
        print(json.dumps({"id":IDENTITY,"path":str(dest),"sourceFiles":hashes,"objects":inspection["objects"]},indent=2))


if __name__=="__main__":
    main()
