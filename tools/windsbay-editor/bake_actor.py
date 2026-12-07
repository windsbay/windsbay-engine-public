"""WB-RM-1602: bake original skinned GLB poses and a rigid socket prop to runtime GM."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import sys

from clip_preview import GltfPreview, lookup
from clip_retarget import Skeleton
from project_model import ProjectError, json_bytes


def transform(matrix,v,point):
    return tuple(sum(matrix[i+j]*v[j] for j in range(3))+(matrix[i+3] if point else 0)
                 for i in (0,4,8))


def normal(v):
    size=math.hypot(*v)
    if size<=1e-8:
        raise ProjectError("Skinned normal collapsed")
    return tuple(x/size for x in v)


def color(preview,prim):
    row=lookup(preview.document["materials"],prim["material"])
    rgb=row.get("pbrMetallicRoughness",{}).get("baseColorFactor",[1,1,1,1])
    if len(rgb)!=4 or rgb[3]!=1 or any(type(c) not in (int,float) or not 0<=c<=1 for c in rgb):
        raise ProjectError("Runtime pose baker requires opaque base color")
    def channel(x):
        return round(255*(12.92*x if x<=.0031308 else 1.055*x**(1/2.4)-.055))
    r,g,b=map(channel,rgb[:3])
    return 0xff000000|(r<<16)|(g<<8)|b


def mesh_rows(preview,node):
    mesh=lookup(preview.document["meshes"],node["mesh"])
    for prim in mesh["primitives"]:
        if prim.get("mode",4)!=4:
            raise ProjectError("Runtime pose baker needs triangles")
        a=prim["attributes"]
        p,n,uv=(preview.accessor(a[tag],width) for tag,width in
                (("POSITION",3),("NORMAL",3),("TEXCOORD_0",2)))
        flat=[i for i, in preview.mesh_accessor(prim["indices"],1,{5121,5123,5125})] \
             if "indices" in prim else list(range(len(p)))
        if not flat or len(flat)%3 or max(flat)>=len(p):
            raise ProjectError("Invalid pose mesh indices")
        indices=list(zip(flat[::3],flat[1::3],flat[2::3],strict=True))
        fill=color(preview,prim)
        if "skin" in node:
            js=preview.mesh_accessor(a["JOINTS_0"],4,{5121,5123})
            ws=preview.accessor(a["WEIGHTS_0"],4)
        else:
            js,ws=[()]*len(p),[()]*len(p)
        yield list(zip(p,n,uv,js,ws,strict=True)),indices,fill


def skin(rows,matrices):
    for p,n,uv,ids,weights in rows:
        if max(ids)>=len(matrices) or min(weights)<0 or not sum(weights)>1e-8:
            raise ProjectError("Invalid runtime pose weight")
        factors=[(matrices[i],w/sum(weights)) for i,w in zip(ids,weights,strict=True) if w>0]

        def blend(values,point):
            return tuple(sum(axis*f for axis,f in terms)
                         for terms in zip(*[tuple((x,f) for x in transform(mat,values,point))
                                            for mat,f in factors],strict=True))
        yield blend(p,True),normal(blend(n,False)),uv


def encode_gm(name,vertices,triangles):
    # Stable original static GM with vertex colors; no texture dependency.
    group,model,mat=b"windsbay",name.encode("ascii"),b"actor_colors"
    names=b"\0".join((group,model,mat))+b"\0"
    offsets=(0,len(group)+1,len(group)+len(model)+2)
    lo,hi=tuple(zip(*((min(axis),max(axis)) for axis in zip(*(v[:3] for v in vertices))),strict=True))
    size=tuple(b-a for a,b in zip(lo,hi,strict=True))
    center=tuple((a+b)*.5 for a,b in zip(lo,hi,strict=True))
    bound=(*size,*center,math.hypot(*size)*.5)
    header=struct.pack("<11i7f",825110581,0,len(names),3,0,1,0,0,1,len(triangles),1,*bound)
    slot=struct.pack("<2i4f8i",0,offsets[-1],1,0,1,0,*([0]*4),*([-1]*4))
    obj=struct.pack("<3i4f19i",0,offsets[1],1,*bound[3:],0,len(triangles),0,len(vertices),0,0,*([0]*13))
    faces=b"".join(struct.pack("<3H",*face) for face in triangles)
    data=b"".join(struct.pack("<6fI2f",*vertex) for vertex in vertices)
    return header+names+struct.pack("<3i",*offsets)+slot+obj+faces+struct.pack("<2i",0,len(data))+data


def bake_actor(rig,animation,out,prefix,frames=8,prop=None,joint=None,offset=(0,0,0)):
    if (out.exists() or type(frames) is not int or not 2<=frames<=16 or
            not re.fullmatch(r"[a-z][a-z0-9_]{0,40}",prefix)):
        raise ProjectError("Choose a new folder, ASCII model prefix, and from 2 to 16 frames")
    if len(offset)!=3 or any(not math.isfinite(x) or abs(x)>2 for x in offset):
        raise ProjectError("Invalid equipment offset")
    clip=lookup(rig.clips,animation)
    if not 0<clip.duration<=8:
        raise ProjectError("Invalid actor clip duration")
    fps=round(frames/clip.duration)
    if not 1<=fps<=24:
        raise ProjectError("Actor clip must produce between 1 and 24 poses per second")
    meshes=[node for node in rig.nodes if "mesh" in node and "skin" in node]
    if len(meshes)!=1 or len(rig.skins)!=1 or meshes[0]["skin"]!=0:
        raise ProjectError("Runtime bake needs one skinned mesh and one skin")
    mesh=list(mesh_rows(rig,meshes[0]))
    equipment=[]
    joint_index=None
    if prop:
        joint_index=Skeleton(rig,0).by_name.get(joint)
        nodes=[node for node in prop.nodes if "mesh" in node]
        if joint_index is None or len(nodes)!=1 or prop.skins or prop.clips:
            raise ProjectError("Equipment needs a static GLB and a named joint")
        node=nodes[0]
        if set(node)&{"matrix","translation","rotation","scale","children"} or prop.parents[prop.nodes.index(node)]!=-1:
            raise ProjectError("Apply equipment node transforms before exporting GLB")
        equipment=list(mesh_rows(prop,node))
    elif joint:
        raise ProjectError("Equipment joint needs a static model")

    emitted=[]
    for frame in range(frames):
        pose=rig.sample(animation,frame*clip.duration/frames)
        points,faces=[],[]

        def add(batch,index,fill):
            base=len(points)
            for (x,y,z),(nx,ny,nz),uv in batch:
                points.append((-x,y,z,-nx,ny,nz,fill,*uv))
            # Match WindsBay static importer, including reflected X/winding.
            faces.extend((base+a,base+c,base+b) for a,b,c in index)

        for rows,index,fill in mesh:
            add(skin(rows,pose.skin_matrices[0]),index,fill)
        prop_record=None
        if joint_index is not None:
            j=pose.node_matrices[joint_index]
            pos=transform(j,offset,True)
            prop_record=[-pos[0],pos[1],pos[2]]
            for rows,index,fill in equipment:
                placed=((transform(j,tuple(a+b for a,b in zip(p,offset,strict=True)),True),
                         normal(transform(j,n,False)),uv) for p,n,uv,_,_ in rows)
                add(placed,index,fill)
        if not points or len(points)>65535 or not faces:
            raise ProjectError("Runtime pose exceeds GM vertex limit")
        name=f"{prefix}_{frame:02d}"
        data=encode_gm(name,points,faces)
        emitted.append((name,data,dict(model=name,sha256=hashlib.sha256(data).hexdigest(),
                                      socketOriginMeters=prop_record,triangles=len(faces))))
    out.mkdir()
    for name,data,_ in emitted:
        (out/f"{name}.gm").write_bytes(data)
    result=dict(fps=fps,frames=[row for _,_,row in emitted],equipmentJoint=joint)
    (out/"pose-manifest.json").write_bytes(json_bytes(result))
    return result


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("rig",type=Path)
    cli.add_argument("output",type=Path)
    cli.add_argument("--animation",type=int,required=True)
    cli.add_argument("--prefix",required=True)
    cli.add_argument("--frames",type=int,default=8)
    cli.add_argument("--equipment",type=Path)
    cli.add_argument("--joint")
    cli.add_argument("--offset",type=float,nargs=3,default=(0,0,0))
    a=cli.parse_args()
    try:
        prop=GltfPreview(a.equipment) if a.equipment else None
        print(json.dumps(bake_actor(GltfPreview(a.rig),a.animation,a.output,a.prefix,a.frames,prop,a.joint,a.offset)))
    except (OSError,ValueError,TypeError,OverflowError,struct.error) as error:
        sys.exit(f"Runtime NPC bake failed: {error}")
