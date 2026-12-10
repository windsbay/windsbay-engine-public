"""Read the PCM candidate's explicit PE import closure, not its release eligibility."""
from pathlib import Path

from pcm_export_policy import PCM_RELEASE, fmod_dll, reject_fmod_names
from project_export import _plain_path
from runtime_imports import audit_runtime_member

_ENGINE = "engine.exe"
_ALLOCATOR = "mimalloc.dll"
_REDIRECT = "mimalloc-redirect.dll"
_VIEWER = "windsbay-d3d11-viewer.exe"
_APP = (_ALLOCATOR, _REDIRECT)
# This is a conservative boundary for the measured Windows PCM profile, not
# a generic OS DLL allowlist, redistribution list, or change to export policy.
_WINDOWS = frozenset(name + ".dll" for name in """
    advapi32 bcrypt comctl32 comdlg32 d3d11 d3dcompiler_47 gdi32 imm32 kernel32
    ntdll ole32 oleaut32 setupapi shell32 user32 version winmm
""".split())
_VC = frozenset(name + ".dll" for name in """
    msvcp140 msvcp140_atomic_wait vcruntime140 vcruntime140_1
""".split())
_UCRT = frozenset(f"api-ms-win-crt-{name}-l1-1-0.dll" for name in """
    conio convert environment filesystem heap locale math runtime stdio string time utility
""".split())


def pcm_inventory(engine, allocator_directory, viewer=None):
    """Hash the chosen PEs in place. Does not run, copy, sign, or package them."""
    engine = Path(engine).absolute()
    allocator = Path(allocator_directory).absolute()
    paths = {_ENGINE: engine, **{name: allocator / name for name in _APP}}
    if viewer is not None:
        paths[_VIEWER] = Path(viewer).absolute()
    for name, path in paths.items():
        if path.name.casefold() != name:
            raise ValueError(f"Expected {name}, not {path.name}.")
        _plain_path(path)
    # Check relevant source directories, not an arbitrary proposed archive.
    for folder in dict.fromkeys(path.parent for path in paths.values()):
        reject_fmod_names(path.name for path in folder.iterdir())
    rows, system, redist, application = {}, set(), set(), set()
    for member, path in paths.items():
        info = audit_runtime_member(path, engine=member in (_ENGINE, _VIEWER))
        if member in _APP and info["sha256"] != PCM_RELEASE[member]:
            raise ValueError(f"Unaccounted allocator bytes: {member}; expected the existing pinned PCM allocator.")
        for kind, names in info["imports"].items():
            for name in names:
                if fmod_dll(name):
                    raise ValueError(f"FMOD import is outside PCM scope: {member} {kind}: {name}")
                if name in _APP:
                    application.add((member, name))
                elif name in _WINDOWS:
                    system.add(name)
                elif name in (_VC | _UCRT):
                    redist.add(name)
                else:
                    raise ValueError(f"Unaccounted PCM PE dependency: {member} {kind}: {name}")
        rows[member] = info
    if application != {(_ENGINE, _ALLOCATOR), (_ALLOCATOR, _REDIRECT)}:
        raise ValueError("Unexpected PCM application closure; expected engine -> mimalloc -> mimalloc-redirect.")
    return {
        "inventorySchemaVersion": 1,
        "scope": "explicit-pe-static-imports",
        "packagingAuthorized": False,
        "releaseEligibilityEvaluated": False,
        "runtime": {name: rows[name] for name in (_ENGINE, *_APP)},
        "optionalTools": {_VIEWER: rows[_VIEWER]} if _VIEWER in rows else {},
        "applicationEdges": [list(edge) for edge in sorted(application)],
        "windowsProvided": sorted(system),
        "visualCppAndUniversalCrtImports": sorted(redist),
    }
