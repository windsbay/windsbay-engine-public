"""Read stored placement BSP metadata; do not infer native entity ownership."""
import math
import os
import struct

from project_export import _plain_path
from project_model import ProjectError
from resource_index import GM_HEADER

_BSP_FLAG = 2
_MAX_FILE = 64 * 1024 * 1024
_NODE_BYTES = 24


def _read(stream, n):
    raw = stream.read(n)
    if len(raw) != n:
        raise ProjectError("Truncated GM data while locating BSP.")
    return raw


def _u24(raw):
    return int.from_bytes(raw, "little")


def _dot(a, b):
    return sum(x*y for x,y in zip(a,b,strict=True))


def _cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def gm_declares_bsp(path):
    """Return the native GM BSP flag even if its declared payload is unusable."""
    _plain_path(path)
    with path.open("rb") as stream:
        version, flags = GM_HEADER.unpack(_read(stream, GM_HEADER.size))[:2]
    if version != 825110581:
        raise ProjectError("Cannot determine the BSP flag for this GM version.")
    return bool(flags & _BSP_FLAG)


def inspect_gm_bsp(path):
    _plain_path(path)
    with path.open("rb") as stream:
        limit = os.fstat(stream.fileno()).st_size
        if limit > _MAX_FILE:
            return dict(status="unsupported", reason="GM exceeds the 64 MiB inspection limit.")
        version,flags,strings,names,textures,materials,lights,labels,objects,triangles,buffers = \
            GM_HEADER.unpack(_read(stream,GM_HEADER.size))[:11]
        if version != 825110581:
            return dict(status="unsupported", reason="Unrecognized GM version.")
        if min(strings,names,textures,materials,lights,labels,objects,triangles,buffers) < 0:
            raise ProjectError("Negative GM table count while locating BSP.")
        if buffers > 4096:
            return dict(status="unsupported", reason="GM exceeds the vertex-buffer inspection limit.")
        # RDF packed struct widths, in the order read by geom_static.cpp.
        buffer_table = (GM_HEADER.size+strings+4*(names+textures)+56*materials+
                        80*lights+108*labels+104*objects+6*triangles)
        vertex_end = buffer_table+8*buffers
        if vertex_end > limit:
            raise ProjectError("GM render tables exceed file size before BSP.")
        stream.seek(buffer_table)
        for _ in range(buffers):
            kind,size = struct.unpack("<2i",_read(stream,8))
            if kind < 0 or size < 0:
                raise ProjectError("Negative GM vertex-buffer type or size.")
            vertex_end += size
        if vertex_end > limit:
            raise ProjectError("GM vertex payload exceeds file size before BSP.")
        if not flags & _BSP_FLAG:
            return dict(status="no-bsp")
        stream.seek(vertex_end)
        slots,vertices,faces = struct.unpack("<3i",_read(stream,12))
        if min(slots,vertices,faces) <= 0:
            raise ProjectError("BSP flag is set but its node, vertex or face table is empty.")
        node_bytes = slots*_NODE_BYTES
        bsp_end = vertex_end+12+node_bytes+12*vertices+9*faces
        if bsp_end > limit:
            raise ProjectError("BSP tables extend beyond the end of the GM.")
        nx,ny,nz,pd,bits = struct.unpack("<4fI",_read(stream,20))
        root_faces = (bits >> 24) & 15
        # The approved native references store a coplanar root face list,
        # padded to node-sized units (not multiple traversal nodes).
        if (bits & ~(15 << 24) or not root_faces or vertices > 64 or faces > 15 or
                bsp_end != limit):
            return dict(status="unsupported", reason="Outside the stock coplanar root-leaf profile.")
        storage = 20+3*root_faces
        if storage > node_bytes:
            raise ProjectError("Packed BSP root face references run beyond the node table.")
        if (storage+_NODE_BYTES-1)//_NODE_BYTES != slots:
            return dict(status="unsupported", reason="Unexpected BSP node storage for a single leaf.")
        if root_faces != faces:
            return dict(status="unsupported", reason="Root does not reference the complete BSP face table.")
        normal = nx,ny,nz
        if not all(map(math.isfinite,(*normal,pd))) or not math.isclose(math.hypot(*normal),1.,abs_tol=1e-4):
            raise ProjectError("BSP leaf has a non-finite or non-unit plane.")
        indices = [_u24(_read(stream,3)) for _ in range(root_faces)]
        if set(indices) != set(range(faces)):
            raise ProjectError("BSP root face list contains invalid or repeated indices.")
        stream.seek(vertex_end+12+node_bytes)
        points = [struct.unpack("<3f",_read(stream,12)) for _ in range(vertices)]
        for p in points:
            distance = _dot(p,normal)
            if (not all(map(math.isfinite,p)) or
                    abs(distance-pd) > 1e-4*max(1.,abs(pd),sum(abs(x*y) for x,y in zip(p,normal,strict=True)))):
                raise ProjectError("BSP leaf contains a non-finite or off-plane vertex.")
        for _ in range(faces):
            tri = [_u24(_read(stream,3)) for _ in range(3)]
            if max(tri) >= vertices or len(set(tri)) != 3:
                raise ProjectError("BSP face references missing or repeated vertices.")
            a,b,c = (points[i] for i in tri)
            ab = tuple(v-u for u,v in zip(a,b,strict=True))
            ac = tuple(v-u for u,v in zip(a,c,strict=True))
            if not any(_cross(ab,ac)):
                raise ProjectError("BSP face is degenerate.")
        return dict(status="verified-planar-leaf", bspVertices=vertices, bspFaces=faces)


