"""Install a validated static FBX conversion as a new WindsBay model resource."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

from project_model import ProjectError, locked_project, replace_bytes, require_plain
from resource_index import gm_info


def tool_directory():
    here = Path(__file__).resolve().parent
    for package in (here / "asset-import", here.parent / "windsbay-asset-import"):
        if (package / "import_fbx.py").is_file():
            require_plain(package, directory=True)
            require_plain(package / "import_fbx.py")
            return package
    raise ProjectError("Эта сборка редактора не содержит мост импорта FBX.")


def compile_fbx(source, asset, blender, *, expected_fbx=None):
    """Run the same temporary validator for inspection, import and replacement."""
    if expected_fbx is not None and not re.fullmatch(r"[a-fA-F0-9]{64}", expected_fbx):
        raise ProjectError("Expected the FBX SHA-256 (64 hexadecimal digits).")
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", asset):
        raise ProjectError("Для ID модели нужны строчная латиница, цифры и подчёркивания.")
    origin = Path(source).absolute()
    blender = Path(blender).absolute()
    require_plain(origin)
    require_plain(blender)
    if origin.suffix.casefold() != ".fbx":
        raise ProjectError("Выбери файл .fbx.")
    tool = tool_directory()
    with tempfile.TemporaryDirectory(prefix="windsbay-fbx-") as tmp:
        staged = Path(tmp) / "checked"
        command = [sys.executable, "-B", str(tool / "import_fbx.py"), str(origin), str(staged),
                   "--asset-id", asset, "--blender", str(blender)]
        try:
            result = subprocess.run(command, cwd=tmp, capture_output=True, timeout=100,
                                    encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired as err:
            raise ProjectError("Конвертация FBX не завершилась за 100 секунд.") from err
        if result.returncode:
            raise ProjectError(result.stderr.strip()[:500] or "Не удалось импортировать FBX.")
        evidence = json.loads((staged / "fbx-provenance.json").read_bytes())
        compiled = staged / f"{asset}.gm"
        payload = compiled.read_bytes()
        if evidence["meshSHA256"] != hashlib.sha256(payload).hexdigest() or evidence["assetId"] != asset:
            raise ProjectError("Файл GM не совпал с отчётом импорта.")
        gm_info(compiled)
        # Compare what the converter actually copied, not a second read of the source.
        if expected_fbx and evidence["fbxSHA256"] != expected_fbx.lower():
            raise ProjectError("FBX source SHA-256 differs from the reviewed source.")
        return evidence, payload


def inspect_fbx(source, asset, blender, *, expected_size=None, tolerance=0.01):
    if (not math.isfinite(tolerance) or tolerance < 0 or
            (expected_size is not None and not all(math.isfinite(x) and x > 0 for x in expected_size))):
        raise ProjectError("Expected positive finite dimensions and a non-negative finite tolerance in metres.")
    evidence, payload = compile_fbx(source, asset, blender)
    low, high = evidence["boundsMeters"]
    size = [upper - lower for lower, upper in zip(low, high, strict=True)]
    if not all(math.isfinite(x) and x >= 0 for x in size):
        raise ProjectError("The converted model has invalid bounds.")
    if expected_size is not None and any(abs(a - b) > tolerance for a, b in zip(size, expected_size, strict=True)):
        raise ProjectError("FBX size mismatch in WindsBay X/Y/Z metres: got "
                           f"{[round(x, 6) for x in size]}, expected {list(expected_size)} "
                           f"(absolute tolerance {tolerance:g} m per axis).")
    result = {**evidence, "units": "m", "sizeMeters": size, "gmBytes": len(payload), "saved": False}
    if expected_size is not None:
        result.update(expectedSizeMeters=expected_size, toleranceMeters=tolerance)
    return result


def diffuse_snapshot(project, relative):
    from dds_validation import dds_info
    from material_profiles import JPEGLESS

    if not JPEGLESS.fullmatch(relative) or relative not in project.resources:
        raise ProjectError("Choose an existing resource/textures/<name>.dds inside this project.")
    folder = project.root / "resource"
    require_plain(folder, directory=True)
    require_plain(folder / "textures", directory=True)
    path = project.root / relative
    require_plain(path)
    max_size = 128 + (1024 // 4) ** 2 * 8
    with path.open("rb") as stream:
        raw = stream.read(max_size + 1)
    if len(raw) > max_size:
        raise ProjectError("FBX diffuse v1 supports one opaque BC1 surface up to 1024x1024.")
    meta = dds_info(raw)
    if (meta["format"] != "BC1" or meta["mips"] != 1 or max(meta["width"],meta["height"]) > 1024
            or len(raw) != 128 + (meta["width"] // 4) * (meta["height"] // 4) * 8
            or any(c0 <= c1 for c0,c1,_ in struct.iter_unpack("<HHI", raw[128:]))):
        raise ProjectError("FBX diffuse v1 supports only one opaque four-color BC1 surface without mips.")
    return {"resource":relative, "sha256":hashlib.sha256(raw).hexdigest(), **meta}


def static_gm_reference(payload, asset):
    """Read the exact converter material layout, not an arbitrary historical GM."""
    from material_profiles import HEADER, JPEGLESS

    error = "Current GM does not match the static FBX import profile."
    if len(payload) < HEADER.size:
        raise ProjectError(error)
    version, flags, name_size, names, textures, slots, lights, labels, parts, _, buffers = HEADER.unpack_from(payload)[:11]
    if (version, flags, slots, lights, labels, parts, buffers) != (825110581, 0, 1, 0, 0, 1, 1):
        raise ProjectError(error)
    if (names,textures) not in ((3,0),(4,1)) or not 1 <= name_size <= 256:
        raise ProjectError(error)
    prefix = b"windsbay\0" + asset.encode("ascii") + b"\0diffuse\0"
    blob = payload[HEADER.size:HEADER.size+name_size]
    if not blob.startswith(prefix):
        raise ProjectError(error)
    offsets = (0,9,10+len(asset))
    ref = None
    if textures:
        suffix = blob[len(prefix):]
        if not suffix.endswith(b"\0") or not suffix[:-1].isascii():
            raise ProjectError(error)
        ref = "resource/textures/" + suffix[:-1].decode("ascii")
        if not JPEGLESS.fullmatch(ref):
            raise ProjectError(error)
        offsets += (len(prefix),len(prefix))  # name index and texture index
    elif blob != prefix:
        raise ProjectError(error)
    material = struct.pack("<2i4f8i",offsets[0],offsets[2],1.0,0.0,1.0,0.0,
                           int(bool(ref)),0,0,0,0 if ref else -1,-1,-1,-1)
    expected = struct.pack(f"<{len(offsets)}i",*offsets) + material
    begin = HEADER.size+name_size
    if payload[begin:begin+len(expected)] != expected:
        raise ProjectError(error)
    return ref


def replace_fbx_diffuse(project, asset, diffuse_dds, *, expected_mesh, expected_old_dds, expected_new_dds):
    """Replace only the final string of a single-diffuse static converter GM."""
    from material_profiles import HEADER

    project.require_editable()
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,47}",asset):
        raise ProjectError("Expected the existing static FBX asset ID in lowercase Latin.")
    pins = (expected_mesh,expected_old_dds,expected_new_dds)
    if not all(re.fullmatch(r"[a-fA-F0-9]{64}",value) for value in pins):
        raise ProjectError("Expected the current GM, current DDS and new DDS SHA-256 values.")
    mesh_sha,old_sha,new_sha=(value.lower() for value in pins)
    relative=f"resource/models/{asset}.gm"
    target=project.root/relative
    if relative not in project.resources:
        raise ProjectError("Choose an existing static FBX model in this project.")

    def current_mesh():
        require_plain(project.root/"resource",directory=True)
        require_plain(target.parent,directory=True)
        require_plain(target)
        max_size=64*1024*1024
        with target.open("rb") as stream:
            raw=stream.read(max_size+1)
        if len(raw)>max_size or hashlib.sha256(raw).hexdigest()!=mesh_sha:
            raise ProjectError("Current GM SHA-256 differs; review the target before replacing its DDS.")
        return raw

    with locked_project(project.root):
        current=current_mesh()
        old_ref=static_gm_reference(current,asset)
        if old_ref is None:
            raise ProjectError("The current GM has no supported project DDS to replace.")
        old=diffuse_snapshot(project,old_ref)
        new=diffuse_snapshot(project,diffuse_dds)
        if old["sha256"] != old_sha or new["sha256"] != new_sha:
            raise ProjectError("Current or new DDS SHA-256 differs; the GM was not changed.")
        if old_ref==diffuse_dds:
            updated=current
        else:
            name_size=HEADER.unpack_from(current)[2]
            old_name=Path(old_ref).name.encode("ascii")+bytes(1)
            new_name=Path(diffuse_dds).name.encode("ascii")+bytes(1)
            end=HEADER.size+name_size
            start=end-len(old_name)
            # Its verified string is last, so every name index/slot, vertex,
            # UV and index buffer can remain byte-for-byte identical.
            prefix=bytearray(current[:start])
            struct.pack_into("<i",prefix,8,name_size-len(old_name)+len(new_name))
            updated=bytes(prefix)+new_name+current[end:]
            if static_gm_reference(updated,asset)!=diffuse_dds:
                raise ProjectError("Updated GM does not reference the chosen project DDS.")
            # Keep both the source and destination assets confirmed under the
            # editor lock; this command never writes, renames or removes DDS.
            if (diffuse_snapshot(project,old_ref)!=old or diffuse_snapshot(project,diffuse_dds)!=new
                    or current_mesh()!=current):
                raise ProjectError("GM or DDS changed before commit; review it before replacing the DDS.")
            replace_bytes(target,updated)

    return {"resource":relative,"changed":current!=updated,
            "previousMeshSHA256":mesh_sha,"meshSHA256":hashlib.sha256(updated).hexdigest(),
            "previousTexture":old,"texture":new,"profile":"static-fbx-v1+project-diffuse-dds-v1"}


def import_fbx_model(project, source, asset, blender, *, expected_mesh=None, expected_fbx=None, diffuse_dds=None,
                     keep_diffuse_sha256=None):
    project.require_editable()
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", asset):
        raise ProjectError("Для ID модели нужны строчная латиница, цифры и подчёркивания.")
    resources = project.root / "resource"
    models = resources / "models"
    require_plain(resources, directory=True)
    require_plain(models, directory=True)
    name = f"{asset}.gm"

    def check_target():
        require_plain(resources, directory=True)
        require_plain(models, directory=True)
        if any(path.name.casefold() == name.casefold() for path in models.iterdir()):
            raise ProjectError("Модель с таким ID уже существует; выбери новый ID.")

    target = models / name
    if expected_mesh is not None and not re.fullmatch(r"[a-fA-F0-9]{64}", expected_mesh):
        raise ProjectError("Expected the current GM SHA-256 (64 hexadecimal digits).")

    if diffuse_dds is not None and expected_mesh is not None:
        raise ProjectError("Reimport cannot choose a new DDS; keep the existing GM reference.")
    if keep_diffuse_sha256 is not None and (expected_mesh is None or
            not re.fullmatch(r"[a-fA-F0-9]{64}",keep_diffuse_sha256)):
        raise ProjectError("Keeping an existing DDS requires its SHA-256 and the current GM SHA-256.")

    def read_previous():
        require_plain(resources, directory=True)
        require_plain(models, directory=True)
        require_plain(target)
        if target.stat().st_size > 64 * 1024 * 1024:
            raise ProjectError("Current GM exceeds the 64 MiB authoring limit.")
        current = target.read_bytes()
        if hashlib.sha256(current).hexdigest() != expected_mesh.lower():
            raise ProjectError("Current GM SHA-256 differs; review the target before replacing it.")
        # Derive the path from the same immutable bytes we just verified. A caller
        # can confirm this DDS, but cannot supply another path on reimport.
        reference = static_gm_reference(current,asset)
        if reference and keep_diffuse_sha256 is None:
            raise ProjectError("Current GM does not match the static FBX import profile without --keep-diffuse-dds-sha256.")
        if reference is None and keep_diffuse_sha256 is not None:
            raise ProjectError("The current GM has no supported project DDS to keep.")
        current_texture = diffuse_snapshot(project,reference) if reference else None
        if current_texture and current_texture["sha256"] != keep_diffuse_sha256.lower():
            raise ProjectError("Current DDS SHA-256 differs; the existing texture was not changed.")
        return current,current_texture

    if expected_mesh is None:
        check_target()
        texture = diffuse_snapshot(project,diffuse_dds) if diffuse_dds is not None else None
    else:
        with locked_project(project.root):
            _,texture = read_previous()
    evidence, payload = compile_fbx(source, asset, blender, expected_fbx=expected_fbx)
    if texture:
        from material_profiles import remap_gm

        # The FBX bridge still accepts only one untextured mesh/UV channel.
        # Apply the explicit/retained project asset, never discover FBX attachments.
        ref = texture["resource"]
        payload = remap_gm(payload, ref)
        if static_gm_reference(payload,asset) != ref:
            raise ProjectError("Compiled GM does not reference the chosen project DDS.")
        evidence.update(importProfile="static-fbx-v1+project-diffuse-dds-v1",
                        untexturedMeshSHA256=evidence["meshSHA256"],
                        meshSHA256=hashlib.sha256(payload).hexdigest(), texture=texture)
    if expected_mesh is not None:
        # Blender may take seconds. Never discard changes saved while it was running.
        with locked_project(project.root):
            current,rechecked_texture = read_previous()
            if rechecked_texture != texture:
                raise ProjectError("DDS changed during FBX conversion; review it before importing again.")
            if current != payload:
                replace_bytes(target, payload)
        return {"resource": f"resource/models/{name}", **evidence,
                "changed": current != payload, "previousMeshSHA256": expected_mesh.lower()}
    # Publish one completed file under the project lock. An exclusive hard link
    # keeps the validated GM hidden until complete and cannot overwrite a model.
    with locked_project(project.root):
        check_target()
        if texture and diffuse_snapshot(project, diffuse_dds) != texture:
            raise ProjectError("DDS changed during FBX conversion; review it before importing again.")
        with tempfile.NamedTemporaryFile(dir=models, prefix=".wb-fbx-", suffix=".tmp", delete=False) as pending:
            temp_path = Path(pending.name)
            try:
                pending.write(payload)
                pending.flush()
                os.fsync(pending.fileno())
            except BaseException:
                pending.close()
                temp_path.unlink(missing_ok=True)
                raise
        try:
            if texture and gm_info(temp_path)[0] != [diffuse_dds]:
                raise ProjectError("Compiled GM does not reference the chosen project DDS.")
            os.link(temp_path, models / name)
        finally:
            temp_path.unlink(missing_ok=True)
    return {"resource": f"resource/models/{name}", **evidence}
