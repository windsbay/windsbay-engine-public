"""Create an original layered D3D11 cutout reference without runtime binaries."""
import argparse
import json
import os
from pathlib import Path
import struct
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
from dds_validation import dds_info


def edit(*args):
    p = subprocess.run([sys.executable,"-B","-X","utf8",str(EDITOR/"editor.py"),*map(str,args)],
                       capture_output=True,encoding="utf-8",timeout=30)
    if p.returncode:
        raise RuntimeError(p.stderr or p.stdout)
    return json.loads(p.stdout)


def panel(project, name, width, height, color):
    xy = ((-width / 2, 0), (width / 2, 0), (width / 2, height), (-width / 2, height))
    vertices = [(x,y,0.0,0.0,0.0,1.0,color,float(i in (1,2)),float(i >= 2))
                for i,(x,y) in enumerate(xy)]
    target = project / "resource/models" / (name + ".gm")
    target.write_bytes(encode_gm(name, vertices, [(0,1,2),(0,2,3)]))
    gm_info(target)


def cutout_dds(size):
    # Own simple BC3 blocks: unchanged gold RGB on both halves; alpha
    # endpoints are deliberately 128 and 127 (opposite sides of 0.5).
    header = [0] * 32
    header[0],header[1],header[2],header[3],header[4],header[5] = 0x20534444,124,0x81007,size,size,(size//4)**2*16
    header[19],header[20],header[21],header[27] = 32,4,0x35545844,0x1000
    b = size // 4
    zero_idx = 0
    one_idx = sum(1 << (3*pixel) for pixel in range(16))
    def block(x):
        index = zero_idx if x < b//2 else one_idx
        return bytes((128,127)) + index.to_bytes(6,"little") + struct.pack("<HHI",0xff40,0,0)
    data = struct.pack("<32I",*header) + b"".join(block(x) for _ in range(b) for x in range(b))
    assert dds_info(data)["format"]=="BC3"
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination",type=Path)
    parser.add_argument("--mode",choices=("mask","opaque","backdrop"),default="mask")
    parser.add_argument("--depth-passes",action="store_true")
    parser.add_argument("--quality",choices=("low","high"),default="high")
    opt=parser.parse_args()
    if os.name!="nt":
        parser.error("The native reference is authored on Windows.")
    out=opt.destination.absolute()
    _plain_path(out.parent,directory=True)
    if os.path.lexists(out):
        parser.error("Choose a destination that does not exist.")
    with tempfile.TemporaryDirectory(prefix=".mask50-",dir=out.parent) as temp:
        project=Path(temp)/"project"
        template=EDITOR/"template"
        manifest,_=read_json(template/MANIFEST)
        stage_empty(SimpleNamespace(root=template,manifest={**manifest,"id":"windsbay-cutout-reference"}),project,water=False)
        Project(project).require_editable()
        panel(project,"cutout_back",3.9,2.1,0xff248be5)
        panel(project,"cutout_near",2.5,1.75,0xffffffff)
        panel(project,"cutout_control",.35,1.15,0xff42dc63)
        textures=project/"resource/textures"
        textures.mkdir()
        (textures/"cutout-low.dds").write_bytes(cutout_dds(8))
        (textures/"cutout-high.dds").write_bytes(cutout_dds(16))
        fx="resource/techniques/cutout-reference.fx"
        (project/fx).write_text(
            "technique WindsBayMask50 { pass Surface { ZEnable = true; ZWriteEnable = true; } }\n"
            "technique ReferenceOpaque { pass Surface { ZEnable = true; ZWriteEnable = true; } }\n",
            encoding="ascii",
        )
        if opt.mode!="backdrop":
            edit("add",project,"screen","cutout_near","--position",0,0.20,0)
            technique="WindsBayMask50" if opt.mode=="mask" else "ReferenceOpaque"
            edit("create-material",project,"screen-film","--technique",technique,"--fx",fx,
                 "--low","resource/textures/cutout-low.dds","--high","resource/textures/cutout-high.dds")
            edit("bind",project,"screen","--material","screen-film")
        # Submit the far panel after the near screen. A discarded near pixel must not reserve depth.
        edit("add",project,"backdrop","cutout_back","--position",0,0,-0.65)
        edit("add",project,"control","cutout_control","--position",1.56,0,.25)
        edit("configure-start-camera",project,"--position",0,2.8,6,"--yaw",180,"--pitch",25,"--distance",6)
        edit("configure-lighting",project,"day",*(("--sun-shadows","--contact-shadows") if opt.depth_passes else ()))
        edit("texture-quality",project,opt.quality)
        result=edit("check-scene",project)
        if not result["ok"]:
            raise RuntimeError(result)
        project.rename(out)
    print(json.dumps({"project":str(out),"mode":opt.mode,"depthPasses":opt.depth_passes,"quality":opt.quality}))


if __name__=="__main__":
    main()
