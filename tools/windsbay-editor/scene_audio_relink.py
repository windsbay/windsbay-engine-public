"""Repair one missing WAV shared by multiple existing stock scene cues."""
from contextlib import nullcontext
from hashlib import sha256
import os
import re

from placement_fork import _stock_source
from project_export import _plain_path
from project_model import SCENE, ProjectError, existing, json_bytes, locked_project, read_json, replace_bytes
from scene_audio import AUDIO_PATH, _FILE, _document, _validated, cue_key
from scene_audio_mix import _fingerprint
from scene_bindings import descriptors
from scene_triggers import read_scene_triggers


def relink_scene_audio(project, missing, replacement, *, dry_run, expected=None):
    project.require_editable()
    if dry_run == (expected is not None):
        raise ProjectError("Choose dry run or supply the reviewed PCM relink plan SHA-256.")
    if expected is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
        raise ProjectError("Expected a reviewed PCM relink SHA-256 (64 hexadecimal digits).")
    if any(not isinstance(name, str) or not _FILE.fullmatch(name) for name in (missing, replacement)):
        raise ProjectError("Use exact lowercase resource/sounds/*.wav paths.")
    if missing == replacement:
        raise ProjectError("Choose a different replacement PCM WAV.")
    root = project.root
    target = root / AUDIO_PATH
    with (nullcontext() if dry_run else locked_project(root)):
        _stock_source(project)
        _plain_path(root / "resource/sounds", directory=True)
        if existing(root / missing):
            raise ProjectError("The original WAV must be absent; relink is only a missing shared-cue repair.")
        if not existing(target):
            raise ProjectError("The scene has no authored PCM descriptor.")
        initial = _fingerprint(root, [replacement])
        if project.dirty or project.saved_data is None or initial[SCENE]["sha256"] != sha256(project.saved_data).hexdigest():
            raise ProjectError("Saved scene changed; reopen it before reviewing PCM repair.")
        entries = _document(root)
        doc, raw = read_json(target)
        if entries != doc["cues"] or sha256(raw).hexdigest() != initial[AUDIO_PATH]["sha256"]:
            raise ProjectError("PCM descriptor changed during relink review.")
        selected = [row for row in entries if isinstance(row, dict) and row.get("wav") == missing]
        if len(selected) < 2:
            raise ProjectError("Select a missing PCM WAV referenced by at least two authored cues.")
        replaced = [{**row,"wav":replacement} if isinstance(row,dict) and row.get("wav") == missing else row
                    for row in entries]
        zones = read_scene_triggers(root)
        def inspect_candidate():
            assets = set()
            def describe(item):
                info = descriptors(root, item)
                assets.update(info[-1])
                return info
            cues = _validated(root,replaced,zones,project.objects,describe=describe)
            return assets | {row["wav"] for row in cues}
        assets = inspect_candidate()
        inputs = _fingerprint(root, assets)
        if any(inputs.get(key) != value for key,value in initial.items()):
            raise ProjectError("PCM source, target or scene changed during relink review.")
        data = json_bytes({**doc,"cues":replaced})
        cues = []
        for row in selected:
            kind,owner,event = cue_key(row)
            cues.append({"kind":kind,"owner":owner,"eventOrPhase":event,"gain":row["gain"]})
        plan = {"operation":"relink-scene-audio","descriptor":AUDIO_PATH,"project":project.id,
                "projectRootSHA256":sha256(os.path.normcase(str(root)).encode()).hexdigest(),
                "missing":missing,"replacement":replacement,"chosenCues":cues,
                "replacementSHA256":inputs[replacement]["sha256"],
                "beforeSHA256":sha256(raw).hexdigest(),"afterSHA256":sha256(data).hexdigest(),
                "reviewedInputSHA256":sha256(json_bytes(inputs)).hexdigest()}
        digest = sha256(json_bytes(plan)).hexdigest()
        if expected is not None and expected.lower() != digest:
            raise ProjectError("PCM relink plan SHA-256 differs; review the new dry run.")
        if (existing(root / missing) or inspect_candidate() != assets or _fingerprint(root, assets) != inputs):
            raise ProjectError("PCM resources or scene changed during relink review.")
        if not dry_run:
            _plain_path(target)
            replace_bytes(target,data)
    return {**plan,"planSHA256":digest,"saved":not dry_run}
