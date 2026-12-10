"""Rename one native trigger and its direct stock references in a reviewed copy."""
from hashlib import sha256
import os
from pathlib import Path
import re
from shutil import copyfile
from tempfile import TemporaryDirectory

from placement_fork import _destination, _digest, _ledger, _stock_source
from project_export import _plain_path
from project_model import MANIFEST, SCENE, Project, ProjectError, json_bytes, read_json
from resource_index import descriptor
from scene_groups import read_group
from scene_actions import ACTION_PATH, read_scene_actions
from scene_audio import AUDIO_PATH, read_scene_audio
from scene_camera import CAMERA_PATH
from scene_clip_transitions import TRANSITION_PATH, read_rows, resolve_transitions
from scene_input import INPUT_PATH
from scene_lighting import LIGHTING_PATH
from scene_lod import LOD_PATH
from npc_scene_actions import NPC_ACTION_PATH
from scene_preflight import require_preflight, scene_preflight
from scene_selection import SELECTIONS
from scene_triggers import OBSERVER_PATH, TRIGGER_PATH, read_scene_triggers

_STOCK_JSON = frozenset((MANIFEST, SCENE, SELECTIONS, TRIGGER_PATH, ACTION_PATH,
                         AUDIO_PATH, CAMERA_PATH, TRANSITION_PATH, INPUT_PATH,
                         LIGHTING_PATH, LOD_PATH, NPC_ACTION_PATH, OBSERVER_PATH))
_ASSET_JSON = re.compile(r"resource/(?:animations/[A-Za-z0-9_-]+\.clip|"
                         r"materials/[A-Za-z0-9_-]+\.material|"
                         r"groups/[A-Za-z0-9_-]+\.group)\.json")
_NAME = re.compile(r"[a-z][a-z0-9_-]{0,47}")


def _edits(project, old, new):
    root = project.root
    zones = read_scene_triggers(root)
    order = [row["id"] for row in zones]
    if old not in order:
        raise ProjectError(f"No saved trigger named {old}.")
    if not isinstance(new,str) or not _NAME.fullmatch(new) or new in order:
        raise ProjectError("Use a new distinct lowercase trigger ID (1-48 characters).")
    substituted = [new if name == old else name for name in order]
    if substituted != sorted(substituted):
        raise ProjectError("Rename would change native trigger ordering; choose a name in the same position.")
    transitions = read_rows(root)
    resolved = resolve_transitions(root,project.objects,rows=transitions,zones=zones)
    candidates = (
        (TRIGGER_PATH,"zones","triggerSchemaVersion","id",zones),
        (ACTION_PATH,"actions","actionSchemaVersion","trigger",read_scene_actions(root,zones,project.objects)),
        (AUDIO_PATH,"cues","audioSchemaVersion","trigger",read_scene_audio(root,zones,project.objects,transitions=resolved)),
        (TRANSITION_PATH,"transitions","clipTransitionSchemaVersion","trigger",transitions),
    )
    edits, counts, canonical_before = {}, {}, {}
    for path, key, version, ref, rows in candidates:
        count = sum(row.get(ref)==old for row in rows)
        if count:
            edits[path] = json_bytes({
                version:1, key:[{**row,ref:new} if row.get(ref)==old else row for row in rows]})
            counts[path] = count
            canonical_before[path] = json_bytes({version:1,key:list(rows)})
    return edits,counts,canonical_before


