"""Restore an externally pinned, guarded WindsBay ZIP without running it."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import tempfile
import zipfile

from project_export import _check_name, _plain_path, _plain_stat
from verify_export import _digest, _identity, _verify_payload


_SHA = re.compile(r"[0-9a-f]{64}")


@contextmanager
def _locked_source(path):
    # Hold the same local Windows file object from external pin to publication.
    # Read sharing is compatible with another verifier, but no writer/deleter
    # can already hold or acquire conflicting access through normal file I/O.
    import ctypes
    from ctypes import wintypes
    import msvcrt

    identity = _identity(_plain_path(path))
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                          wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    open_file.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    generic_read, share_read, open_existing = 0x80000000, 1, 3
    normal_and_no_follow = 0x00000080 | 0x00200000
    handle = open_file(str(path), generic_read, share_read, None, open_existing, normal_and_no_follow, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        close(handle)
        raise
    try:
        file = os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise
    with file:
        if _identity(os.fstat(file.fileno())) != identity or _identity(_plain_path(path)) != identity:
            raise ValueError("Restore archive changed while opening")
        yield file, identity


def _fixed_path(path):
    import ctypes
    from ctypes import wintypes
    absolute = Path(os.path.abspath(path))
    if not re.fullmatch(r"[A-Za-z]:", absolute.drive):
        raise ValueError("Restore needs a local Windows drive-letter path.")
    drive_type = ctypes.WinDLL("kernel32", use_last_error=True).GetDriveTypeW
    drive_type.argtypes = (wintypes.LPCWSTR,)
    drive_type.restype = wintypes.UINT
    if drive_type(absolute.anchor) != 3:  # DRIVE_FIXED
        raise ValueError("Restore requires a fixed local Windows drive.")
    return absolute


def _stage_path(root, member):
    # Existing verification rejects unsafe member syntax, unexpected locations
    # and links. Keep a second Windows-specific check at the writing boundary.
    parts = member.split("/")
    for part in parts:
        _check_name(part)
        if PureWindowsPath(part).is_reserved():
            raise ValueError(f"Reserved Windows export path component: {part}")
    target = root.joinpath(*parts)
    if not target.is_relative_to(root):
        raise ValueError("A verified member would escape the staged restore.")
    return target


def _write_member(archive, info, target, record):
    _plain_path(target.parent, directory=True)
    digest = hashlib.sha256()
    remaining = record["size"]
    with archive.open(info) as member, target.open("xb") as output:
        while remaining:
            block = member.read(min(1024 * 1024, remaining))
            if not block:
                raise ValueError(f"Export member ended during restore: {info.filename}")
            output.write(block)
            digest.update(block)
            remaining -= len(block)
        if member.read(1) or digest.hexdigest() != record["sha256"]:
            raise ValueError(f"Export member changed during restore: {info.filename}")
        output.flush()
        os.fsync(output.fileno())


def _check_staged(root, directories, records):
    # Reopen actual staged bytes and check the whole restored tree, including
    # empty verified directories. Never descend into a link/reparse entry.
    pending = [root]
    seen_dirs, seen_files = set(), set()
    while pending:
        parent = pending.pop()
        _plain_path(parent, directory=True)
        for child in parent.iterdir():
            name = child.relative_to(root).as_posix()
            info = _plain_stat(child)
            if stat.S_ISDIR(info.st_mode) and name in directories:
                seen_dirs.add(name)
                pending.append(child)
            elif stat.S_ISREG(info.st_mode) and name in records:
                record = records[name]
                with child.open("rb") as file:
                    if info.st_size != record["size"] or _digest(file) != record["sha256"]:
                        raise ValueError(f"Staged file changed before restore: {name}")
                seen_files.add(name)
            else:
                raise ValueError(f"Unexpected staged restore entry: {name}")
    if seen_dirs != directories or seen_files != set(records):
        raise ValueError("The staged tree differs from the verified export.")


def _directory_key(info):
    return info.st_dev, info.st_ino


def _publish(stage, destination, parent_key):
    if _directory_key(_plain_path(destination.parent, directory=True)) != parent_key:
        raise ValueError("Restore destination parent changed during staging.")
    _plain_path(stage, directory=True)
    # Windows rename into an occupied destination fails at the actual publish
    # boundary; an earlier exists() check alone is not the no-clobber guard.
    stage.rename(destination)


def restore_export(path, destination, expected):
    """Verify once under a Windows reader lock and restore into a new folder."""
    if os.name != "nt":
        raise ValueError("Guarded export restore is available on Windows only.")
    if not isinstance(expected, str) or not _SHA.fullmatch(expected.lower()):
        raise ValueError("Restore requires an independently supplied 64-digit SHA-256.")
    expected = expected.lower()
    source, dest = _fixed_path(path), _fixed_path(destination)
    _check_name(dest.name)
    if PureWindowsPath(dest.name).is_reserved():
        raise ValueError("Choose a non-reserved Windows folder name.")
    parent = _plain_path(dest.parent, directory=True)
    parent_key = _directory_key(parent)
    if os.path.lexists(dest):
        raise FileExistsError(f"Destination already exists: {dest}")

    try:
        with _locked_source(source) as (file, identity):
            if _digest(file) != expected:
                raise ValueError("Export archive does not match the expected SHA-256")
            file.seek(0)
            with zipfile.ZipFile(file) as archive:
                result, guarded, infos, directories, records = _verify_payload(archive, for_restore=True)
                if not guarded:
                    raise ValueError("Restore requires a guarded WindsBay export; verify the older archive separately.")
                # No launch, side effects in the chosen final folder, runtime
                # override, partial merge, or source archive replacement.
                if _directory_key(_plain_path(dest.parent, directory=True)) != parent_key:
                    raise ValueError("Restore destination parent changed after verification.")
                with tempfile.TemporaryDirectory(prefix=".windsbay-restore-", dir=dest.parent) as temp:
                    stage = Path(temp) / "bundle"
                    stage.mkdir()
                    for name in sorted(directories, key=lambda member: (member.count("/"), member)):
                        target = _stage_path(stage, name)
                        _plain_path(target.parent, directory=True)
                        target.mkdir()
                    for name, record in sorted(records.items()):
                        _write_member(archive, infos[name], _stage_path(stage, name), record)
                    _check_staged(stage, directories, records)
                    if _identity(os.fstat(file.fileno())) != identity or _identity(_plain_path(source)) != identity:
                        raise ValueError("Restore archive changed during verification and staging.")
                    _publish(stage, dest, parent_key)
    except (zipfile.BadZipFile, UnicodeError) as error:
        raise ValueError(f"Invalid editor ZIP: {error}") from error

    return {"ok": True, **result, "path": str(dest), "archiveSha256": expected,
            "matchesExternalPin": True, "guarded": True}
