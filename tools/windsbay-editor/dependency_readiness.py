"""Explain failures in one saved stock scene; never build a partial Project."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import struct

from dds_validation import dds_file_info
from material_profiles import measure_diffuse
from project_export import _plain_path
from project_model import (
    MANIFEST, SCENE, Project, ProjectError, existing, read_json,
    read_project_header, read_scene_placements, validate_resource,
)
from resource_index import gm_info
from scene_audio import AUDIO_PATH, scene_audio_issues
from scene_bindings import (
    MASK50_TECHNIQUE, binding_path, clip_references, material_references, validate_material_effect,
)
from scene_clip_transitions import TRANSITION_PATH, read_rows, resolve_transitions
from scene_preflight import scene_preflight
from scene_triggers import read_scene_triggers

_ERRORS = (OSError, ValueError, TypeError, KeyError, struct.error)
_MAX_ISSUES = 512


@dataclass(frozen=True)
class _SceneSnapshot:
    root: Path
    required: frozenset
    objects: tuple
    editable: bool = True


def _node(kind, resource, **context):
    return {"kind": kind, "resource": resource, **context}


def _diagnose(snapshot):
    root, objects = snapshot.root, snapshot.objects
    issues = []
    omitted = 0

    def add(owner, chain, code, error):
        nonlocal omitted
        if len(issues) >= _MAX_ISSUES:
            omitted += 1
            return
        detail = str(error).replace(str(root) + "\\", "").replace(str(root) + "/", "")
        issues.append({"object": owner, "resource": chain[-1]["resource"],
                       "code": code, "detail": detail, "chain": chain})

    @lru_cache(maxsize=2048)
    def accessible(resource):
        try:
            if validate_resource(resource) != resource:
                raise ProjectError("Resource reference is not canonical.")
            _plain_path(root / resource)
        except FileNotFoundError:
            return "missing", "Referenced resource is missing."
        except _ERRORS as error:
            return "unavailable", str(error)
        return None

    def check(owner, chain):
        if problem := accessible(chain[-1]["resource"]):
            add(owner, chain, *problem)
            return False
        return True

    @lru_cache(maxsize=1024)
    def mesh(relative):
        try:
            return tuple(dict.fromkeys(gm_info(root / relative)[0])), None
        except _ERRORS as error:
            return (), str(error)

    @lru_cache(maxsize=1024)
    def embedded_dds(texture):
        try:
            dds_file_info(root / texture)
            return None
        except _ERRORS as error:
            return str(error)

    def geometry(owner, chain):
        if not check(owner, chain):
            return
        textures, error = mesh(chain[-1]["resource"])
        if error is not None:
            add(owner, chain, "invalid-gm", error)
            return
        for texture in textures:
            end = chain + [_node("model-texture", texture)]
            if check(owner, end) and texture.casefold().endswith(".dds"):
                if problem := embedded_dds(texture):
                    add(owner, end, "invalid-dds", problem)

    @lru_cache(maxsize=64)
    def material_shape(name):
        return material_references(name, read_json(root / binding_path("material", name))[0])

    @lru_cache(maxsize=64)
    def material_effect(relative, technique):
        validate_material_effect(root, relative, technique)

    @lru_cache(maxsize=128)
    def diffuse(profile, relative, masked):
        return measure_diffuse(root, profile, relative, alpha_mask=masked)

    def material(owner, name):
        path = binding_path("material", name)
        chain = [_node("scene-placement", SCENE, id=owner), _node("bound-material", path, id=name)]
        if not check(owner, chain):
            return
        try:
            technique, profiles, effect = material_shape(name)
        except _ERRORS as error:
            add(owner, chain, "invalid-material", error)
            return
        fx = chain + [_node("material-effect", effect, technique=technique)]
        if check(owner, fx):
            try:
                material_effect(effect, technique)
            except _ERRORS as error:
                add(owner, fx, "invalid-effect", error)
        masked = technique.casefold() == MASK50_TECHNIQUE
        if masked and not profiles:
            add(owner, chain, "missing-diffuse-profiles",
                "WindsBayMask50 needs low and high BC3 diffuse textures.")
        measurements = {}
        for profile, relative in sorted((profiles or {}).items()):
            child = chain + [_node("diffuse-profile", relative, profile=profile)]
            if check(owner, child):
                try:
                    measurements[profile] = diffuse(profile, relative, masked)
                except _ERRORS as error:
                    add(owner, child, "invalid-diffuse", error)
        if len(measurements) == 2 and not all(
                a < b for a,b in zip(measurements["low"], measurements["high"], strict=True)):
            add(owner, chain, "invalid-profile-order", "Low DDS must have smaller width and height than high.")

    @lru_cache(maxsize=128)
    def clip_shape(name):
        path = binding_path("clip", name)
        if problem := accessible(path):
            raise ProjectError(problem[1])
        return clip_references(name, read_json(root / path)[0])

    def clip(owner, name, parents, kind):
        chain = parents + [_node(kind, binding_path("clip", name), id=name)]
        if not check(owner, chain):
            return
        try:
            frames, _, _, _, rig = clip_shape(name)
        except _ERRORS as error:
            add(owner, chain, "invalid-clip", error)
            return
        for i, frame in enumerate(frames):
            geometry(owner, chain + [_node("clip-frame", f"resource/models/{frame}.gm", index=i)])
        if rig:
            check(owner, chain + [_node("clip-rig", rig[0], animation=rig[1])])

    for resource in sorted(snapshot.required):
        chain = [_node("project-manifest", MANIFEST), _node("declared-resource", resource)]
        if resource.startswith("resource/models/") and resource.endswith(".gm"):
            geometry(None,chain)
        else:
            check(None, chain)

    for item in objects:
        chain = [_node("scene-placement", SCENE, id=item.id)]
        geometry(item.id, chain + [_node("base-model", f"resource/models/{item.model}.gm")])
        if item.material:
            material(item.id, item.material)
        if item.clip:
            clip(item.id, item.clip, chain, "bound-clip")

    def describe_events(item):
        frames, fps, events, patrol, _ = clip_shape(item.clip)
        return None, frames, fps, events, patrol, set()

    try:
        triggers = read_scene_triggers(root)
    except _ERRORS:
        # Keep the original strict preflight's descriptor error. No guessing
        # at references inside a structurally invalid trigger descriptor.
        return issues, omitted
    transitions = {}
    try:
        rows = read_rows(root)
    except _ERRORS:
        rows = ()
    for row in rows:
        owner = row["object"]
        def shape_if_available(item):
            try:
                return describe_events(item)
            except _ERRORS:
                return None, (), 0, (), None, set()
        try:
            declared = resolve_transitions(root, objects, zones=triggers, rows=(row,),
                                           describe=shape_if_available)
        except _ERRORS:
            continue  # Strict validation still reports the invalid transition.
        if owner in declared:
            chain = [_node("scene-placement", SCENE, id=owner),
                     _node("clip-transition", TRANSITION_PATH, trigger=row.get("trigger"))]
            clip(owner, row["alternate"], chain, "alternate-clip")
            try:
                transitions.update(resolve_transitions(root, objects, zones=triggers, rows=(row,),
                                                       describe=describe_events))
            except _ERRORS:
                pass  # No event ownership is inferred from unreadable clip metadata.
    try:
        audio = scene_audio_issues(root, triggers, objects, describe=describe_events, transitions=transitions)
    except _ERRORS:
        audio = ()
    for problem in audio:
        if problem.get("kind") != "audio-wav":
            continue  # Report real files, not an asserted event in malformed author data.
        owner = problem.get("object")
        event, trigger, phase = (problem.get(k) for k in ("event","trigger","phase"))
        chain = ([_node("scene-placement", SCENE, id=owner),
                  _node("clip-audio-cue", AUDIO_PATH, event=event)] if owner
                 else [_node("trigger-audio-cue", AUDIO_PATH, trigger=trigger, phase=phase)])
        chain.append(_node("pcm-wav", problem["resource"]))
        actual = accessible(problem["resource"])
        add(owner, chain, actual[0] if actual else "invalid-wav", problem["detail"])
    return issues, omitted


def check_scene_dependencies(path):
    root = Path(path).absolute()
    _plain_path(root, directory=True)
    root = root.resolve()
    # Scripts-only projects retain their existing contract, not invented v1 data.
    if not existing(root / SCENE):
        return scene_preflight(Project(root))
    _, required, _ = read_project_header(root)
    objects, saved = read_scene_placements(root)
    snapshot = _SceneSnapshot(root, frozenset(required), tuple(objects))
    strict = scene_preflight(snapshot)
    issues, omitted = _diagnose(snapshot)
    if read_scene_placements(root)[1] != saved:
        raise ProjectError("Saved scene changed while diagnosing; run check-scene again.")
    # Keep the normal Project gate, including extension and resource-tree
    # validation, for a clean success. Never supply the snapshot to export.
    if strict["ok"] and not issues:
        Project(root)
    ok = strict["ok"] and not issues and not omitted
    return {**strict, "ok": ok, "exitCode": int(not ok),
            "dependencyIssues": issues, "additionalDependencyIssueCount": omitted}

