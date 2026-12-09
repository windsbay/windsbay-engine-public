"""Exact qualified Windows PCM combination; no generic FMOD bypass."""
from hashlib import sha256
from pathlib import PurePosixPath
from runtime_imports import _LEGACY, read_imports

COMMON = ("engine.exe", "mimalloc.dll", "mimalloc-redirect.dll")
PCM_RELEASE = {
    # The independently tested SDL2 PCM candidate and its two qualified allocators.
    # An independently rebuilt candidate needs separate qualification.
    "engine.exe": "25eaa395f323d9973e3ef3257e1e09fc7757a2ce2f351a5d17ae05dda359710a",
    "mimalloc.dll": "95a6842c1ac301cf72e7dba1cbb597b808343a15792bb0a8921ab5aa66b9d1b2",
    "mimalloc-redirect.dll": "f9ffa1bc946e746c3a908ad83887d03d1ba8e16891e19aa119f427005207804e",
}
STOCK_CORE_SHA = "a64153afdc4ee5add6ad38f61c0faedf0cc5f05506c94b8dfd34211b3ed42ec0"
PCM_CORE_SHA = "0f62ef79e6c78b8728f7ca82d1a70f25b05fd828860e8b6efe50526c28abc6d2"
PCM_GUARD_MARKER = b"# WB_EXPORT_RUNTIME_PCM_V1"
MAX_CORE = 128 * 1024
_FMOD_ROW = b"    'fmod.dll' = Join-Path $release 'fmod.dll'"
_PLATFORM = frozenset("""advapi32 bcrypt comctl32 comdlg32 d3d11 d3dcompiler_47 gdi32 imm32 kernel32
    msvcp140 msvcp140_atomic_wait ntdll ole32 oleaut32 setupapi shell32 user32 vcruntime140
    vcruntime140_1 version winmm""".split())


def fmod_dll(name):
    key = PurePosixPath(name).name.casefold()
    return key.startswith("fmod") and key.endswith(".dll")


def reject_fmod_names(names):
    for name in names:
        if fmod_dll(name):
            raise ValueError(f"Qualified PCM cannot be mixed with an FMOD DLL: {name}")


def pcm_core(source):
    digest = sha256(source).hexdigest()
    if digest == PCM_CORE_SHA:
        return source
    if digest != STOCK_CORE_SHA:
        raise ValueError("Qualified PCM requires the exact supported stock project launcher")
    matches = [line for line in source.splitlines(keepends=True)
               if line.rstrip(b"\r\n") == _FMOD_ROW]
    if len(matches) != 1:
        raise ValueError("Unexpected stock launcher runtime map")
    target = source.replace(matches[0], b"", 1)
    if sha256(target).hexdigest() != PCM_CORE_SHA:
        raise ValueError("Unexpected qualified PCM launcher output")
    return target


def require_pcm_table(audits):
    if set(audits) != set(PCM_RELEASE):
        raise ValueError("Incomplete qualified PCM runtime; requires engine.exe and both allocators")
    closure = {}
    for member, pin in PCM_RELEASE.items():
        record = audits[member]
        if record["sha256"] != pin:
            raise ValueError(f"Unqualified PCM runtime member: {member}; exact qualified bytes required")
        found = set().union(*record["imports"].values())
        for name in sorted(found):
            if fmod_dll(name) or _LEGACY.fullmatch(name):
                raise ValueError(f"Unsupported PCM dependency {member}: {name}")
            if (name not in PCM_RELEASE and name[:-4] not in _PLATFORM and
                    not name.startswith("api-ms-win-crt-")):
                raise ValueError(f"Unresolved PCM runtime dependency {member}: {name}")
        closure[member] = found
    if not {"d3d11.dll", "mimalloc.dll"} <= closure["engine.exe"]:
        raise ValueError("Qualified PCM engine must import D3D11 and the packaged allocator")
    if "mimalloc-redirect.dll" not in closure["mimalloc.dll"]:
        raise ValueError("Qualified PCM allocator closure requires the packaged redirect")


def zip_pcm_table(archive, infos):
    result = {}
    for name in PCM_RELEASE:
        key = f"Release/{name}"
        member = infos.get(key)
        if member is None or member.file_size > 128 * 1024 * 1024:
            raise ValueError(f"Missing or oversized qualified PCM runtime member: {key}")
        raw = archive.read(member)
        result[name] = {"sha256": sha256(raw).hexdigest(), "imports": read_imports(raw)}
    require_pcm_table(result)
