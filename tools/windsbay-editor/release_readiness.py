"""Emit a reproducible static proof for this exact guarded Windows input set."""
from pathlib import Path

from project_export import audit_release, guarded_core, _hash_file, _plain_path
from project_model import Project, SCENE
from runtime_imports import audit_runtime_member
from scene_bindings import scene_uses_mask50
from scene_preflight import require_preflight, scene_preflight
from services import require_native_runtime, scene_uses_authored_point, scene_uses_authored_sun, scene_uses_pair_checkpoint


def release_check(release, launcher, tools=(), project=None):
    release, launcher = Path(release).absolute(), Path(launcher).absolute()
    core = guarded_core(launcher)
    launcher_hash, launcher_size = _hash_file(launcher)
    core_hash, core_size = _hash_file(core)
    pcm, runtime, _ = audit_release(release, core)
    audited_tools = {}
    seen = set()
    for path in tools:
        path = Path(path).absolute()
        _plain_path(path)
        key = path.name.casefold()
        if key in seen:
            raise ValueError(f"Duplicate PE tool basename: {path.name}")
        seen.add(key)
        audited_tools[path.name] = audit_runtime_member(path)

    scene = None
    if project is not None:
        opened = Project(project)
        opened.require_editable()
        if opened.saved_data is None:
            raise ValueError("Release scene check requires a saved scene.")
        require_preflight(scene_preflight(opened))
        if scene_uses_pair_checkpoint(opened):
            raise ValueError("A persistent pair checkpoint needs a separate paired export and smoke.")
        from hashlib import sha256
        engine = release / "engine.exe"
        require_native_runtime(engine, authored_sun=scene_uses_authored_sun(opened.root),
                               authored_point=scene_uses_authored_point(opened.root),
                               mask50=scene_uses_mask50(opened))
        if _hash_file(engine)[0] != runtime["Release/engine.exe"]["sha256"]:
            raise ValueError("Engine changed during release check.")
        if (opened.root / SCENE).read_bytes() != opened.saved_data:
            raise ValueError("Saved scene changed during release check; repeat against a quiescent input.")
        scene = {"id": opened.id, "sceneSHA256": sha256(opened.saved_data).hexdigest()}
    return {"readinessSchemaVersion": 1, "scope": "static-guarded-export-inputs",
            "backend": "D3D11", "runtimeMode": "qualified-pcm" if pcm else "fmod",
            "driverVerified": False, "runtime": runtime, "tools": dict(sorted(audited_tools.items())),
            "launcher": {"sha256": launcher_hash, "size": launcher_size,
                         "coreSHA256": core_hash, "coreSize": core_size}, "scene": scene}
