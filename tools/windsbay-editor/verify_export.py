"""Verify the editor's deterministic ZIP without extracting or running it."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import zipfile

from project_export import (_CORE_NAME, _GUARD_MARKER, _LAUNCHER_NAME, _OPTIONAL_PROJECT_FILES,
                            _PROJECT_FILES, _RUNTIME_FILES, _check_name,
                            _plain_path, _unique_json_fields, _validate_project)

from pcm_export_policy import (MAX_CORE, PCM_CORE_SHA, PCM_GUARD_MARKER, PCM_RELEASE,
                               reject_fmod_names, zip_pcm_table)

_METADATA = "export-manifest.json"
_SUMS = "SHA256SUMS.txt"
_PROJECT_MANIFEST = "project/windsbay.project.json"
_REQUIRED = {"README.txt", "Start WindsBay Project.ps1",
             *(f"Release/{name}" for name in _RUNTIME_FILES if name != "fmod.dll"),
             *(f"project/{name}" for name in _PROJECT_FILES)}
_ROOT_FILES = _REQUIRED | {"Release/fmod.dll", "LICENSE.txt", _CORE_NAME, *(f"project/{name}" for name in _OPTIONAL_PROJECT_FILES)}
_ROOT_DIRS = {"Release", "project", "project/program", "project/resource", "notices"}
_TREES = ("notices/", "project/program/", "project/resource/")
_SHA = re.compile(r"[0-9a-f]{64}")
_METADATA_LIMIT = 16 * 1024 * 1024


def _digest(stream):
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()


def _metadata(archive, infos, key):
    info = infos.get(key)
    if info is None or info.file_size > _METADATA_LIMIT:
        raise ValueError(f"Missing or too large export metadata: {key}")
    return archive.read(info)


def _members(archive):
    files, directories, seen = {}, set(), set()
    for info in archive.infolist():
        name = info.orig_filename
        core = name.rstrip("/")
        # Validate before reading members. The exporter uses stored regular files only.
        if name != info.filename or not core or name not in {core, core + "/"}:
            raise ValueError(f"Invalid export member: {name!r}")
        for part in core.split("/"):
            _check_name(part)
        fold = core.casefold()
        if fold in seen:
            raise ValueError(f"Duplicate or case-colliding export member: {name}")
        seen.add(fold)
        expected = stat.S_IFDIR if info.is_dir() else stat.S_IFREG
        mode = stat.S_IFMT(info.external_attr >> 16)
        if mode not in (0, expected) or info.flag_bits & 1 or info.compress_type != zipfile.ZIP_STORED:
            raise ValueError(f"Unsupported export member: {name}")
        if info.is_dir():
            if info.file_size or not (core in _ROOT_DIRS or core.startswith(_TREES)):
                raise ValueError(f"Unexpected export directory: {name}")
            directories.add(core)
        else:
            if not (core in _ROOT_FILES | {_METADATA, _SUMS} or core.startswith(_TREES)):
                raise ValueError(f"Unexpected export file: {name}")
            files[name] = info
    for name in {*files, *directories}:
        parent, slash, _ = name.rpartition("/")
        if slash and parent not in directories:
            raise ValueError(f"Missing export parent directory: {parent}")
    if not _REQUIRED <= set(files):
        raise ValueError("Missing export files: " + ", ".join(sorted(_REQUIRED - set(files))[:8]))
    return files, directories


def _verify_payload(archive, *, for_restore=False):
    infos, directories = _members(archive)
    with archive.open(infos[_LAUNCHER_NAME]) as launcher:
        markers = launcher.read(512).splitlines()
        guarded = _GUARD_MARKER in markers
        pcm_guard = PCM_GUARD_MARKER in markers
    if guarded != (_CORE_NAME in infos):
        raise ValueError("Guarded export must include exactly one core launcher")
    pcm = "Release/fmod.dll" not in infos
    if pcm:
        if not guarded or not pcm_guard:
            raise ValueError("FMOD-free archive requires the qualified PCM guard")
        reject_fmod_names(infos)
        core = infos[_CORE_NAME]
        if core.file_size > MAX_CORE or hashlib.sha256(archive.read(core)).hexdigest() != PCM_CORE_SHA:
            raise ValueError("FMOD-free archive requires the exact qualified PCM core")
        zip_pcm_table(archive, infos)
    else:
        if guarded:
            core = infos[_CORE_NAME]
            if core.file_size <= MAX_CORE and hashlib.sha256(archive.read(core)).hexdigest() == PCM_CORE_SHA:
                raise ValueError("A qualified PCM launcher cannot launch an FMOD archive")
        # A wrapper marker is not authority to change the artifact's policy.
        with archive.open(infos["Release/engine.exe"]) as member:
            if _digest(member) == PCM_RELEASE["engine.exe"]:
                raise ValueError("Qualified PCM cannot be mixed with FMOD")
    blob = _metadata(archive, infos, _METADATA)
    report = json.loads(blob.decode("utf-8"), object_pairs_hook=_unique_json_fields)
    if (not isinstance(report, dict) or set(report) != {"schemaVersion", "files"} or
            type(report["schemaVersion"]) is not int or report["schemaVersion"] != 1 or
            not isinstance(report["files"], dict)):
        raise ValueError("Invalid editor export manifest")
    payload = report["files"]
    if set(payload) != set(infos) - {_METADATA, _SUMS}:
        raise ValueError("The ZIP file list differs from export-manifest.json")
    lines = []
    size = 0
    for name, record in sorted(payload.items()):
        if (not isinstance(record, dict) or set(record) != {"sha256", "size"} or
                type(record["size"]) is not int or record["size"] < 0 or
                not isinstance(record["sha256"], str) or not _SHA.fullmatch(record["sha256"])):
            raise ValueError(f"Invalid payload record: {name}")
        info = infos[name]
        if info.file_size != record["size"]:
            raise ValueError(f"Wrong export payload size: {name}")
        with archive.open(info) as member:
            if _digest(member) != record["sha256"]:
                raise ValueError(f"Wrong export payload SHA-256: {name}")
        lines.append(f"{record['sha256']}  {name}\n")
        size += info.file_size
    lines.append(f"{hashlib.sha256(blob).hexdigest()}  {_METADATA}\n")
    sums = _metadata(archive, infos, _SUMS)
    if sums != "".join(lines).encode("utf-8"):
        raise ValueError("SHA256SUMS.txt differs from the verified manifest")
    project = _metadata(archive, infos, _PROJECT_MANIFEST)
    # Share the exporter checks for entry scripts and declared portable dependencies.
    manifest = _validate_project(project, {name: Path(name) for name in payload})
    if guarded:
        from program_closure import read_local_includes

        def read_script(name, limit):
            if infos[name].file_size > limit:
                raise ValueError(f"Script exceeds guarded include read budget: {name}")
            with archive.open(infos[name]) as source:
                return source.read(limit + 1)

        frozen = read_local_includes(manifest, payload, read_script)
        if any(hashlib.sha256(raw).hexdigest() != payload[name]["sha256"] for name,raw in frozen.items()):
            raise ValueError("Script include inputs changed during verification")
    result = {"project": json.loads(project.decode("utf-8-sig"))["id"], "files": len(payload),
              "payloadBytes": size}
    if for_restore:
        # Metadata is part of the restored image too. Freeze those two digests
        # along with the already verified manifest; don't reread a second policy.
        records = {**payload, **{name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                                for name, data in ((_METADATA, blob), (_SUMS, sums))}}
        return result, guarded, infos, directories, records
    return result


def _identity(info):
    return info.st_ino, info.st_dev, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def verify_export(path, expected=None):
    """Check integrity; without an independent SHA pin this does not authenticate origin."""
    source = Path(path).absolute()
    if expected is not None and not _SHA.fullmatch(expected.lower()):
        raise ValueError("Expected SHA-256 must contain exactly 64 hexadecimal digits")
    identity = _identity(_plain_path(source))
    with source.open("rb") as file:
        if _identity(os.fstat(file.fileno())) != identity:
            raise ValueError("Export archive changed while opening")
        if expected is not None:
            digest = _digest(file)
            if digest != expected.lower():
                raise ValueError("Export archive does not match the expected SHA-256")
            file.seek(0)
        try:
            with zipfile.ZipFile(file) as archive:
                result = _verify_payload(archive)
        except (zipfile.BadZipFile, UnicodeError) as error:
            raise ValueError(f"Invalid editor ZIP: {error}") from error
        if expected is None:
            file.seek(0)
            digest = _digest(file)
        if _identity(os.fstat(file.fileno())) != identity or _identity(_plain_path(source)) != identity:
            raise ValueError("Export archive changed during verification")
    return {"ok": True, **result, "archiveSha256": digest, "matchesExternalPin": True if expected else None}
