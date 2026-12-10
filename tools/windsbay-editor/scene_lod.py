"""One optional, render-only LOD binding for the stock native scene."""
from dataclasses import replace
import math
from pathlib import Path

from project_model import (
    BASENAME, EXTENSION, MANIFEST, ProjectError, check_version, exact_fields,
    existing, json_bytes, locked_project, read_json, replace_bytes, require_plain,
)
from resource_index import gm_info

LOD_PATH = "resource/environment/windsbay.lod.json"


def model_path(model):
    return f"resource/models/{model}.gm"


def _validate(root, doc, objects, *, actions=None, npc=None):
    check_version(doc, "lodSchemaVersion")
    exact_fields(doc, {"lodSchemaVersion", "object", "farModel", "distance", "hysteresis"}, LOD_PATH)
    if any(type(doc[k]) is not str or not BASENAME.fullmatch(doc[k]) for k in ("object", "farModel")):
        raise ProjectError("Use exact stock scene object and GM model IDs.")
    du, h = doc["distance"], doc["hysteresis"]
    if (type(du) not in (int,float) or not 1 <= du <= 300 or
            type(h) not in (int,float) or not .1 <= h <= min(25, du/2)):
        raise ProjectError("LOD distance needs 1..300 units and hysteresis .1..min(25, distance/2).")
    # Swapping a render-only proxy is not a collision or clip component update.
    found = [(i, o) for i,o in enumerate(objects) if o.id == doc["object"]]
    if len(found) != 1:
        raise ProjectError("LOD target must be an existing exact scene object.")
    index, obj = found[0]
    if obj.clip or obj.scale != 1 or obj.model.casefold() == doc["farModel"].casefold():
        raise ProjectError("LOD needs distinct GM models and a unit-scale static object without a clip.")
    from scene_triggers import read_scene_triggers
    from scene_actions import read_scene_actions
    from npc_scene_actions import read_npc_actions
    if actions is None:
        actions = read_scene_actions(root, read_scene_triggers(root), objects)
    if npc is None:
        npc = read_npc_actions(root, objects)
    if any(row["object"] == obj.id for row in (*actions, *npc)):
        raise ProjectError("A moved object cannot use the static LOD proxy.")
    if existing(root/EXTENSION) or read_json(root/MANIFEST)[0].get("entry") != "editor_scene.c":
        raise ProjectError("LOD is available for the stock editor entry without a project extension.")
    from scene_input import read_input, runtime_input_script
    runtime_input_script(root, read_input(root) or
                         {"inputSchemaVersion":1,"interact":"E","forward":"W"})
    world = root/"program/editor_world.c"
    require_plain(world)
    if world.stat().st_size > 64*1024:
        raise ProjectError("LOD requires the supported stock renderer script.")
    stock = Path(__file__).with_name("template")/"program/editor_world.c"
    source = world.read_text(encoding="utf-8-sig")
    from scene_camera import _AUTHORED_VIEW, _DEFAULT_GLOBALS, _DEFAULT_VIEW, _MARKED_GLOBALS
    if source.count(_AUTHORED_VIEW) == 1 and len(_MARKED_GLOBALS.findall(source)) == 1:
        source = _MARKED_GLOBALS.sub(_DEFAULT_GLOBALS, source).replace(_AUTHORED_VIEW, _DEFAULT_VIEW)
    if source != stock.read_text(encoding="utf-8-sig"):
        raise ProjectError("LOD requires the supported stock renderer script.")
    require_plain(root/"resource",directory=True)
    require_plain(root/"resource/models",directory=True)
    from scene_bsp import gm_declares_bsp
    counts = []
    for role, model in (("near", obj.model), ("far", doc["farModel"])):
        path = root/model_path(model)
        require_plain(path)
        _, meta=gm_info(path)
        # Stock rendering and ordinary BSP queries share layer 1. Swapping
        # either collision-bearing model also changes physical contact.
        if gm_declares_bsp(path):
            raise ProjectError(f"Render-only LOD for {obj.id} cannot use {role} model {model} with BSP. "
                               "Use visual-only models, or remove LOD to keep the base collider.")
        counts.append(meta["triangles"])
    if not 0 < counts[1] < counts[0]:
        raise ProjectError("The distant model must have fewer triangles than its near model.")
    if obj.material:
        # Keep the original unbound workflow and allow only the same proven
        # native v1 diffuse contract on both static render geometries.
        from material_profiles import remap_gm
        from scene_bindings import binding_path, validate_material_definition
        data = read_json(root / binding_path("material", obj.material))[0]
        _, diffuse, _, _ = validate_material_definition(root, obj.material, data)
        if diffuse is None:
            raise ProjectError("A material-bound LOD requires a native v1 Low/High diffuse material.")
        for model in (obj.model, doc["farModel"]):
            path = root / model_path(model)
            if path.stat().st_size > 64 * 1024 * 1024:
                raise ProjectError(f"Invalid GM size for material LOD alias: {model}")
            remap_gm(path.read_bytes(), diffuse["low"])
    return doc,index,obj,tuple(counts)


