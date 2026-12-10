"""Apply a reviewed stock group variant to matching saved placements only."""
from contextlib import nullcontext
from copy import copy
from hashlib import sha256
import os
import re

from placement_fork import _stock_source
from project_export import _plain_path
from project_model import (
    BASENAME, EXTENSION, MANIFEST, SCENE, ProjectError, existing, json_bytes,
    locked_project, replace_bytes,
)
from scene_groups import group_name, place_group_series, read_group, relative_path
from scene_resource_compare import _Fingerprints, _scene_assets
from scene_actions import ACTION_PATH
from scene_audio import AUDIO_PATH
from scene_camera import CAMERA_PATH
from scene_clip_transitions import TRANSITION_PATH
from scene_input import INPUT_PATH
from scene_lighting import LIGHTING_PATH
from scene_lod import LOD_PATH
from npc_scene_actions import NPC_ACTION_PATH
from scene_triggers import OBSERVER_PATH, TRIGGER_PATH

_CONFIG = (
    SCENE, MANIFEST, EXTENSION, "engine.ini", ACTION_PATH, AUDIO_PATH, CAMERA_PATH,
    TRANSITION_PATH, INPUT_PATH, LIGHTING_PATH, LOD_PATH, NPC_ACTION_PATH, OBSERVER_PATH,
    TRIGGER_PATH, *(f"program/editor_{part}.c" for part in
                    ("check","environment","extension","objects","scene","world")),
)


def _fingerprint(root, paths, optional=()):
    reader = _Fingerprints(root)
    return {name: None if name in optional and not existing(root/name) else reader.read(name)
            for name in sorted(paths)}


def _preimages(project, before, after):
    paths = before,after
    root = project.root
    state = _fingerprint(root,set(_CONFIG)|set(paths),optional=set(_CONFIG)-{SCENE,MANIFEST,"engine.ini"})
    if project.dirty or project.saved_data is None or state[SCENE]["sha256"] != sha256(project.saved_data).hexdigest():
        raise ProjectError("Saved scene or its in-memory revision changed. Reload before reviewing the group.")
    return state


def apply_variant(project, before, after, prefix, position, yaw, scale, *, dry_run, expected_plan=None):
    project.require_editable()
    if dry_run == (expected_plan is not None):
        raise ProjectError("Choose dry run or supply the previously reviewed variant plan SHA-256.")
    if expected_plan is not None and not re.fullmatch(r"[a-fA-F0-9]{64}",expected_plan):
        raise ProjectError("Expected the variant plan SHA-256 (64 hexadecimal digits).")
    if before == after:
        raise ProjectError("Choose two distinct group templates.")
    if type(prefix) is not str or len(prefix)>40 or not BASENAME.fullmatch(prefix):
        raise ProjectError("Use the exact original group instance prefix.")
    root = project.root
    old_path,new_path = relative_path(before),relative_path(after)
    with (nullcontext() if dry_run else locked_project(root)):
        _stock_source(project)
        state = _preimages(project,old_path,new_path)
        _,original,_ = read_group(root/old_path)
        _,variant,_ = read_group(root/new_path)
        if tuple(item.id for item in original) != tuple(item.id for item in variant):
            raise ProjectError("Both templates must use the same exact ordered member IDs.")
        targets = {group_name(prefix,item.id) for item in original}
        actual = {item.id:item for item in project.objects if item.id in targets}
        if set(actual) != targets:
            raise ProjectError("One or more exact stock instance IDs are missing. No group was changed.")
        # Token/prefix alone is not provenance: prove every placement against
        # the previous template and the owner-supplied original parameters.
        sandbox = copy(project)
        sandbox.objects = [item for item in project.objects if item.id not in targets]
        placement = ((prefix,position,yaw,scale),)
        previous = place_group_series(sandbox,before,placement,dry_run=True)
        proposed = place_group_series(sandbox,after,placement,dry_run=True)
        for item in previous:
            if actual[item.id] != item:
                raise ProjectError(f"Existing placement {item.id} differs from the original template; "
                                   "manual edits were not overwritten.")
        a,b = previous[0],proposed[0]
        if (a.x,a.y,a.z,a.yaw) != (b.x,b.y,b.z,b.yaw):
            raise ProjectError("Variant changes the anchor position or heading; review a new placement instead.")
        mapping = {item.id:item for item in proposed}
        prospective = copy(project)
        prospective.objects = [mapping.get(item.id,item) for item in project.objects]
        changed = tuple(previous) != tuple(proposed)
        data = json_bytes(prospective.scene_data()) if changed else project.saved_data
        prospective.saved_data = data
        prospective.saved_objects = tuple(prospective.objects)
        # Reuse the stock runtime-asset closure and preflight for both states,
        # including textures, audio, LOD and complete authored clip bindings.
        paths = set(_scene_assets(project))|set(_scene_assets(prospective))
        if len(paths)>640 or len({p.casefold() for p in paths})!=len(paths):
            raise ProjectError("Combined reviewed runtime closure is too large or ambiguous.")
        assets = _fingerprint(root,paths)
        plan = dict(operation="apply-group-variant",projectId=project.id,
                    projectRootSHA256=sha256(os.path.normcase(str(root)).encode()).hexdigest(),
                    fromTemplate=old_path,toTemplate=new_path, prefix=prefix,
                    anchor=a.id,position=list(position),yaw=yaw,scale=scale,
                    beforeSceneSHA256=state[SCENE]["sha256"],afterSceneSHA256=sha256(data).hexdigest(),
                    inputSHA256=sha256(json_bytes({"configuration":state,"assets":assets})).hexdigest(),
                    changed=changed,members=[{"id":left.id,"before":left.as_data(),"after":right.as_data()}
                                             for left,right in zip(previous,proposed,strict=True)])
        digest = sha256(json_bytes(plan)).hexdigest()
        if expected_plan is not None and expected_plan.lower() != digest:
            raise ProjectError("Variant plan SHA-256 differs; review the new dry run.")
        if _preimages(project,old_path,new_path) != state or _fingerprint(root,paths) != assets:
            raise ProjectError("Scene, template or runtime dependency changed during the variant review.")
        if changed and not dry_run:
            _plain_path(root/SCENE)
            replace_bytes(root/SCENE,data)
    return {**plan,"planSHA256":digest,"saved":changed and not dry_run}

