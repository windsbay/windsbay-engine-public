"""Persistent authoring-only object ID sets, never used by native scene loading."""
import re

from project_model import (
    BASENAME, MAX_SCENE_OBJECTS, SCENE, ProjectError, check_version, existing,
    json_bytes, locked_project, read_json, replace_bytes, require_plain,
)


SELECTIONS="windsbay.selections.json"
_NAME=re.compile(r"[a-z][a-z0-9_-]{0,31}")
_MAX_SETS=32


def _check_name(name):
    if not isinstance(name,str) or not _NAME.fullmatch(name):
        raise ProjectError("Use a lowercase selection name of 1–32 Latin letters, digits, hyphens or underscores.")


def _check_ids(ids):
    if (not isinstance(ids,list) or not 1<=len(ids)<=MAX_SCENE_OBJECTS
            or any(not isinstance(ident,str) or not BASENAME.fullmatch(ident) for ident in ids)
            or len({ident.casefold() for ident in ids})!=len(ids)):
        raise ProjectError("A selection requires distinct explicit scene object IDs.")


def _read(project):
    project.require_editable()
    require_plain(project.root,directory=True)
    path=project.root/SELECTIONS
    if not existing(path):
        return {},False
    content,_=read_json(path)
    check_version(content,"selectionSchemaVersion")
    if set(content)!={"selectionSchemaVersion","selections"} or not isinstance(content["selections"],dict):
        raise ProjectError("Invalid editor selection file.")
    sets=content["selections"]
    if len(sets)>_MAX_SETS:
        raise ProjectError(f"An editor project supports up to {_MAX_SETS} saved selections.")
    for name,ids in sets.items():
        _check_name(name)
        _check_ids(ids)
    return sets,True


def _selection_info(project,name,ids):
    object_ids={item.id for item in project.objects}
    return {"name":name,"ids":ids,"missing":[ident for ident in ids if ident not in object_ids]}


def list_selections(project):
    sets,_=_read(project)
    return {"selections":[_selection_info(project,name,ids) for name,ids in sorted(sets.items())]}


def describe_selection(project,name):
    """Report one set against the current scene without using it as a batch target."""
    _check_name(name)
    sets,_=_read(project)
    if name not in sets:
        raise ProjectError(f"Unknown editor selection @{name}.")
    ids=sets[name]
    objects={obj.id:obj for obj in project.objects}
    missing=[]
    members=[]
    # Keep authored order and exact IDs: a renamed/missing placement must never
    # appear to be matched by model name or case-insensitive similarity.
    for ident in ids:
        obj=objects.get(ident)
        if obj is None:
            missing.append(ident)
            members.append({"id":ident,"status":"missing"})
        else:
            members.append({**obj.as_data(),"scale":obj.scale,"material":obj.material,
                            "clip":obj.clip,"status":"present"})
    return {"name":name,"ids":ids,"missing":missing,"ready":not missing,"members":members}


def _write(project,sets,*,was_present):
    body={"selectionSchemaVersion":1,"selections":dict(sorted(sets.items()))}
    # Only the sidecar is replaced; resources, scene JSON, and runtime output
    # stay untouched. New sidecars have exclusive publication.
    replace_bytes(project.root/SELECTIONS,json_bytes(body),exclusive=not was_present)


def save_selection(project,name,ids,*,allow_replace=False):
    project.require_editable()
    _check_name(name)
    ids=list(ids)
    _check_ids(ids)
    info=_selection_info(project,name,ids)
    if info["missing"]:
        raise ProjectError("Selection contains unknown object IDs: "+", ".join(info["missing"]))
    if project.dirty:
        raise ProjectError("Save the scene before creating or replacing a named selection.")
    with locked_project(project.root):
        scene=project.root/SCENE
        require_plain(scene)
        if scene.read_bytes()!=project.saved_data:
            raise ProjectError("Saved scene changed while saving a selection; reopen the project.")
        sets,was_present=_read(project)
        if sets.get(name)==ids:
            return {**info,"changed":False}
        if name in sets and not allow_replace:
            raise ProjectError(f"Selection @{name} already exists. Use --replace to change its membership.")
        if name not in sets and len(sets)==_MAX_SETS:
            raise ProjectError(f"An editor project supports up to {_MAX_SETS} saved selections.")
        _write(project,{**sets,name:ids},was_present=was_present)
    return {**info,"changed":True}


def rename_selection(project,name,new_name):
    """Rename only a sidecar key; unresolved members are retained as-is."""
    project.require_editable()
    _check_name(name)
    _check_name(new_name)
    with locked_project(project.root):
        sets,present=_read(project)
        if name not in sets:
            raise ProjectError(f"Unknown editor selection @{name}.")
        ids=sets[name]
        result={**_selection_info(project,new_name,ids),"previousName":name,"changed":name!=new_name}
        if name==new_name:
            return result
        if new_name in sets:
            raise ProjectError(f"Selection @{new_name} already exists; choose an unused name.")
        updated=sets.copy()
        del updated[name]
        updated[new_name]=ids
        _write(project,updated,was_present=present)
        return result


def remove_selection(project,name):
    """Remove a set, never its scene objects or the editor sidecar file itself."""
    project.require_editable()
    _check_name(name)
    with locked_project(project.root):
        sets,present=_read(project)
        if name not in sets:
            raise ProjectError(f"Unknown editor selection @{name}.")
        updated=sets.copy()
        ids=updated.pop(name)
        _write(project,updated,was_present=present)
        return {**_selection_info(project,name,ids),"removed":True}


def resolve_selection_ids(project,tokens):
    names=tuple(tokens)
    if not any(token.startswith("@") for token in names):
        return names
    # Resolve each use from one snapshot. Saved sets contain only literal IDs,
    # never nested references; do not silently drop stale or duplicate members.
    sets,_=_read(project)
    resolved=[]
    seen=set()
    for token in names:
        if token.startswith("@"):
            key=token[1:]
            _check_name(key)
            if key not in sets:
                raise ProjectError(f"Unknown editor selection @{key}.")
            info=_selection_info(project,key,sets[key])
            if info["missing"]:
                raise ProjectError(f"Selection @{key} is stale; missing object IDs: "+", ".join(info["missing"]))
            members=info["ids"]
        else:
            members=[token]
        for ident in members:
            if ident.casefold() in seen:
                raise ProjectError(f"Object {ident} appears more than once in the expanded selection.")
            seen.add(ident.casefold())
            resolved.append(ident)
    return tuple(resolved)