def read_lod(root, objects, *, actions=None, npc=None):
    path = root/LOD_PATH
    if existing(path.parent):
        require_plain(root/"resource", directory=True)
        require_plain(path.parent, directory=True)
    if not existing(path):
        return None
    return _validate(root,read_json(path)[0],objects,actions=actions,npc=npc)


def configure_lod(project, doc):
    path = project.root/LOD_PATH
    with locked_project(project.root):
        saved = type(project)(project.root)
        saved.require_editable()
        if doc is None:
            if existing(path):
                require_plain(saved.root/"resource",directory=True)
                require_plain(path.parent,directory=True)
                require_plain(path)
                path.unlink()
            return {"enabled": False}
        _,_,_,counts = _validate(saved.root,doc,saved.objects)
        require_plain(saved.root/"resource",directory=True)
        path.parent.mkdir(exist_ok=True)
        require_plain(path.parent,directory=True)
        had=existing(path)
        if had:
            require_plain(path)
        raw=json_bytes(doc)
        if not had or path.read_bytes()!=raw:
            replace_bytes(path,raw,exclusive=not had)
    return {"enabled":True,"descriptor":doc,"triangles":{"near":counts[0],"far":counts[1]}}


def lod_material_proxy(binding):
    doc, _, obj, _ = binding
    return replace(obj, model=doc["farModel"]) if obj.material else None


def lod_calls(binding, aliases, describe):
    doc,index,obj,(near,far)=binding
    enter=doc["distance"]+doc["hysteresis"]
    leave=doc["distance"]-doc["hysteresis"]
    args = ", ".join(f"{n:.8f}" for n in (obj.x,obj.y,obj.z,math.radians(obj.yaw),enter*enter,leave*leave))
    model = aliases.get((obj.material, doc["farModel"]), doc["farModel"])
    technique = describe(obj)[0] if obj.material else "WindsBayQuay"
    return [
        f'    WBEditorBindLod({index}, "{obj.id}", "{model}", {args}, {near}, {far}, "{technique}");',
        '    SetEventHandler("frame", "WBEditorTickLod", 0);',
    ]


LOD_RUNTIME = """
object wbLodFar;
int wbLodReady;
int wbLodShowingFar;
int wbLodIndex;
int wbLodNearTriangles;
int wbLodFarTriangles;
string wbLodId;
float wbLodX;
float wbLodZ;
float wbLodOuter2;
float wbLodInner2;

void WBEditorBindLod(int index, string id, string model, float x, float y, float z,
    float yaw, float outer2, float inner2, int nearTriangles, int farTriangles, string technique)
{
    float c;
    float s;
    // Do not change any near layer until the alternate is valid. Both models
    // share the authored pose. The editor verifies that neither has BSP.
    wbLodShowingFar = 0;
    wbLodReady = 0;
    if (CreateEntity(&wbLodFar, "modelr") == 0) return;
    if (SendMessage(&wbLodFar, "ls", 20500, model) == 0)
    {
        DeleteClass(wbLodFar);
        Trace("WB_EDITOR_LOD unavailable id=" + id + " keep=near");
        return;
    }
    SendMessage(&wbLodFar, "ls", 20510, technique);
    c = cos(yaw);
    s = sin(yaw);
    SendMessage(&wbLodFar, "lffffffffffff", 20506, x, y, z,
        c, 0.0, 0.0 - s, 0.0, 1.0, 0.0, s, 0.0, c);
    wbLodX = x;
    wbLodZ = z;
    wbLodId = id;
    wbLodIndex = index;
    wbLodOuter2 = outer2;
    wbLodInner2 = inner2;
    wbLodNearTriangles = nearTriangles;
    wbLodFarTriangles = farTriangles;
    wbLodReady = 1;
    Trace("WB_EDITOR_LOD ready id=" + id + " asset_triangles=" + nearTriangles + "/" + farTriangles);
}

void WBEditorTickLod()
{
    float x;
    float z;
    float distance2;
    if (wbLodReady == 0) return;
    x = editorViewX - wbLodX;
    z = editorViewZ - wbLodZ;
    distance2 = x * x + z * z;
    if (wbLodShowingFar == 0 && distance2 >= wbLodOuter2)
    {
        LayerDelObject(1, &editorEntities[wbLodIndex]);
        LayerAddObject(1, &wbLodFar, 100);
        wbLodShowingFar = 1;
        Trace("WB_EDITOR_LOD far id=" + wbLodId + " asset_triangles=" + wbLodFarTriangles);
        return;
    }
    if (wbLodShowingFar != 0 && distance2 <= wbLodInner2)
    {
        LayerDelObject(1, &wbLodFar);
        LayerAddObject(1, &editorEntities[wbLodIndex], 100);
        wbLodShowingFar = 0;
        Trace("WB_EDITOR_LOD near id=" + wbLodId + " asset_triangles=" + wbLodNearTriangles);
    }
}

void WBEditorUnloadLod()
{
    if (wbLodReady != 0) DeleteClass(wbLodFar);
    wbLodReady = 0;
    wbLodShowingFar = 0;
}
"""

