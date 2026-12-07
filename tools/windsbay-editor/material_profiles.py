"""WB-RM-1603: opt-in authored DDS variants on isolated GM export aliases."""
import hashlib
from pathlib import Path
import re
import struct

from project_model import ProjectError, check_version, read_json, require_plain, validate_resource

HEADER=struct.Struct("<11i7f")
JPEGLESS=re.compile(r"resource/textures/[a-zA-Z0-9_-]{1,48}\.dds")


def material_diffuse(data):
    # WB-RM-1901: the native preview, catalog and classic export share this version gate.
    # Reject future descriptors before reading v1-specific optional fields or loading textures.
    check_version(data, "schemaVersion")
    if "diffuse" not in data:
        return None
    result=data["diffuse"]
    if not isinstance(result,dict) or set(result)!={"low","high"}:
        raise ProjectError("Diffuse preset needs both low and high DDS")
    output={key:validate_resource(path) for key,path in result.items()}
    if not all(JPEGLESS.fullmatch(path) for path in output.values()) or output["low"]==output["high"]:
        raise ProjectError("Use two distinct DDS files directly in resource/textures")
    return output


def texture_quality(root):
    path=root/"engine.ini"
    require_plain(path)
    lines=path.read_text(encoding="utf-8-sig").splitlines()
    values=[]
    for line in lines:
        if line.lstrip().startswith("["):
            break
        match=re.fullmatch(r"\s*texture_quality\s*=\s*(\w+)\s*(?:;.*)?",line,re.I)
        if match:
            values.append(match[1].lower())
        elif re.match(r"\s*texture_quality\s*=",line,re.I):
            raise ProjectError("Texture quality must be low or high")
    if len(values)>1 or any(v not in {"low","high"} for v in values):
        raise ProjectError("Specify texture_quality=low or high once before INI sections")
    return values[0] if values else "high"


def set_texture_quality(project, chosen):
    from project_model import locked_project, replace_bytes

    project.require_editable()
    if chosen not in {"low","high"}:
        raise ProjectError("Texture quality must be low or high")
    path=project.root/"engine.ini"
    with locked_project(project.root):
        texture_quality(project.root)  # Reject ambiguous profiles, never silently resolve them.
        data=path.read_bytes()
        encoding="utf-8-sig" if data.startswith(b"\xef\xbb\xbf") else "utf-8"
        text=data.decode(encoding)
        separator="\r\n" if "\r\n" in text else "\n"
        rows=text.splitlines(keepends=True)
        for i,line in enumerate(rows):
            if line.lstrip().startswith("["):
                break
            if re.match(r"\s*texture_quality\s*=",line,re.I):
                rows[i]=f"texture_quality = {chosen}"+separator
                break
        else:
            i=len(rows)
        if not any(re.match(r"\s*texture_quality\s*=",line,re.I) for line in rows[:i+1]):
            rows.insert(0,f"texture_quality = {chosen}"+separator)
        updated="".join(rows).encode(encoding)
        if updated!=data:
            replace_bytes(path,updated)
    return {"textureQuality": chosen}


def resolution(root,paths):
    sizes={}
    for profile,rel in paths.items():
        p=root/rel
        require_plain(p)
        with p.open("rb") as f:
            data=f.read(128)
        if len(data)!=128 or data[:4]!=b"DDS " or struct.unpack_from("<I",data,4)[0]!=124:
            raise ProjectError(f"Invalid DDS material variant: {rel}")
        h,w=struct.unpack_from("<2I",data,12)
        fourcc=data[84:88]
        if (fourcc not in (b"DXT1",b"DXT5") or not 4<=min(w,h)<=max(w,h)<=2048 or
                (w&(w-1)) or (h&(h-1)) or p.stat().st_size<128+max(1,w//4)*max(1,h//4)*(8 if fourcc==b"DXT1" else 16)):
            raise ProjectError(f"Unsupported material raster: {rel}")
        sizes[profile]=(w,h)
    if not all(a<b for a,b in zip(sizes["low"],sizes["high"],strict=True)):
        raise ProjectError("Low DDS must have smaller width and height than high")
    return sizes


def diffuse_for(root,material,quality=None):
    if not material:
        return None
    data,_=read_json(root/"resource/materials"/f"{material}.material.json")
    paths=material_diffuse(data)
    if paths:
        resolution(root,paths)
        return paths[quality or texture_quality(root)]
    return None


def remap_gm(data,texture):
    # Inject one texture reference into a new GM. Preserve vertices, UV, labels,
    # texture names already present, and any trailing collision data untouched.
    if len(data)<HEADER.size or len(data)>64*1024*1024:
        raise ProjectError("Invalid GM size for material alias")
    hd=list(HEADER.unpack_from(data))
    version,_,string_size,names,textures,slots,lights,labels,objects,triangles,buffers=hd[:11]
    indices_end=HEADER.size+string_size+4*(names+textures)
    mats_end=indices_end+56*slots
    body_start=mats_end+80*lights+108*labels+104*objects+6*triangles+8*buffers
    if (version!=825110581 or min(string_size,names,textures,slots,lights,labels,objects,triangles,buffers)<0 or
            not 0<slots<=256 or not 0<=textures<255 or body_start>len(data)):
        raise ProjectError("Invalid GM geometry for diffuse material")
    new_name=Path(texture).name.encode("ascii")+b"\0"
    names_begin=HEADER.size+string_size
    textures_begin=names_begin+4*names
    mats=bytearray(data[indices_end:mats_end])
    for i in range(slots):
        struct.pack_into("<i",mats,i*56+24,1)     # RDF_MATERIAL.texture_type[0]
        struct.pack_into("<i",mats,i*56+40,textures) # RDF_MATERIAL.texture[0]
    hd[2]+=len(new_name)
    hd[3]+=1
    hd[4]+=1
    ref=struct.pack("<i",string_size)
    return (HEADER.pack(*hd)+data[HEADER.size:names_begin]+new_name+
            data[names_begin:textures_begin]+ref+data[textures_begin:indices_end]+ref+mats+data[mats_end:])


def selected_aliases(root,destination,objects, *, describe=None):
    # Import locally to avoid project_model/scene_bindings import cycles.
    from scene_bindings import descriptors

    selected={}
    diffuse_by_material={}
    quality=None
    for item in objects:
        # Many objects share one material. Resolve its DDS choice once per stage,
        # including a material that explicitly has no diffuse variants.
        if item.material not in diffuse_by_material:
            diffuse_by_material[item.material]=diffuse_for(root,item.material,quality)
        chosen=diffuse_by_material[item.material]
        if not chosen:
            continue
        if quality is None:
            quality=texture_quality(root)
        _,frames,_,_,_,_=(describe(item) if describe else descriptors(root,item))
        for model in dict.fromkeys((item.model,*frames)):
            key=item.material,model
            if key in selected:
                continue
            original=root/"resource/models"/f"{model}.gm"
            require_plain(original)
            content=original.read_bytes()
            # Different source geometry after a reimport gets a new alias.
            identity=("\0".join((*key,quality,chosen))).encode("ascii")+b"\0"+hashlib.sha256(content).digest()
            alias="wb_mtl_"+hashlib.sha256(identity).hexdigest()[:26]
            target=destination/"resource/models"/f"{alias}.gm"
            baked=remap_gm(content,chosen)
            if target.exists():
                # Exported projects remain editable and can be re-exported.
                require_plain(target)
                if target.read_bytes()!=baked:
                    raise ProjectError(f"Existing generated material alias differs: {alias}")
            else:
                with target.open("xb") as file:
                    file.write(baked)
            selected[key]=alias
    return selected
