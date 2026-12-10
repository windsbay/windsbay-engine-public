"""Review and retire a single stock scene event without cascading any removals."""
from contextlib import nullcontext
from hashlib import sha256
import os
import re

from project_export import _plain_path
from project_model import (
    EXTENSION, MANIFEST, SCENE, ProjectError, existing, json_bytes,
    locked_project, replace_bytes,
)
from scene_actions import ACTION_PATH, action_key, read_scene_actions
from scene_audio import AUDIO_PATH, cue_key, read_scene_audio
from scene_clip_transitions import TRANSITION_PATH, read_rows, resolve_transitions
from scene_input import INPUT_PATH
from scene_triggers import TRIGGER_PATH, read_scene_triggers, require_stock_trigger_context

_REVIEWED = (
    SCENE, MANIFEST, EXTENSION, INPUT_PATH, TRIGGER_PATH, ACTION_PATH, AUDIO_PATH,
    TRANSITION_PATH, "program/editor_scene.c", "program/editor_world.c",
    "program/editor_environment.c",
)


def _snapshot(root):
    result = {}
    for name in _REVIEWED:
        path = root / name
        if not existing(path):
            result[name] = None
        else:
            if _plain_path(path).st_size > 1024 * 1024:
                raise ProjectError(f"Event review input exceeds 1 MiB: {name}")
            result[name] = path.read_bytes()
    return result


def _blockers(trigger, actions, audio, transitions):
    rows = []
    for row in actions:
        if row["trigger"] == trigger:
            rows.append({"kind": "scene-action", "descriptor": ACTION_PATH,
                         "phase": row["phase"], "object": row["object"]})
    for row in audio:
        kind, owner, phase = cue_key(row)
        if kind == "edge" and owner == trigger:
            rows.append({"kind": "edge-audio", "descriptor": AUDIO_PATH,
                         "phase": phase, "wav": row["wav"]})
    for row in transitions:
        if row.get("trigger") == trigger:
            rows.append({"kind": "clip-transition", "descriptor": TRANSITION_PATH,
                         "object": row["object"], "alternate": row["alternate"]})
    return rows


def retire_event(project, trigger, action=None, *, dry_run, expected_plan=None):
    project.require_editable()
    if dry_run == (expected_plan is not None):
        raise ProjectError("Choose dry run or supply the previously reviewed event plan SHA-256.")
    if expected_plan is not None and not re.fullmatch(r"[a-fA-F0-9]{64}", expected_plan):
        raise ProjectError("Expected the event plan SHA-256 (64 hexadecimal digits).")
    root = project.root
    with (nullcontext() if dry_run else locked_project(root)):
        original = _snapshot(root)
        if project.dirty or project.saved_data is None or original[SCENE] != project.saved_data:
            raise ProjectError("Scene or its saved revision changed; reopen before retiring an event.")
        require_stock_trigger_context(root, purpose="Event retirement operations")
        zones = read_scene_triggers(root)
        existing_zone = next((row for row in zones if row["id"] == trigger), None)
        if existing_zone is None:
            raise ProjectError(f"No authored trigger named {trigger}.")
        actions = read_scene_actions(root, zones, project.objects)
        blockers = []
        if action is None:
            audio = read_scene_audio(root, zones, project.objects)
            alternate_rows = read_rows(root)
            resolve_transitions(root, project.objects, zones=zones, rows=alternate_rows)
            blockers = _blockers(trigger, actions, audio, alternate_rows)
            descriptor, row = TRIGGER_PATH, existing_zone
            remaining = [value for value in zones if value["id"] != trigger]
            doc = {"triggerSchemaVersion": 1, "zones": remaining}
            operation = "remove-trigger"
        else:
            key = (trigger, *action)
            row = next((value for value in actions if action_key(value) == key), None)
            if row is None:
                raise ProjectError(f"No authored scene action for {trigger} / {action[0]} / {action[1]}.")
            descriptor = ACTION_PATH
            remaining = [value for value in actions if action_key(value) != key]
            doc = {"actionSchemaVersion": 1, "actions": remaining}
            operation = "remove-scene-action"
        content = None if blockers else json_bytes(doc)
        plan = {
            "operation": operation,
            "projectId": project.id,
            "projectRootSHA256": sha256(os.path.normcase(str(root)).encode("utf-8")).hexdigest(),
            "descriptor": descriptor,
            "remove": row,
            "remainingCount": len(remaining),
            "canApply": not blockers,
            "blockers": blockers,
            "reviewedSHA256": {name: None if value is None else sha256(value).hexdigest()
                              for name, value in original.items()},
            "afterDescriptorSHA256": None if content is None else sha256(content).hexdigest(),
        }
        digest = sha256(json_bytes(plan)).hexdigest()
        if expected_plan is not None and expected_plan.lower() != digest:
            raise ProjectError("Event plan SHA-256 differs from the reviewed plan; rerun dry run.")
        if _snapshot(root) != original:
            raise ProjectError("Saved scene, control scripts or event descriptors changed during review.")
        if blockers and not dry_run:
            labels = ", ".join(sorted({entry["kind"] for entry in blockers}))
            raise ProjectError(f"Trigger {trigger} still has references: {labels}. Review and remove them explicitly.")
        if not dry_run:
            # At most one descriptor is replaced; retain an empty descriptor
            # when the last row is removed, so no manifest path is unlinked.
            replace_bytes(root / descriptor, content)
    return {**plan, "planSHA256": digest, "saved": not dry_run, "exitCode": int(bool(blockers))}
