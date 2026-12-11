"""Export an editable WindsBay project and its Windows runtime as a runnable ZIP."""

from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import zipfile

from pcm_export_policy import (COMMON, MAX_CORE, PCM_CORE_SHA, PCM_RELEASE, fmod_dll,
                               pcm_core, reject_fmod_names, require_pcm_table)


_RUNTIME_FILES = ("engine.exe", "fmod.dll", "mimalloc.dll", "mimalloc-redirect.dll")
_PROJECT_FILES = ("engine.ini", "windsbay.project.json")
_OPTIONAL_PROJECT_FILES = ("windsbay.scene.json", "windsbay.extension.json")
_LAUNCHER_NAME = "Start WindsBay Project.ps1"
_CORE_NAME = "Start WindsBay Project Core.ps1"
_GUARD = Path(__file__).with_name("export_launch_guard.ps1")
_GUARD_MARKER = b"# WB_EXPORT_LAUNCHER_WRAPPER_V1"
_INSTRUCTIONS = """WindsBay Project for Windows x64

Extract the entire archive into a new directory. In that directory, open
PowerShell 7.4 or newer and run:

  & './Start WindsBay Project.ps1' -ReleaseDirectory './Release' -ProjectDirectory './project' -InstanceDirectory './Instance'

Add -Diagnostic to launch the project's diagnostic entry point instead.
Instance contains the prepared scenes and the isolated profile.
export-manifest.json lists payload paths, sizes and SHA-256 digests.
"""
_UNSAFE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]|[ .]$')
_DEVICE_NAMES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{device}{digit}" for device in ("COM", "LPT") for digit in "123456789¹²³"
}


def _plain_stat(path: Path) -> os.stat_result:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError(f"Links and reparse points cannot be exported: {path}")
    return info


def _plain_path(path: Path, directory: bool = False) -> os.stat_result:
    for parent in reversed(path.parents):
        if not stat.S_ISDIR(_plain_stat(parent).st_mode):
            raise ValueError(f"Expected a directory: {parent}")
    info = _plain_stat(path)
    if not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode):
        raise ValueError(f"Expected {'a directory' if directory else 'a regular file'}: {path}")
    return info


def _check_name(name: str) -> None:
    if not name or _UNSAFE_NAME.search(name) or name.split(".", 1)[0].rstrip().upper() in _DEVICE_NAMES:
        raise ValueError(f"Name is incompatible with Windows extraction: {name!r}")


def _collect_tree(directory: Path, target: str, entries: dict) -> None:
    entries[target + "/"] = None
    for path in directory.iterdir():
        _check_name(path.name)
        name = f"{target}/{path.name}"
        info = _plain_stat(path)
        if stat.S_ISDIR(info.st_mode):
            _collect_tree(path, name, entries)
        elif stat.S_ISREG(info.st_mode):
            entries[name] = path
        else:
            raise ValueError(f"Expected a regular file or directory: {path}")


def _unique_json_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"Duplicate project manifest field: {key}")
        fields[key] = value
    return fields


def _validate_project(manifest_bytes: bytes, entries: dict) -> dict:
    try:
        manifest = json.loads(manifest_bytes.decode("utf-8-sig"), object_pairs_hook=_unique_json_fields)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"Invalid project manifest: {error}") from error
    if not isinstance(manifest, dict) or set(manifest) != {
        "schemaVersion", "scriptApiVersion", "id", "entry", "diagnosticEntry", "requiredResources"
    }:
        raise ValueError("Invalid project manifest fields")
    for key in ("schemaVersion", "scriptApiVersion"):
        if type(manifest[key]) is not int or manifest[key] != 1:
            raise ValueError(f"Unsupported project {key}: {manifest[key]!r}")
    project_id = manifest["id"]
    if not isinstance(project_id, str) or not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", project_id):
        raise ValueError("Invalid project id")
    names = {name.casefold() for name, source in entries.items() if isinstance(source, Path)}
    for key in ("entry", "diagnosticEntry"):
        script = manifest[key]
        if not isinstance(script, str) or not re.fullmatch(r"[A-Za-z0-9_-]+\.c", script):
            raise ValueError(f"Invalid project entry: {script!r}")
        if f"project/program/{script}".casefold() not in names:
            raise ValueError(f"Missing project entry: {script}")

    resources = manifest["requiredResources"]
    if not isinstance(resources, list) or not all(isinstance(item, str) for item in resources):
        raise ValueError("requiredResources must be an array of path strings")
    for resource in resources:
        relative = resource.replace("\\", "/")
        if relative.startswith("resource/"):
            for part in relative.split("/"):
                _check_name(part)
            if f"project/{relative}".casefold() in names:
                continue
        raise ValueError(f"Missing or invalid required resource: {resource}")
    return manifest


