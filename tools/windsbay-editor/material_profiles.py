"""WB-RM-1603: opt-in authored DDS variants on isolated GM export aliases."""
import hashlib
from pathlib import Path
import re
import struct
from dds_validation import dds_file_info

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


def set_texture_quality(project, chosen, *, dry_run=False):
    from contextlib import nullcontext
    from project_model import SCENE, locked_project, replace_bytes
    from quality_preflight import quality_projection

    project.require_editable()
    if chosen not in {"low","high"}:
        raise ProjectError("Texture quality must be low or high")
    path=project.root/"engine.ini"
    with nullcontext() if dry_run else locked_project(project.root):
        data=path.read_bytes()
        current=texture_quality(project.root)  # Reject ambiguous profiles.
        affected=quality_projection(project, current, chosen)
        if path.read_bytes() != data or (affected and (
                project.dirty or (project.root/SCENE).read_bytes() != project.saved_data)):
            raise ProjectError("Saved scene or texture quality changed; reopen before setting quality.")
        if dry_run:
            return dict(textureQuality=chosen, currentQuality=current, saved=False, affected=affected)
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
    return dict(textureQuality=chosen, currentQuality=current, saved=updated!=data, affected=affected)


def measure_diffuse(root, profile, relative, *, alpha_mask=False):
    try:
        info = dds_file_info(root / relative)
        w, h = info["width"], info["height"]
        if alpha_mask and info["format"] != "BC3":
            raise ProjectError("WindsBayMask50 requires an authored BC3 alpha texture in both qualities.")
        if (info["format"] not in ("BC1", "BC3") or not 4 <= min(w, h) <= max(w, h) <= 2048
                or w & (w - 1) or h & (h - 1)):
            raise ProjectError("Expected power-of-two BC1/BC3 between 4 and 2048 pixels.")
    except (OSError, ValueError, struct.error) as error:
        raise ProjectError(f"Material {profile} DDS {relative}: {error}") from error
    return w, h


def resolution(root, paths, *, alpha_mask=False):
    # Keep the established v1 quality/dimension contract and validate the
    # complete selected AND fallback BC payload with the shared D3D11 parser.
    require_plain(root / "resource", directory=True)
    require_plain(root / "resource/textures", directory=True)
    sizes = {}
    for profile, relative in paths.items():
        sizes[profile] = measure_diffuse(root, profile, relative, alpha_mask=alpha_mask)
    if not all(a < b for a, b in zip(sizes["low"], sizes["high"], strict=True)):
        raise ProjectError("Low DDS must have smaller width and height than high")
    return sizes


def create_material(project, name, source, technique, low, high):
    # Resource creation is intentionally separate from binding to a scene.
    # All three inputs are existing project resources; no bytes are copied.
    from project_model import BASENAME, existing, json_bytes, locked_project, replace_bytes
    from scene_bindings import binding_path, validate_material_definition

    project.require_editable()
    if not isinstance(name, str) or not BASENAME.fullmatch(name):
        raise ProjectError("Material ID must contain only letters, digits, underscores or hyphens.")
    relative = binding_path("material", name)
    target = project.root / relative
    data = {"schemaVersion": 1, "id": name, "resource": source, "technique": technique,
            "diffuse": {"low": low, "high": high}}
    with locked_project(project.root):
        require_plain(project.root / "resource", directory=True)
        if existing(target.parent):
            require_plain(target.parent, directory=True)
            if any(p.name.casefold() == target.name.casefold() for p in target.parent.iterdir()):
                raise ProjectError(f"Material already exists; refusing to replace {relative}.")
        _, paths, _, sizes = validate_material_definition(project.root, name, data)
        created_dir = not existing(target.parent)
        if created_dir:
            target.parent.mkdir()
        try:
            replace_bytes(target, json_bytes(data), exclusive=True)
        except BaseException:
            if created_dir and not any(target.parent.iterdir()):
                target.parent.rmdir()
            raise
    return {"resource": relative, "material": data, "sizes": sizes, "reusedTextures": paths}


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


def material_alias(key, quality, texture, content):
    # Different source geometry after a reimport gets a new alias.
    identity=("\0".join((*key,quality,texture))).encode("ascii")+b"\0"+hashlib.sha256(content).digest()
    return "wb_mtl_"+hashlib.sha256(identity).hexdigest()[:26], remap_gm(content,texture)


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
            alias,baked=material_alias(key,quality,chosen,content)
            target=destination/"resource/models"/f"{alias}.gm"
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