def inspect_scene_bsp(project, required):
    project.require_editable()
    by_id = {item.id:item for item in project.objects}
    if set(required) - by_id.keys() or len(set(required)) != len(required):
        raise ProjectError("Use distinct exact saved placement IDs with --require.")
    models = {}
    placements = []
    for item in project.objects:
        relative = f"resource/models/{item.model}.gm"
        if relative not in models:
            try:
                models[relative] = inspect_gm_bsp(project.root/relative)
            except FileNotFoundError:
                models[relative] = dict(status="missing", reason="Saved placement model does not exist.")
            except (OSError,ValueError) as error:
                models[relative] = dict(status="corrupt", reason=str(error))
        placements.append(dict(object=item.id, model=relative, clip=item.clip,
                               required=item.id in required, **models[relative]))
    ok = not any(row["status"] in {"corrupt","missing"} or
                 row["required"] and (row["status"] != "verified-planar-leaf" or row["clip"] is not None)
                 for row in placements)
    return dict(ok=ok, exitCode=0 if ok else 1, scope="saved-base-GM-only",
                runtimeOwnershipVerified=False, placements=placements)


def require_planar_bsp_preview(project, required):
    """Check a scoped saved stock static placement against the precise staged GM."""
    from hashlib import file_digest
    from scene_lod import read_lod

    project.require_editable()
    by_id = {item.id: item for item in project.objects}
    if not required or len(set(required)) != len(required) or set(required) - by_id.keys():
        raise ProjectError("Preview --require-bsp needs distinct exact saved placement IDs.")
    lod = read_lod(project.root, project.objects)
    report = []
    models = {}
    for ident in required:
        item = by_id[ident]
        if item.clip or item.material or (lod and lod[0]["object"] == ident):
            raise ProjectError(f"BSP preview {ident} requires the exact unbound static base model, not a clip, material or LOD.")
        relative = f"resource/models/{item.model}.gm"
        if relative not in models:
            path = project.root / relative
            try:
                size = _plain_path(path).st_size
                if size > _MAX_FILE:
                    raise ProjectError("GM exceeds the supported inspection size.")
                def hash_file():
                    with path.open("rb") as stream:
                        return file_digest(stream, "sha256").hexdigest()
                before = hash_file()
                info = inspect_gm_bsp(path)
                if info["status"] != "verified-planar-leaf":
                    raise ProjectError(f"{info['status']}: {info.get('reason', 'no stock planar collision')}")
                if hash_file() != before:
                    raise ProjectError("GM changed while checking the collision provider.")
            except (OSError, ValueError) as error:
                raise ProjectError(f"BSP preview {ident} ({relative}): {error}") from error
            models[relative] = dict(model=relative, sha256=before, **info)
        report.append(dict(object=ident, **models[relative]))
    return report
