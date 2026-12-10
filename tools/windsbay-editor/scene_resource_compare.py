"""Compare scene-bound authored asset bytes across two saved project roots."""
from collections import defaultdict
from hashlib import sha256
import struct

from project_export import _plain_path
from project_model import ProjectError, SCENE, validate_resource
from resource_index import gm_info
from scene_audio import cue_key, read_scene_audio
from scene_bindings import staged_descriptions
from scene_clip_transitions import resolve_transitions
from scene_lod import model_path, read_lod
from scene_preflight import require_preflight, scene_preflight
from scene_triggers import read_scene_triggers

_MAX_FILES = 640
_MAX_FILE = 64 * 1024 * 1024
_MAX_TOTAL = 192 * 1024 * 1024


def _scene_assets(project):
    project.require_editable()
    if project.dirty or project.saved_data is None:
        raise ProjectError("Compare only saved scenes; current document has unsaved changes.")
    root = project.root
    _plain_path(root, directory=True)
    require_preflight(scene_preflight(project), operation=f"comparison ({project.id})")
    describe = staged_descriptions(root)
    transitions = resolve_transitions(root, project.objects, describe=describe)
    assets = defaultdict(set)
    models = {}

    def add(relative, owner):
        relative = validate_resource(relative)
        assets[relative].add(owner)
        if relative.casefold().endswith(".gm"):
            if relative not in models:
                path = root / relative
                _plain_path(path)
                models[relative], _ = gm_info(path)
            for texture in models[relative]:
                assets[validate_resource(texture)].add(owner)

    for item in project.objects:
        add(model_path(item.model), ("base-model", item.id, ""))
        for relative in describe(item)[-1]:
            add(relative, ("object-binding", item.id, ""))
        if alt := transitions.get(item.id):
            for relative in describe(alt[1])[-1]:
                add(relative, ("alternate-clip", item.id, ""))
    if lod := read_lod(root, project.objects):
        add(model_path(lod[0]["farModel"]), ("far-lod", lod[0]["object"], ""))
    triggers = read_scene_triggers(root)
    for cue in read_scene_audio(root, triggers, project.objects, transitions=transitions, describe=describe):
        kind, owner, event = cue_key(cue)
        add(cue["wav"], ("clip-audio" if kind == "clip" else "trigger-audio", owner, event))

    keys = [name.casefold() for name in assets]
    if len(assets) > _MAX_FILES or len(set(keys)) != len(assets):
        raise ProjectError("Scene asset set is too large or contains case-colliding paths.")
    return assets


class _Fingerprints:
    def __init__(self, root):
        self.root = root
        self.available = _MAX_TOTAL
        self.saved = {}

    def read(self, relative):
        if relative in self.saved:
            return self.saved[relative]
        path = self.root / relative
        stat = _plain_path(path)
        if stat.st_size > min(_MAX_FILE, self.available):
            raise ProjectError(f"Comparison byte budget exceeded: {relative}")
        digest = sha256()
        size = 0
        with path.open("rb") as source:
            while chunk := source.read(1024 * 1024):
                size += len(chunk)
                if size > min(_MAX_FILE, self.available):
                    raise ProjectError(f"Comparison byte budget exceeded: {relative}")
                digest.update(chunk)
        after = _plain_path(path)
        if size != stat.st_size or (stat.st_size, stat.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ProjectError(f"Resource changed during comparison: {relative}")
        self.available -= size
        result = self.saved[relative] = {"sha256": digest.hexdigest(), "bytes": size}
        return result


def _used_by(owners):
    return [{"kind": kind, "id": name, **({"eventOrPhase": event} if event else {})}
            for kind, name, event in sorted(owners)]


def compare_scene_resources(source, target):
    if (source.root == target.root or source.root.is_relative_to(target.root)
            or target.root.is_relative_to(source.root)):
        raise ProjectError("Choose two separate, non-nested project roots.")
    source_assets, target_assets = _scene_assets(source), _scene_assets(target)
    source_hash, target_hash = _Fingerprints(source.root), _Fingerprints(target.root)
    # Learn spelling from the exact authored inventory, not from platform path lookup.
    target_paths = defaultdict(set)
    for path in target.resources:
        target_paths[path.casefold()].add(path)
    rows = []
    summary = dict.fromkeys(("identical", "different", "missing", "different-case", "unavailable"), 0)
    for relative, owners in sorted(source_assets.items()):
        candidates = sorted(target_paths[relative.casefold()])
        row = {"resource": relative,
               "source": {**source_hash.read(relative), "usedBy": _used_by(owners)},
               "target": None}
        if len(candidates) > 1:
            status = "unavailable"
            row["issue"] = "Case-colliding paths in the target resource tree."
        else:
            local = candidates[0] if candidates else relative
            try:
                fingerprint = target_hash.read(local)
            except FileNotFoundError:
                status = "missing"
            except (OSError, ValueError, struct.error) as error:
                status = "unavailable"
                row["issue"] = str(error)
            else:
                status = ("different" if fingerprint != source_hash.saved[relative]
                          else "different-case" if local != relative else "identical")
                row["target"] = {"resource": local, **fingerprint,
                                 "usedBy": _used_by(target_assets.get(local, ()))}
        summary[status] += 1
        rows.append({**row, "status": status})
    source_keys = {name.casefold() for name in source_assets}
    target_only = [{"resource": path, **target_hash.read(path), "usedBy": _used_by(owners)}
                   for path, owners in sorted(target_assets.items()) if path.casefold() not in source_keys]
    for project in (source, target):
        path = project.root / SCENE
        if _plain_path(path).st_size != len(project.saved_data) or path.read_bytes() != project.saved_data:
            raise ProjectError(f"Saved scene changed during comparison: {project.id}")
    okay = summary["identical"] == len(rows)
    return {
        "scope": "saved-scene-bound-assets",
        "sourceScene": {"id": source.id, "sha256": sha256(source.saved_data).hexdigest()},
        "targetScene": {"id": target.id, "sha256": sha256(target.saved_data).hexdigest()},
        "sourceAssetMatches": okay,
        "summary": summary,
        "sourceAssets": rows,
        "targetOnly": target_only,
        "exitCode": int(not okay),
    }
