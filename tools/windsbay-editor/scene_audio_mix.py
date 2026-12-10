"""Review and atomically rebalance existing v1 scene PCM cue gains."""
from contextlib import nullcontext
from hashlib import sha256
import os
import re

from placement_fork import _stock_source
from project_export import _plain_path
from project_model import (
    EXTENSION, MANIFEST, SCENE, ProjectError, existing, json_bytes, locked_project,
    read_json, replace_bytes,
)
from scene_audio import AUDIO_PATH, MAX_CUES, _validated, cue_key, read_scene_audio
from scene_clip_transitions import TRANSITION_PATH
from scene_input import INPUT_PATH
from scene_resource_compare import _Fingerprints, _scene_assets
from scene_triggers import TRIGGER_PATH, read_scene_triggers

_CONTEXT = (
    SCENE, MANIFEST, AUDIO_PATH,
    *(f"program/editor_{part}.c" for part in
      ("check","environment","extension","objects","scene","world")),
)
_OPTIONAL = (EXTENSION, TRIGGER_PATH, TRANSITION_PATH, INPUT_PATH)


def _requests(edges, clips):
    result = {}
    for kind, entries in (("edge",edges),("clip",clips)):
        for owner, event, gain_text in entries:
            key = kind,owner,event
            if key in result:
                raise ProjectError(f"Duplicate mix cue: {kind} {owner} {event}.")
            try:
                gain = float(gain_text)
            except (TypeError,ValueError,OverflowError) as error:
                raise ProjectError("PCM cue gain must be a number above zero and at most one.") from error
            if type(gain_text) is bool or not 0 < gain <= 1 or float(f"{gain:.8f}") == 0:
                raise ProjectError("PCM gain must be nonzero at stock runtime precision and at most one.")
            result[key] = gain
    if not 1 <= len(result) <= MAX_CUES:
        raise ProjectError(f"Choose between one and {MAX_CUES} existing PCM cues.")
    return result


def _fingerprint(root, assets=()):
    reader = _Fingerprints(root)
    return {path: None if path in _OPTIONAL and not existing(root/path) else reader.read(path)
            for path in sorted(set(_CONTEXT)|set(_OPTIONAL)|set(assets))}


def mix_scene_audio(project, edges=(), clips=(), *, dry_run, expected_plan=None):
    project.require_editable()
    if dry_run == (expected_plan is not None):
        raise ProjectError("Choose dry run or supply the previously reviewed mix plan SHA-256.")
    if expected_plan is not None and not re.fullmatch(r"[a-fA-F0-9]{64}",expected_plan):
        raise ProjectError("Expected the mix plan SHA-256 (64 hexadecimal digits).")
    wanted = _requests(edges,clips)
    root = project.root
    target = root/AUDIO_PATH
    with (nullcontext() if dry_run else locked_project(root)):
        _stock_source(project)
        if not existing(target):
            raise ProjectError("The scene has no saved PCM cues; bind them before mixing.")
        initial = _fingerprint(root)
        if project.dirty or project.saved_data is None or initial[SCENE]["sha256"] != sha256(project.saved_data).hexdigest():
            raise ProjectError("Saved scene or its in-memory revision changed; reopen before reviewing a mix.")
        zones = read_scene_triggers(root)
        current = {cue_key(row):row for row in read_scene_audio(root,zones,project.objects)}
        for kind,owner,event in wanted:
            if (kind,owner,event) not in current:
                raise ProjectError(f"No existing PCM cue for {kind} {owner} {event}; nothing was changed.")
        doc, raw = read_json(target)
        if sha256(raw).hexdigest() != initial[AUDIO_PATH]["sha256"]:
            raise ProjectError("PCM cue descriptor changed during review.")
        paths = _scene_assets(project)
        inputs = _fingerprint(root,paths)
        if any(inputs[k]!=v for k,v in initial.items()):
            raise ProjectError("Saved PCM inputs changed during review.")
        cues = [({**row,"gain":wanted[cue_key(row)]} if cue_key(row) in wanted else row)
                for row in doc["cues"]]
        _validated(root,cues,zones,project.objects)
        changed = any(current[k]["gain"] != gain for k,gain in wanted.items())
        data = json_bytes({**doc,"cues":cues}) if changed else raw
        plan = dict(operation="mix-scene-audio",projectId=project.id,
                    projectRootSHA256=sha256(os.path.normcase(str(root)).encode()).hexdigest(),
                    descriptor=AUDIO_PATH, beforeSHA256=sha256(raw).hexdigest(),
                    afterSHA256=sha256(data).hexdigest(),
                    reviewedInputSHA256=sha256(json_bytes(inputs)).hexdigest(),
                    changed=changed,
                    gains=[dict(kind=k[0], owner=k[1], eventOrPhase=k[2], wav=current[k]["wav"],
                                before=current[k]["gain"], after=wanted[k])
                           for k in sorted(wanted)])
        digest = sha256(json_bytes(plan)).hexdigest()
        if expected_plan is not None and expected_plan.lower() != digest:
            raise ProjectError("Mix plan SHA-256 differs; review the new dry run.")
        if _fingerprint(root,paths) != inputs:
            raise ProjectError("Scene, PCM cues or assets changed during mix review.")
        if changed and not dry_run:
            _plain_path(target)
            replace_bytes(target,data)
    return {**plan,"planSHA256":digest,"saved":changed and not dry_run}

