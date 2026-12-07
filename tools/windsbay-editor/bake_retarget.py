"""Bake an original editor retarget into a NEW portable, single-buffer GLB."""
import argparse
import copy
import json
import math
from pathlib import Path
import struct
import sys

from clip_preview import GltfPreview
from clip_retarget import RetargetedClip
from project_model import ProjectError, read_json


def glb_payload(document,binary):
    encoded=json.dumps(document,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")
    encoded+=b" "*(-len(encoded)%4)
    binary=bytes(binary)+bytes(-len(binary)%4)
    return (struct.pack("<4sII",b"glTF",2,28+len(encoded)+len(binary)) +
            struct.pack("<I4s",len(encoded),b"JSON")+encoded+
            struct.pack("<I4s",len(binary),b"BIN\0")+binary)


def bake_clip(source,target,clip,path,mapping=None,motion_scale=1.0,rate=30):
    # Match the existing skinned editor exporter: one skin on each rig.
    if len(source.skins)!=1 or len(target.skins)!=1:
        raise ProjectError("Retarget baking requires one skin per GLB")
    view=RetargetedClip(source,clip,target,names=mapping,motion_scale=motion_scale)
    tracks=[(view.links[ch.node][0],ch.attribute,ch.interpolation) for ch in view.clip.channels]
    return bake_samples(target,path,view.duration,view.name+" (WindsBay retarget)",tracks,view.transforms,rate)


def bake_samples(target,path,duration,name,tracks,sample,rate):
    """Persist sampled target-local TRS using the same GLB path for masks and retargets."""
    if (path.suffix.lower()!=".glb" or path.exists() or type(rate) is not int or not 1<=rate<=60):
        raise ProjectError("Choose a new .glb path and a sample rate from 1 to 60")
    if len(target.buffers)!=1 or any("uri" in entry for kind in ("buffers","images")
                                     for entry in target.document.get(kind,[]) if
                                     not str(entry.get("uri","")).startswith("data:")):
        raise ProjectError("Target GLB must embed buffer and image data")
    if not math.isfinite(duration) or not 0<duration<=11.95:
        raise ProjectError("Animation baking needs a nonempty clip of at most 11.95 seconds")
    frames=math.ceil(duration*rate)+1
    times=[i*duration/(frames-1) for i in range(frames)]
    samples=[sample(time) for time in times]
    document=copy.deepcopy(target.document)
    data=bytearray(target.buffers[0])

    def append(rows,accessor_format,bounds=False):
        data.extend(bytes(-len(data)%4))
        start=len(data)
        fmt=struct.Struct("<"+"f"*len(rows[0]))
        for row in rows:
            data.extend(fmt.pack(*row))
        views=document.setdefault("bufferViews",[])
        views.append(dict(buffer=0,byteOffset=start,byteLength=len(data)-start))
        attrs=document.setdefault("accessors",[])
        attr=dict(bufferView=len(views)-1,componentType=5126,count=len(rows),type=accessor_format)
        if bounds:
            attr["min"]=list(fmt.unpack(fmt.pack(*rows[0])))
            attr["max"]=list(fmt.unpack(fmt.pack(*rows[-1])))
            if not attr["min"][0]<attr["max"][0]:
                raise ProjectError("Retarget timeline precision is too low")
        attrs.append(attr)
        return len(attrs)-1

    timeline=append([(time,) for time in times],"SCALAR",True)
    channels=[]
    samplers=[]
    for joint,attribute,interpolation in tracks:
        keys=[sample[(joint,attribute)] for sample in samples]
        # Exporters can negate equivalent quaternions. Use consistent signs
        # through dense LINEAR keys so interoperable players take the short arc.
        if attribute=="rotation":
            for i in range(1,len(keys)):
                if sum(x*y for x,y in zip(keys[i-1],keys[i],strict=True))<0:
                    keys[i]=tuple(-x for x in keys[i])
        output=append(keys,"VEC4" if attribute=="rotation" else "VEC3")
        channels.append(dict(sampler=len(samplers),target=dict(node=joint,path=attribute)))
        samplers.append(dict(input=timeline,output=output,
                             interpolation="STEP" if interpolation=="STEP" else "LINEAR"))
    animations=document.setdefault("animations",[])
    index=len(animations)
    animations.append(dict(name=name,channels=channels,samplers=samplers))
    document["buffers"]=[dict(byteLength=len(data))]
    with path.open("xb") as file:
        file.write(glb_payload(document,data))
    return dict(animation=index,frames=frames,channels=len(channels),duration=duration)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source",type=Path)
    cli.add_argument("target",type=Path)
    cli.add_argument("output",type=Path)
    cli.add_argument("--clip",type=int,default=0)
    cli.add_argument("--map",type=Path,help="JSON object mapping source joint names to target joint names")
    cli.add_argument("--motion-scale",type=float,default=1.0)
    cli.add_argument("--rate",type=int,default=30)
    a=cli.parse_args()
    try:
        names=read_json(a.map)[0] if a.map else None
        print(json.dumps(bake_clip(GltfPreview(a.source),GltfPreview(a.target),a.clip,
                                   a.output,names,a.motion_scale,a.rate)))
    except (OSError,ValueError,TypeError,OverflowError,struct.error) as error:
        sys.exit(f"Retarget GLB not saved: {error}")
