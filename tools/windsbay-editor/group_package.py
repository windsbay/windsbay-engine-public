"""Portable native v1 groups: copy only the validated resource graph, never runtime or scene scripts."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import zipfile

from clip_preview import read_gltf
from dds_validation import dds_file_info
from project_export import _check_name, _plain_path
from project_model import (
    ProjectError, check_version, exact_fields, existing, json_bytes, locked_project,
    require_plain, unique_fields, validate_resource,
)
from resource_index import gm_info, sha256
from scene_bindings import build_bindings
from scene_groups import read_group, relative_path

_MANIFEST = "windsbay.group-kit.json"
_MAX_FILES = 640
_MAX_FILE = 64 * 1024 * 1024
_MAX_TOTAL = 192 * 1024 * 1024
_MAX_MANIFEST = 160 * 1024
_HASH = re.compile(r"[a-f0-9]{64}")
_TYPES = {"models":".gm","textures":".dds","techniques":".fx","groups":".group.json"}


def member_path(name):
    if validate_resource(name) != name:
        raise ProjectError(f"Use standardized resource paths in a group kit: {name}")
    parts=name.split("/")
    for part in parts:
        _check_name(part)
    if len(parts)!=3:
        raise ProjectError(f"Group kits support direct native resource files only: {name}")
    suffixes=(".clip.json",".glb") if parts[1]=="animations" else (".material.json",) if parts[1]=="materials" else (_TYPES.get(parts[1]),)
    if not any(sfx and parts[2].endswith(sfx) for sfx in suffixes):
        raise ProjectError(f"Unsupported group kit resource: {name}")
    return name


def local_path(root, name):
    parts=member_path(name).split("/")
    target=root
    for part in parts[:-1]:
        target=target/part
        require_plain(target,directory=True)
    path=root/name
    require_plain(path)
    if path.stat().st_size>_MAX_FILE:
        raise ProjectError(f"Group kit resource is too large: {name}")
    return path


def resource_closure(root, group):
    descriptor=relative_path(group)
    _,objects,base=read_group(local_path(root,descriptor))
    # World triggers and alternate state volumes are not part of a v1 group.
    _,bindings,_=build_bindings(root,objects,transitions={})
    paths={descriptor,*base,*bindings}
    for name in sorted(paths):
        src=local_path(root,name)
        if name.endswith(".gm"):
            textures,_=gm_info(src)
            paths.update(textures)
        elif name.endswith(".glb"):
            data,_=read_gltf(src)
            for key in ("buffers","images"):
                items=data.get(key,[])
                if not isinstance(items,list) or any(not isinstance(row,dict) or "uri" in row for row in items):
                    raise ProjectError(f"Group kit requires self-contained GLB: {name}")
        elif name.endswith(".fx"):
            code=src.read_text(encoding="utf-8-sig")
            if re.search(r"(?mi)^\s*#\s*include\b",code):
                raise ProjectError(f"Group kit cannot resolve external FX includes: {name}")
    if len(paths)>_MAX_FILES or len({name.casefold() for name in paths})!=len(paths):
        raise ProjectError("Group kit has too many resources or case-colliding names.")
    payload={name:local_path(root,name) for name in sorted(paths)}
    if sum(path.stat().st_size for path in payload.values())>_MAX_TOTAL:
        raise ProjectError("Group kit exceeds 192 MiB.")
    for name,path in payload.items():
        if name.endswith(".dds"):
            dds_file_info(path)
    return payload


def pack_info(group, digest, files):
    return {"group":group,"sha256":digest,"files":len(files),"bytes":sum(row["bytes"] for row in files.values())}


def read_stream(source, destination=None, limit=_MAX_FILE):
    digest=hashlib.sha256()
    size=0
    while chunk:=source.read(1024*1024):
        size+=len(chunk)
        if size>limit:
            raise ProjectError("Group kit member exceeds its size budget.")
        digest.update(chunk)
        if destination is not None:
            destination.write(chunk)
    return {"bytes":size,"sha256":digest.hexdigest()}


def zip_entry(name):
    entry=zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0))
    entry.create_system=3
    entry.external_attr=(stat.S_IFREG|0o644)<<16
    return entry


def validate_members(archive):
    entries=archive.infolist()
    if not 2<=len(entries)<=_MAX_FILES+1:
        raise ProjectError("Invalid group kit member count.")
    members={}
    seen=set()
    total=0
    for item in entries:
        name=item.orig_filename
        mode=stat.S_IFMT(item.external_attr>>16)
        if (name!=item.filename or item.is_dir() or mode not in (0,stat.S_IFREG)
                or item.flag_bits&1 or item.compress_type!=zipfile.ZIP_STORED
                or item.file_size!=item.compress_size or not 0<=item.file_size<=_MAX_FILE):
            raise ProjectError(f"Unsupported ZIP member: {name!r}")
        if name.casefold() in seen:
            raise ProjectError(f"Duplicate or case-colliding group kit member: {name}")
        seen.add(name.casefold())
        if name!=_MANIFEST:
            member_path(name)
            total+=item.file_size
        members[name]=item
    metadata=members.pop(_MANIFEST,None)
    if total>_MAX_TOTAL or metadata is None or metadata.file_size>_MAX_MANIFEST:
        raise ProjectError("Invalid group kit size or manifest.")
    try:
        doc=json.loads(archive.read(metadata),object_pairs_hook=unique_fields)
    except (ValueError,UnicodeError) as error:
        raise ProjectError(f"Invalid group kit manifest: {error}") from error
    if not isinstance(doc,dict):
        raise ProjectError("Group kit manifest must be an object.")
    check_version(doc,"groupKitSchemaVersion")
    exact_fields(doc,{"groupKitSchemaVersion","group","files"},_MANIFEST)
    files=doc["files"]
    if not isinstance(files,dict) or members.keys()!=files.keys() or relative_path(doc["group"]) not in files:
        raise ProjectError("Group kit manifest does not match ZIP membership.")
    for name,row in files.items():
        if (not isinstance(row,dict) or set(row)!={"bytes","sha256"} or type(row["bytes"]) is not int
                or row["bytes"]!=members[name].file_size or not isinstance(row["sha256"],str)
                or not _HASH.fullmatch(row["sha256"])):
            raise ProjectError(f"Invalid group kit fingerprint: {name}")
    return doc["group"],files,members


@contextmanager
def validated_archive(archive_path, stage, expected_sha256=None):
    archive_path=Path(archive_path).absolute()
    info=_plain_path(archive_path)
    if info.st_size>_MAX_TOTAL+1024*1024:
        raise ProjectError("Group kit ZIP exceeds its size limit.")
    path_total=_MAX_TOTAL+1024*1024
    try:
        # Keep one open input throughout pin, membership, and data validation.
        with archive_path.open("rb") as handle:
            digest=read_stream(handle,limit=path_total)["sha256"]
            if expected_sha256 is not None and digest!=expected_sha256.lower():
                raise ProjectError("Group kit ZIP does not match the supplied SHA-256.")
            handle.seek(0)
            with zipfile.ZipFile(handle) as archive:
                group,files,members=validate_members(archive)
                for name,item in members.items():
                    path=stage/name
                    path.parent.mkdir(parents=True,exist_ok=True)
                    with archive.open(item) as source,path.open("xb") as dest:
                        if read_stream(source,dest,item.file_size)!=files[name]:
                            raise ProjectError(f"Group kit resource hash mismatch: {name}")
            handle.seek(0)
            if read_stream(handle,limit=path_total)["sha256"]!=digest:
                raise ProjectError("Group kit changed during verification.")
        closure=resource_closure(stage,group)
        if closure.keys()!=files.keys():
            extras=sorted(files.keys()-closure.keys())
            raise ProjectError("Group kit must match the exact dependency graph; unexpected: "+", ".join(extras[:8]))
        yield pack_info(group,digest,files),closure,files
    except zipfile.BadZipFile as error:
        raise ProjectError(f"Invalid group kit ZIP: {error}") from error


def export_group_kit(project, group, destination):
    project.require_editable()
    destination=Path(destination).absolute()
    if destination.suffix.lower()!=".zip" or destination.resolve().is_relative_to(project.root):
        raise ProjectError("Choose a new .zip outside the source project.")
    _plain_path(destination.parent,directory=True)
    if existing(destination):
        raise ProjectError("Group kit export refuses to overwrite an existing file.")
    # Verify the completed staged archive, including typed dependency closure,
    # before publishing it. The source remains read-only throughout.
    with tempfile.TemporaryDirectory(prefix=".wb-kit-",dir=destination.parent) as temp:
        temp=Path(temp)
        zipped=temp/"candidate.zip"
        with zipfile.ZipFile(zipped,"x",compression=zipfile.ZIP_STORED,allowZip64=False) as archive:
            files={}
            for name,source in resource_closure(project.root,group).items():
                with source.open("rb") as data,archive.open(zip_entry(name),"w") as output:
                    files[name]=read_stream(data,output)
            archive.writestr(zip_entry(_MANIFEST),json_bytes(dict(groupKitSchemaVersion=1,group=group,files=files)))
        with validated_archive(zipped,temp/"verified") as (report,_,_):
            os.link(zipped,destination)  # publishes without replacing an existing destination
    return {**report,"path":str(destination)}


def verify_group_kit(archive, expected_sha256=None):
    with tempfile.TemporaryDirectory(prefix="wb-kit-verify-") as temp:
        with validated_archive(archive,Path(temp),expected_sha256) as (report,_,_):
            return report


def existing_case_path(parent, name):
    if not existing(parent):
        return None
    require_plain(parent,directory=True)
    matches=[child for child in parent.iterdir() if child.name.casefold()==name.casefold()]
    if not matches:
        return None
    if len(matches)!=1 or matches[0].name!=name:
        raise ProjectError(f"Destination already has a differently-cased path: {parent/name}")
    return matches[0]


def import_group_kit(project, archive, expected_sha256=None):
    project.require_editable()
    root=project.root
    require_plain(root/"resource",directory=True)
    # Sibling staging is on the destination volume for same-file rollback and
    # does not place unverified bytes inside the project resource index.
    with tempfile.TemporaryDirectory(prefix=".wb-kit-import-",dir=root.parent) as temp:
        with validated_archive(archive,Path(temp),expected_sha256) as (report,closure,files):
            with locked_project(root):
                reused=[]
                planned=[]
                for name,origin in closure.items():
                    _,directory,leaf=name.split("/")
                    parent=existing_case_path(root/"resource",directory)
                    old=existing_case_path(parent,leaf) if parent is not None else None
                    if old is not None:
                        require_plain(old)
                        if old.stat().st_size!=files[name]["bytes"] or sha256(old)!=files[name]["sha256"]:
                            raise ProjectError(f"Destination resource conflict: {name}")
                        reused.append(name)
                    else:
                        planned.append((name,origin,root/name))
                # Publish the group last; a concurrent index reader never sees
                # a new group whose resources are not yet linked.
                planned.sort(key=lambda row:(row[0].startswith("resource/groups/"),row[0]))
                created=[]
                published=[]
                try:
                    for name,origin,dest in planned:
                        if not existing(dest.parent):
                            dest.parent.mkdir()
                            created.append(dest.parent)
                        require_plain(dest.parent,directory=True)
                        os.link(origin,dest)
                        published.append((name,origin,dest))
                    for name in reused:
                        old=local_path(root,name)
                        if sha256(old)!=files[name]["sha256"]:
                            raise ProjectError(f"Reused resource changed during import: {name}")
                except BaseException:
                    for _,origin,dest in reversed(published):
                        if existing(dest) and dest.samefile(origin):
                            dest.unlink()
                    for parent in reversed(created):
                        if not any(parent.iterdir()):
                            parent.rmdir()
                    raise
    return {**report,"imported":[name for name,_,_ in published],"reused":reused}