def fork_renamed_trigger(project, old, new, directory, *, dry_run, expected_plan=None):
    if dry_run == (expected_plan is not None):
        raise ProjectError("Choose dry run or the previously reviewed trigger rename plan SHA-256.")
    if expected_plan is not None and not re.fullmatch(r"[a-fA-F0-9]{64}",expected_plan):
        raise ProjectError("Expected the trigger rename plan SHA-256 (64 hexadecimal digits).")
    project.require_editable()
    root = project.root
    target = _destination(root,directory)
    _stock_source(project)
    ledger = _ledger(root)
    if project.dirty or ledger[SCENE]["sha256"] != sha256(project.saved_data).hexdigest():
        raise ProjectError("Saved scene changed since open; review again.")
    if read_json(root/MANIFEST)[0] != project.manifest:
        raise ProjectError("Project manifest changed since open; review again.")
    for name in ledger:
        if not name.casefold().endswith(".json") or name in _STOCK_JSON:
            continue
        if not _ASSET_JSON.fullmatch(name):
            raise ProjectError(f"Unknown JSON sidecar may contain unmapped trigger references: {name}")
        # A stock-looking name does not authorize an unknown descriptor shape.
        try:
            if name.endswith(".group.json"):
                read_group(root/name)
            else:
                descriptor(root/name,"clip" if name.endswith(".clip.json") else "material")
        except (ValueError,OSError) as error:
            raise ProjectError(f"Unsupported JSON asset descriptor {name}: {error}") from error
    require_preflight(scene_preflight(project),operation="trigger rename review")
    edits,counts,canonical_before = _edits(project,old,new)
    plan = dict(operation="fork-renamed-trigger", sourceProject=project.id,
                sourceRootSHA256=sha256(os.path.normcase(str(root)).encode()).hexdigest(),
                destination=str(target), oldTrigger=old, newTrigger=new,
                authoredFileCount=len(ledger), reviewedInputsSHA256=sha256(json_bytes(ledger)).hexdigest(),
                edits={path:dict(references=counts[path],beforeSHA256=ledger[path]["sha256"],
                                 afterSHA256=sha256(data).hexdigest())
                       for path,data in sorted(edits.items())})
    digest = sha256(json_bytes(plan)).hexdigest()
    if expected_plan is not None and expected_plan.lower() != digest:
        raise ProjectError("Trigger rename plan SHA-256 differs; review the new dry run.")
    if _ledger(root) != ledger:
        raise ProjectError("Trigger rename source bytes changed during review.")
    if not dry_run:
        if os.name != "nt":
            raise ProjectError("Trigger rename publication requires Windows no-clobber rename.")
        with TemporaryDirectory(prefix=".trigger-rename-",dir=target.parent) as temp:
            stage = Path(temp)/"project"
            (stage/"resource/models").mkdir(parents=True)
            for name, metadata in ledger.items():
                dest = stage/name
                dest.parent.mkdir(parents=True,exist_ok=True)
                if name in edits:
                    dest.write_bytes(edits[name])
                else:
                    source = root/name
                    if _plain_path(source).st_size != metadata["size"]:
                        raise ProjectError(f"Trigger rename source file changed: {name}")
                    copyfile(source,dest)
                    if _digest(dest) != metadata["sha256"]:
                        raise ProjectError(f"Trigger rename source file changed: {name}")
            reopened = Project(stage)
            if reopened.saved_data != project.saved_data:
                raise ProjectError("Trigger rename unexpectedly changed scene placements.")
            _stock_source(reopened)
            require_preflight(scene_preflight(reopened),operation="trigger rename publication")
            # Inverse planning confirms every typed dependent edge is present
            # in the clone and that its reloaded stock descriptor is identical.
            inverse, inverse_counts, canonical_after = _edits(reopened,new,old)
            if inverse_counts != counts or inverse != canonical_before or canonical_after != edits:
                raise ProjectError("Trigger rename changed a dependent stock reference unexpectedly.")
            if any(_digest(stage/path) != sha256(data).hexdigest() for path,data in edits.items()):
                raise ProjectError("Prepared trigger descriptors differ from the reviewed postimages.")
            if _ledger(root) != ledger:
                raise ProjectError("Trigger rename source changed while preparing the copy.")
            if _destination(root,target) != target:
                raise ProjectError("The trigger rename output location changed.")
            stage.rename(target)
    return {**plan,"planSHA256":digest,"saved":not dry_run,"sourceUnchanged":True}

