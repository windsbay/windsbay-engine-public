"""Create original wall/floor GM geometry with one native planar BSP leaf."""
import hashlib
import re
import struct

from bake_actor import encode_gm
from project_export import _plain_path
from project_model import ProjectError, locked_project, replace_bytes

_NAME = re.compile(r"[a-z][a-z0-9_-]{0,47}")
_RESERVED = re.compile(r"con|prn|aux|nul|com[0-9]|lpt[0-9]", re.I)
_FACES = ((0,1,2),(0,2,3))
_NORMALS = {"wall":(0,0,1),"floor":(0,1,0)}


def panel_bytes(name, plane, width, length):
    if (type(name) is not str or not _NAME.fullmatch(name) or _RESERVED.fullmatch(name)):
        raise ProjectError("Use a new lowercase GM ID of 1-48 letters, digits, hyphens or underscores.")
    if type(plane) is not str or plane not in _NORMALS:
        raise ProjectError("Choose wall or floor.")
    if any(type(n) not in (int,float) or not .1 <= n <= 50 for n in (width,length)):
        raise ProjectError("Panel width and length must each be 0.1-50 engine units.")
    half = width/2
    if plane == "wall":
        points = ((-half,0,0),(half,0,0),(half,length,0),(-half,length,0))
        color = 0xffd58d26
    else:
        depth = length/2
        points = ((-half,0,-depth),(-half,0,depth),(half,0,depth),(half,0,-depth))
        color = 0xff435866
    normal = _NORMALS[plane]
    verts = [(*point,*normal,color,*uv) for point,uv in zip(points,((0,0),(1,0),(1,1),(0,1)),strict=True)]
    raw = bytearray(encode_gm(name,verts,_FACES))
    # Exact stock reference packing: FLAGS_BSP_PRESENT, two 24-byte node
    # storage units for a single leaf, two packed 24-bit face references.
    struct.pack_into("<i",raw,4,struct.unpack_from("<i",raw,4)[0] | 2)
    root = struct.pack("<4fI",*normal,0,2 << 24) + bytes((0,0,0,1,0,0)) + bytes(22)
    raw.extend(struct.pack("<3i",2,len(points),len(_FACES)))
    raw.extend(root)
    raw.extend(b"".join(struct.pack("<3f",*p) for p in points))
    raw.extend(b"".join(i.to_bytes(3,"little") for tri in _FACES for i in tri))
    return bytes(raw)


def create_bsp_panel(project, name, plane, width, length):
    project.require_editable()
    data = panel_bytes(name,plane,width,length)
    relative = f"resource/models/{name}.gm"
    target = project.root/relative
    _plain_path(target.parent,directory=True)
    with locked_project(project.root):
        _plain_path(target.parent,directory=True)
        if any(entry.name.casefold() == target.name.casefold() for entry in target.parent.iterdir()):
            raise ProjectError(f"Model already exists; refusing to replace {relative}.")
        replace_bytes(target,data,exclusive=True)
    return dict(model=name, resource=relative, plane=plane, width=width, length=length,
                triangles=2, bspFaces=2, sha256=hashlib.sha256(data).hexdigest())