def _hash_file(path: Path, output=None) -> tuple[str, int]:
    _plain_path(path)
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
            if output is not None:
                output.write(chunk)
    return digest.hexdigest(), size


def _zip_info(name: str, size: int) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
    info.create_system = 3
    info.compress_type = zipfile.ZIP_STORED
    info.file_size = size
    info.external_attr = ((stat.S_IFDIR | 0o755) << 16) | 0x10 if name.endswith("/") else (
        (stat.S_IFREG | 0o644) << 16
    )
    return info


def guarded_core(launcher):
    """Select the core used to build the same guarded package, without executing it."""
    _plain_path(launcher)
    with launcher.open("rb") as source:
        header = source.read(512)
    # Re-exporting a restored package must never wrap an existing guard again.
    if _GUARD_MARKER in header.splitlines():
        launcher = launcher.with_name(_CORE_NAME)
        _plain_path(launcher)
        with launcher.open("rb") as source:
            if b"# WB_EXPORT_LAUNCHER_WRAPPER_V" in source.read(512):
                raise ValueError("Invalid nested guarded launcher")
    elif b"# WB_EXPORT_LAUNCHER_WRAPPER_V" in header:
        raise ValueError("Unsupported guarded launcher version")
    return launcher


def audit_release(release, core):
    """Audit the exact runtime member set used by a guarded Windows export."""
    from runtime_imports import audit_runtime_member

    _plain_path(release, directory=True)
    engine = release / "engine.exe"
    _plain_path(engine)
    audit = audit_runtime_member(engine, engine=True)
    runtime_audits = {"Release/engine.exe": audit}
    imported = set().union(*audit["imports"].values())
    imported_fmod = {key for key in imported if fmod_dll(key)}
    pcm = audit["sha256"] == PCM_RELEASE["engine.exe"]
    if not pcm and imported_fmod != {"fmod.dll"}:
        raise ValueError("The Release engine is not the qualified PCM runtime or supported FMOD runtime")
    pcm_launcher = None
    if pcm:
        reject_fmod_names(path.name for path in release.iterdir())
        if _plain_path(core).st_size > MAX_CORE:
            raise ValueError("Qualified PCM launcher exceeds the stock core size limit")
        pcm_launcher = pcm_core(core.read_bytes())
    elif _plain_path(core).st_size <= MAX_CORE and _hash_file(core)[0] == PCM_CORE_SHA:
        raise ValueError("A qualified PCM launcher cannot launch an FMOD Release")
    for name in (COMMON if pcm else _RUNTIME_FILES):
        key = f"Release/{name}"
        if key not in runtime_audits:
            binary = release / name
            _plain_path(binary)
            runtime_audits[key] = audit_runtime_member(binary)
    if pcm:
        require_pcm_table({name: runtime_audits[f"Release/{name}"] for name in COMMON})
    return pcm, runtime_audits, pcm_launcher


