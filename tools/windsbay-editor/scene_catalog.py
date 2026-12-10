"""Catalog of existing saved static v1 scenes over one stock resource root."""
from dataclasses import dataclass
from hashlib import sha256
import math
from pathlib import Path
import re

from placement_fork import _stock_source
from project_export import _plain_path
from project_model import MANIFEST, SCENE, Project, ProjectError, existing, json_bytes
from resource_index import gm_info
from scene_pair import _preflight_alternate, _require_static, read_alternate
from scene_preflight import require_preflight, scene_preflight
from scene_resource_compare import _Fingerprints

_FOLDER = "resource/windsbay-scene-catalog"
_RUNTIME = Path(__file__).with_name("scene_catalog_runtime.c")
_NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")


@dataclass(frozen=True)
class Snapshot:
    name: str
    path: Path
    sha: str
    items: tuple


@dataclass(frozen=True)
class Catalog:
    snapshots: tuple
    assets: dict


def _snapshot_sha(path):
    if _plain_path(path).st_size > 128*1024:
        raise ProjectError("Saved catalog scene exceeds 128 KiB.")
    with path.open("rb") as stream:
        raw = stream.read(128*1024+1)
    if len(raw)>128*1024:
        raise ProjectError("Saved catalog scene exceeds 128 KiB.")
    return sha256(raw).hexdigest()


def _scene_objects(primary,snapshots):
    return (*primary,*(item for snap in snapshots for item in snap.items))


def _assets(root, objects):
    names = {f"resource/models/{item.model}.gm" for item in objects}
    for model in tuple(sorted(names)):
        path=root/model
        _plain_path(path)
        textures,_=gm_info(path)
        names.update(textures)
    if len(names)>640 or len({n.casefold() for n in names})!=len(names):
        raise ProjectError("Catalog resource closure is too large or ambiguous.")
    reader=_Fingerprints(root)
    return {path:reader.read(path) for path in sorted(names)}


def read_catalog(project, scenes):
    _require_static(project)
    _stock_source(project)
    root=project.root
    if existing(root/_FOLDER):
        raise ProjectError("Catalog resource directory is reserved; use the original saved authoring project.")
    if not 2 <= len(scenes) <= 7:
        raise ProjectError("Choose 2-7 additional saved static v1 scenes for the catalog.")
    seen={"primary"}
    seen_paths=set()
    seen_layouts={tuple(project.objects)}
    snapshots=[]
    for name,file in scenes:
        if not isinstance(name,str) or not _NAME.fullmatch(name) or name in seen:
            raise ProjectError("Choose distinct lowercase catalog names; primary is reserved.")
        path=Path(file).absolute()
        _plain_path(path)
        path=path.resolve()
        if not path.is_relative_to(root) or path in seen_paths:
            raise ProjectError("Use distinct saved v1 snapshot files inside the shared project root.")
        digest=_snapshot_sha(path)
        items=read_alternate(project,path)
        if _snapshot_sha(path)!=digest:
            raise ProjectError("Saved catalog snapshot changed during review.")
        if items in seen_layouts:
            raise ProjectError("Catalog snapshots must have distinct saved placements.")
        snapshots.append(Snapshot(name,path,digest,items))
        seen.add(name);seen_paths.add(path);seen_layouts.add(items)
    plan=Catalog(tuple(snapshots),_assets(root,_scene_objects(project.objects,snapshots)))
    require_catalog_revision(project,plan)
    return plan


def require_catalog_revision(project, plan):
    _stock_source(project)
    if project.dirty or _snapshot_sha(project.root/SCENE)!=sha256(project.saved_data).hexdigest():
        raise ProjectError("Saved primary scene changed during catalog preparation.")
    if any(_snapshot_sha(s.path)!=s.sha for s in plan.snapshots):
        raise ProjectError("Saved catalog snapshot changed during preparation.")
    if _assets(project.root,_scene_objects(project.objects,plan.snapshots))!=plan.assets:
        raise ProjectError("A catalog resource changed during preparation.")


def _build(index, items):
    lines=[f"int WBCatalogBuild{index}()","{"]
    for item in items:
        numbers=(item.x,item.y,item.z,math.radians(item.yaw),item.scale)
        args=", ".join(f"{n:.8f}" for n in numbers)
        lines.append(f'    if (WBCatalogStageObject("{item.id}", "{item.model}", {args}) == 0) return 0;')
    return "\n".join([*lines,"    return 1;","}"])


def _generate(primary,plan):
    rows=[("primary",primary),*((s.name,s.items) for s in plan.snapshots)]
    builds=[_build(i,objects) for i,(_,objects) in enumerate(rows,1)]
    generated=[
        "string WBCatalogName(int index)\n{\n"+
        "\n".join(f'    if (index == {i}) return "{name}";' for i,(name,_) in enumerate(rows,1))+
        '\n    return "";\n}',
        "int WBCatalogIndex(string name)\n{\n"+
        "\n".join(f'    if (name == "{name}") return {i};' for i,(name,_) in enumerate(rows,1))+
        "\n    return 0;\n}",
        "int WBCatalogBuild(int index)\n{\n"+
        "\n".join(f"    if (index == {i}) return WBCatalogBuild{i}();" for i in range(1,len(rows)+1))+
        "\n    return 0;\n}",
        f"int WBCatalogSize() {{ return {len(rows)}; }}",
    ]
    text=_RUNTIME.read_text(encoding="ascii")
    marker="// WB_CATALOG_LISTS"
    if text.count(marker)!=1:
        raise ProjectError("Invalid catalog script generation marker.")
    return text.replace(marker,"\n\n".join([*builds,*generated]))


def materialize_catalog(stage, plan):
    staged=Project(stage)
    _require_static(staged)
    folder=stage/_FOLDER
    if existing(folder):
        raise ProjectError("Reserved catalog staging folder is already in use.")
    require_preflight(scene_preflight(staged))
    for snap in plan.snapshots:
        _preflight_alternate(staged,snap.items)
    if _assets(stage,_scene_objects(staged.objects,plan.snapshots))!=plan.assets:
        raise ProjectError("Staged catalog assets differ from the reviewed shared resources.")
    folder.mkdir()
    required=staged.required|set(plan.assets)
    signatures={}
    for snap in plan.snapshots:
        member=f"{_FOLDER}/{snap.name}.scene.json"
        raw=json_bytes(dict(sceneSchemaVersion=1,objects=[item.as_data() for item in snap.items]))
        (stage/member).write_bytes(raw)
        required.add(member)
        signatures[snap.name]=sha256(raw).hexdigest()
    (stage/MANIFEST).write_bytes(json_bytes({**staged.manifest,"requiredResources":sorted(required)}))
    (stage/"program/editor_objects.c").write_text(_generate(staged.objects,plan),encoding="ascii",newline="\n")
    return signatures

