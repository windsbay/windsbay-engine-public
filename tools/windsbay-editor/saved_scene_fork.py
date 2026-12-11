"""Copy only the checked authoring closure of one saved stock static scene."""
from hashlib import sha256
import os
from pathlib import Path
import re
from shutil import copyfile
from tempfile import TemporaryDirectory

from npc_scene_actions import NPC_ACTION_PATH
from placement_fork import _SCRIPTS, _destination, _locked_source, _stock_source
from project_export import _plain_path
from project_model import (MANIFEST, PROJECT_ID, SCENE, Project, ProjectError,
                           existing, json_bytes, read_json)
from scene_actions import ACTION_PATH
from scene_audio import AUDIO_PATH
from scene_camera import CAMERA_PATH
from scene_clip_transitions import TRANSITION_PATH
from scene_input import INPUT_PATH
from scene_lighting import LIGHTING_PATH
from scene_lod import LOD_PATH
from scene_resource_compare import _Fingerprints, _scene_assets, _used_by
from scene_selection import SELECTIONS, list_selections
from scene_triggers import OBSERVER_PATH, TRIGGER_PATH

_FOUNDATION = {"resource/ini/fonts.ini", "resource/techniques/windsbay_quay.fx"}
_SIDECARS = (ACTION_PATH,AUDIO_PATH,CAMERA_PATH,INPUT_PATH,LIGHTING_PATH,LOD_PATH,
             NPC_ACTION_PATH,OBSERVER_PATH,TRIGGER_PATH)
_AUTHORING_FILES = {MANIFEST,SCENE,"engine.ini", *(f"program/{name}" for name in _SCRIPTS)}


def _review(project, new_id, target):
    root = project.root
    _locked_source(root)
    project.require_editable()
    if project.dirty or project.saved_data is None or not project.objects:
        raise ProjectError("Choose a nonempty saved stock scene.")
    _stock_source(project)
    if any(item.clip for item in project.objects) or existing(root/TRANSITION_PATH):
        raise ProjectError("Saved scene forks currently support stock static placements, not animated scenes.")
    assets = _scene_assets(project)
    expected = set(assets)|_FOUNDATION
    if extra := project.required - expected:
        raise ProjectError("The project declares resources outside the checked scene closure: " + ", ".join(sorted(extra)))
    known = set(project.resources)
    sidecars = {name for name in _SIDECARS if existing(root/name)}
    for name in expected|sidecars:
        if name not in known:
            raise ProjectError(f"The exact authored resource path is missing or case-mismatched: {name}.")
    names = _AUTHORING_FILES|expected|sidecars
    if existing(root/SELECTIONS):
        list_selections(project)
        names.add(SELECTIONS)
    if len({name.casefold() for name in names}) != len(names):
        raise ProjectError("The reviewed scene has case-colliding paths.")
    reader = _Fingerprints(root)
    inputs = {name:reader.read(name) for name in sorted(names)}
    if inputs[SCENE]["sha256"] != sha256(project.saved_data).hexdigest():
        raise ProjectError("The saved scene changed during review; reopen it.")
    manifest, raw = read_json(root/MANIFEST)
    if manifest != project.manifest or sha256(raw).hexdigest() != inputs[MANIFEST]["sha256"]:
        raise ProjectError("The source project manifest changed during review.")
    manifest_bytes = json_bytes({**manifest,"id":new_id})
    _locked_source(root)
    plan = {"operation":"fork-saved-scene","sourceProjectId":project.id,"destinationProjectId":new_id,
            "sourceRootSHA256":sha256(os.path.normcase(str(root)).encode()).hexdigest(),
            "destination":str(target),"savedSceneSHA256":inputs[SCENE]["sha256"],
            "copiedFileCount":len(inputs),"reviewedInputSHA256":sha256(json_bytes(inputs)).hexdigest(),
            "outputManifestSHA256":sha256(manifest_bytes).hexdigest(),
            "boundAssets":[{"path":name,**inputs[name],"usedBy":_used_by(owners)} for name,owners in sorted(assets.items())],
            "omittedResourceCount":len(known - (expected|sidecars))}
    return plan,inputs,manifest_bytes


def fork_saved_scene(project, destination, new_id, *, dry_run, expected=None):
    if dry_run == (expected is not None):
        raise ProjectError("Choose dry run or the reviewed scene fork SHA-256.")
    if expected is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
        raise ProjectError("Expected a scene fork plan SHA-256 (64 hexadecimal digits).")
    if not isinstance(new_id,str) or not PROJECT_ID.fullmatch(new_id) or new_id == project.id:
        raise ProjectError("Choose a valid new project ID different from the source ID.")
    root = project.root
    target = _destination(root,destination)
    reviewed = _review(project,new_id,target)
    plan,inputs,manifest_bytes = reviewed
    digest = sha256(json_bytes(plan)).hexdigest()
    if expected is not None and digest != expected.lower():
        raise ProjectError("Scene fork plan SHA-256 differs; run dry run again.")
    if dry_run:
        if _review(Project(root),new_id,target) != reviewed:
            raise ProjectError("Authoring inputs changed during scene fork review.")
        return {**plan,"planSHA256":digest,"saved":False}
    if os.name != "nt":
        raise ProjectError("Publishing an authoring fork requires Windows no-clobber rename.")
    with TemporaryDirectory(prefix=".saved-scene-fork-",dir=target.parent) as temp:
        stage = Path(temp)/"project"
        stage.mkdir()
        for name in sorted(inputs):
            final = stage/name
            final.parent.mkdir(parents=True,exist_ok=True)
            if name == MANIFEST:
                final.write_bytes(manifest_bytes)
            else:
                path = root/name
                if _plain_path(path).st_size != inputs[name]["bytes"]:
                    raise ProjectError(f"Scene dependency changed during copying: {name}")
                copyfile(path,final)
        reader = _Fingerprints(stage)
        if any(reader.read(name) != spec for name,spec in inputs.items() if name != MANIFEST):
            raise ProjectError("Copied scene dependency bytes differ from the reviewed source.")
        if reader.read(MANIFEST)["sha256"] != plan["outputManifestSHA256"]:
            raise ProjectError("Detached project manifest differs from review.")
        reopened = Project(stage)
        _stock_source(reopened)
        if (_scene_assets(reopened) != _scene_assets(project) or reopened.saved_data != project.saved_data
                or reopened.id != new_id):
            raise ProjectError("Detached scene or its typed resource closure differs from review.")
        if _review(Project(root),new_id,target) != reviewed:
            raise ProjectError("Source authoring inputs changed during copying.")
        if _destination(root,target) != target:
            raise ProjectError("Scene fork destination changed during preparation.")
        stage.rename(target)
    return {**plan,"planSHA256":digest,"saved":True}
