"""Stage the validated GM/DDS closure of a separate saved static project."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import struct

from project_export import _plain_path
from project_model import SCENE, Project, ProjectError, validate_resource
from resource_index import gm_info
from scene_pair import _require_static, materialize_pair
from scene_preflight import require_preflight, scene_preflight

_LIMIT = 64 * 1024 * 1024
_TOTAL = 192 * 1024 * 1024
_COUNT = 640


@dataclass(frozen=True)
class _Asset:
    relative: str
    size: int
    digest: str


@dataclass(frozen=True)
class AlternateProject:
    root: Path
    primary_root: Path
    saved_scene: bytes
    items: tuple
    assets: tuple
    shared: frozenset


def _fingerprint(root, relative, *, output=None):
    path = root / relative
    info = _plain_path(path)
    if not 0 < info.st_size <= _LIMIT:
        raise ProjectError(f"Alternate project resource size is unsupported: {relative}.")
    digest = sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            if size > info.st_size:
                raise ProjectError(f"Alternate project resource changed: {relative}.")
            digest.update(chunk)
            if output is not None:
                output.write(chunk)
    after = _plain_path(path)
    identity = lambda st: (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
    if size != info.st_size or identity(info) != identity(after):
        raise ProjectError(f"Alternate project resource changed: {relative}.")
    return _Asset(relative, size, digest.hexdigest())


def _case_map(project):
    mapping = {}
    for path in project.resources:
        folded = path.casefold()
        if folded in mapping and mapping[folded] != path:
            raise ProjectError(f"Case-colliding project resource: {path}.")
        mapping[folded] = path
    return mapping


def _same_if_present(root, inventory, asset):
    found = inventory.get(asset.relative.casefold())
    if found is None:
        return False
    if found != asset.relative:
        raise ProjectError(f"Alternate project resource has conflicting case: {asset.relative}.")
    if _fingerprint(root, found) != asset:
        raise ProjectError(f"Alternate project resource conflicts with primary bytes: {found}.")
    return True


def _geometry_names(root, items):
    names = set()
    for obj in items:
        key = f"resource/models/{obj.model}.gm"
        if key in names:
            continue
        names.add(key)
        _plain_path(root/key)
        textures, _ = gm_info(root/key)
        for texture in textures:
            if (validate_resource(texture) != texture or not texture.startswith("resource/textures/")
                    or texture.count("/") != 2 or not texture.endswith(".dds")):
                raise ProjectError(f"Alternate project supports only direct authored DDS textures: {texture}.")
            names.add(texture)
            if len(names) > _COUNT:
                raise ProjectError("Alternate project resource count exceeds the preview limit.")
    return names



def read_alternate_project(primary, directory, output_path):
    _require_static(primary)
    root = Path(directory).absolute()
    _plain_path(root, directory=True)
    root = root.resolve()
    target = Path(output_path).absolute().resolve()
    if root == primary.root or root.is_relative_to(primary.root) or primary.root.is_relative_to(root):
        raise ProjectError("Choose a separate non-nested alternate project.")
    if target.is_relative_to(root):
        raise ProjectError("Choose an output path outside the alternate project.")
    try:
        alternate = Project(root)
        _require_static(alternate)
        if alternate.extension:
            raise ProjectError("The alternate project must have no project script extension.")
        require_preflight(scene_preflight(alternate), operation="alternate project preview")
        if tuple(alternate.objects) == tuple(primary.objects):
            raise ProjectError("The alternate project has the same objects as the primary scene.")
        names = _geometry_names(root, alternate.objects)
        inventory = _case_map(alternate)
        assets = []
        shared = set()
        total = 0
        base = _case_map(primary)
        for path in sorted(names):
            if inventory.get(path.casefold()) != path:
                raise ProjectError(f"Alternate resource path must have exact authored spelling: {path}.")
            size = _plain_path(root/path).st_size
            if total + size > _TOTAL:
                raise ProjectError("Alternate project resources exceed the preview byte limit.")
            asset = _fingerprint(root, path)
            total += asset.size
            if _same_if_present(primary.root, base, asset):
                shared.add(path)
            assets.append(asset)
        _check_scene(root, alternate.saved_data)
        return AlternateProject(root, primary.root, alternate.saved_data, tuple(alternate.objects), tuple(assets), frozenset(shared))
    except (OSError, ValueError, struct.error) as error:
        raise ProjectError(f"Alternate project preview preflight failed: {error}") from error


def _check_scene(root, reviewed):
    path = root / SCENE
    _plain_path(path)
    with path.open("rb") as stream:
        if stream.read(len(reviewed)+1) != reviewed:
            raise ProjectError("Saved alternate scene changed during preview review.")


def materialize_alternate_project(stage, plan):
    # A caller supplies only the ordinary temporary project copy. Never merge
    # directly into either editable project. The launch profile does not
    # exist until this exact closure has been staged and validated.
    copy = Project(stage)
    if any(copy.root.is_relative_to(root) for root in (plan.root, plan.primary_root)):
        raise ProjectError("Alternate staging requires a detached destination.")
    _check_scene(plan.root, plan.saved_scene)
    base = _case_map(copy)
    for asset in plan.assets:
        reuse = _same_if_present(stage, base, asset)
        if reuse:
            if _fingerprint(plan.root, asset.relative) != asset:
                raise ProjectError(f"Alternate project resource changed: {asset.relative}.")
        else:
            target = stage / asset.relative
            target.parent.mkdir(parents=True, exist_ok=True)
            _plain_path(target.parent, directory=True)
            with target.open("xb") as stream:
                if _fingerprint(plan.root, asset.relative, output=stream) != asset:
                    raise ProjectError(f"Alternate project resource changed: {asset.relative}.")
    _check_scene(plan.root, plan.saved_scene)
    if _geometry_names(stage, plan.items) != {asset.relative for asset in plan.assets}:
        raise ProjectError("Staged alternate geometry no longer matches the reviewed resource closure.")
    return materialize_pair(stage, plan.items)


def require_alternate_export_revision(plan):
    # Called only in the short guarded publication window. Both source
    # writers are locked by services; no relocation or asset copy here.
    _check_scene(plan.root, plan.saved_scene)
    source = Project(plan.root)
    _require_static(source)
    if source.extension:
        raise ProjectError("Alternate project gained a script extension after export review.")
    if source.saved_data != plan.saved_scene:
        raise ProjectError("Saved alternate scene changed during export review.")
    if _geometry_names(plan.root, plan.items) != {asset.relative for asset in plan.assets}:
        raise ProjectError("Alternate geometry closure changed during export review.")
    alternate = _case_map(source)
    primary = _case_map(Project(plan.primary_root))
    for asset in plan.assets:
        path = asset.relative
        if alternate.get(path.casefold()) != path or _fingerprint(plan.root, path) != asset:
            raise ProjectError(f"Alternate project resource changed during export: {path}.")
        if _same_if_present(plan.primary_root, primary, asset) != (path in plan.shared):
            raise ProjectError(f"Primary resource sharing changed during export: {path}.")