def export_project(project: Path, release: Path, launcher: Path, destination: Path, *, guarded=False, publication=nullcontext) -> dict:
    """Write a deterministic ZIP without replacing an existing destination."""
    project, release, launcher, destination = (
        Path(os.path.abspath(path)) for path in (project, release, launcher, destination)
    )
    _plain_path(project, directory=True)
    _plain_path(release, directory=True)
    _plain_path(launcher)
    _plain_path(destination.parent, directory=True)
    if os.path.lexists(destination):
        raise FileExistsError(f"Destination already exists: {destination}")

    entries = {
        "Release/": None,
        "README.txt": _INSTRUCTIONS.encode("utf-8"),
        _LAUNCHER_NAME: launcher,
        "project/": None,
    }
    if guarded:
        guard = _GUARD.read_bytes()
        with launcher.open("rb") as source:
            launcher_header = source.read(512)
        launcher = guarded_core(launcher)
        entries[_CORE_NAME] = launcher
        entries[_LAUNCHER_NAME] = guard
        entries["README.txt"] += (
            "\nThe launcher checks the restored package hashes before preparing an instance. "
            "To edit the restored scene, first copy project to a separate directory and pass "
            "that directory to -ProjectDirectory. The bundled project stays pinned.\n"
        ).encode("utf-8")
    runtime_audits = {}
    pcm = False
    if guarded:
        pcm, runtime_audits, pcm_launcher = audit_release(release, launcher)
        if pcm:
            entries[_CORE_NAME] = pcm_launcher
    for name in (COMMON if pcm else _RUNTIME_FILES):
        binary = release / name
        _plain_path(binary)
        entries[f"Release/{name}"] = binary
    license_file = release.parent / "LICENSE.txt"
    if os.path.lexists(license_file):
        _plain_path(license_file)
        entries["LICENSE.txt"] = license_file
    notices = release.parent / "notices"
    if os.path.lexists(notices):
        _plain_path(notices, directory=True)
        _collect_tree(notices, "notices", entries)
    for name in _PROJECT_FILES + _OPTIONAL_PROJECT_FILES:
        path = project / name
        if name in _PROJECT_FILES or os.path.lexists(path):
            _plain_path(path)
            entries[f"project/{name}"] = path
    for name in ("program", "resource"):
        directory = project / name
        _plain_path(directory, directory=True)
        _collect_tree(directory, f"project/{name}", entries)

    if pcm:
        reject_fmod_names(name for name, source in entries.items() if source is not None)
    folded_names = {name.rstrip("/").casefold() for name in entries}
    if len(folded_names) != len(entries):
        raise ValueError("Project paths collide on a case-insensitive filesystem")
    manifest_name = "project/windsbay.project.json"
    manifest_bytes = entries[manifest_name].read_bytes()
    manifest = _validate_project(manifest_bytes, entries)
    entries[manifest_name] = manifest_bytes
    if guarded:
        from program_closure import read_local_includes

        def read_script(name, limit):
            path = entries[name]
            if _plain_path(path).st_size > limit:
                raise ValueError(f"Script exceeds guarded include read budget: {name}")
            with path.open("rb") as source:
                return source.read(limit + 1)

        # Freeze the exact script bytes validated here, not a second read from
        # a staged path that may have been edited while the archive is built.
        entries.update(read_local_includes(manifest, entries, read_script))

    payload = {}
    for name, source in sorted(entries.items()):
        if source is None:
            continue
        if isinstance(source, Path):
            digest, size = _hash_file(source)
        else:
            digest, size = hashlib.sha256(source).hexdigest(), len(source)
        payload[name] = {"sha256": digest, "size": size}
        audit=runtime_audits.get(name)
        if audit is not None and (digest,size)!=(audit["sha256"],audit["size"]):
            raise ValueError(f"Runtime changed after PE import audit: {name}")
    metadata = json.dumps({"schemaVersion": 1, "files": payload}, ensure_ascii=False, indent=2) + "\n"
    entries["export-manifest.json"] = metadata.encode("utf-8")
    sums = "".join(f"{info['sha256']}  {name}\n" for name, info in payload.items())
    sums += f"{hashlib.sha256(entries['export-manifest.json']).hexdigest()}  export-manifest.json\n"
    entries["SHA256SUMS.txt"] = sums.encode("utf-8")

    pending = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".windsbay-export-", suffix=".tmp",
                                         delete=False) as handle:
            pending = Path(handle.name)
            with zipfile.ZipFile(handle, "w") as archive:
                for name, source in sorted(entries.items()):
                    size = payload[name]["size"] if isinstance(source, Path) else len(source or b"")
                    info = _zip_info(name, size)
                    if isinstance(source, Path):
                        with archive.open(info, "w", force_zip64=size >= zipfile.ZIP64_LIMIT) as member:
                            digest, actual_size = _hash_file(source, member)
                        if payload[name] != {"sha256": digest, "size": actual_size}:
                            raise ValueError(f"File changed while exporting: {source}")
                    else:
                        archive.writestr(info, source or b"")
            handle.flush()
            os.fsync(handle.fileno())
        digest, _ = _hash_file(pending)
        with publication():
            if os.name == "nt":
                os.rename(pending, destination)
                pending = None
            else:
                os.link(pending, destination)
        return {"path": str(destination), "sha256": digest, "files": len(payload)}
    finally:
        if pending is not None:
            pending.unlink()
