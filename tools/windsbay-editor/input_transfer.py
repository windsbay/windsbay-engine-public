"""Review a v1/v2 stock input snapshot for a different saved project."""
import contextlib
import hashlib
import os
from pathlib import Path
import re

from project_export import _plain_path
from project_model import MANIFEST, SCENE, ProjectError, existing, json_bytes, locked_project, read_json, replace_bytes, require_plain
from scene_input import INPUT_PATH, _effective, runtime_input_script, validate_input


def _sha(value):
    return hashlib.sha256(value).hexdigest()


def _location(path):
    return _sha(os.path.normcase(str(path.resolve())).encode("utf-8"))


def _descriptor(path):
    if _plain_path(path).st_size > 64 * 1024:
        raise ProjectError("Stock input snapshot is larger than 64 KiB.")
    data, raw = read_json(path)
    return validate_input(data), raw


def transfer_input(project, snapshot, *, dry_run=False, expected_plan=None, replace_existing=False):
    if dry_run == (expected_plan is not None):
        raise ProjectError("Choose dry run or the previously reviewed input import SHA-256.")
    if expected_plan is not None and not re.fullmatch(r"[a-fA-F0-9]{64}", expected_plan):
        raise ProjectError("Expected the input import plan SHA-256 (64 hexadecimal digits).")
    project.require_editable()
    root = project.root
    snapshot = Path(snapshot).absolute()
    target = root / INPUT_PATH
    if _location(snapshot) == _location(target):
        raise ProjectError("Choose a stock input snapshot other than the target project's own file.")

    def capture():
        # No directory or writer lock is created for a dry-run.
        if project.dirty:
            raise ProjectError("Save and reopen the destination scene before importing input.")
        scene = root / SCENE
        _plain_path(scene)
        if scene.read_bytes() != project.saved_data:
            raise ProjectError("Saved destination scene changed; reopen before importing input.")
        manifest_doc, manifest = read_json(root / MANIFEST)
        if manifest_doc != project.manifest:
            raise ProjectError("Destination manifest changed; reopen before importing input.")
        controller = _plain_path(root / "program/editor_scene.c")
        if controller.st_size > 64 * 1024:
            raise ProjectError("Input import requires the stock small controller.")
        before_controller = (root / "program/editor_scene.c").read_bytes()
        before_doc, before_bytes = _descriptor(target) if existing(target) else ({}, None)
        document, incoming = _descriptor(snapshot)
        # Use the real stock generator for both shapes. Custom controllers
        # and unsupported staged scripts are not silently overwritten.
        runtime_input_script(root, before_doc or document)
        after_controller = runtime_input_script(root, document)
        if (root / "program/editor_scene.c").read_bytes() != before_controller:
            raise ProjectError("Destination controller changed during input review.")
        return manifest,before_controller,before_doc,before_bytes,document,incoming,after_controller

    with (contextlib.nullcontext() if dry_run else locked_project(root)):
        state = capture()
        manifest,before_controller,before_doc,before_bytes,document,incoming,after_controller = state
        changed = before_bytes != incoming
        can_apply = not changed or before_bytes is None or replace_existing
        plan=dict(operation="import-stock-input", projectId=project.id,
            projectRootSHA256=_location(root), snapshotPathSHA256=_location(snapshot),
            snapshotSHA256=_sha(incoming), snapshotSchemaVersion=document["inputSchemaVersion"],
            savedSceneSHA256=_sha(project.saved_data), manifestSHA256=_sha(manifest),
            beforeInputSHA256=_sha(before_bytes) if before_bytes is not None else None,
            beforeControllerSHA256=_sha(before_controller),
            before=_effective(before_doc), after=_effective(document), fixed=dict(exit="Escape"),
            changed=changed, replaceExisting=replace_existing, canApply=can_apply)
        digest=_sha(json_bytes(plan))
        if expected_plan is not None and expected_plan.lower()!=digest:
            raise ProjectError("Input import plan SHA-256 differs; review the source and destination again.")
        if capture()!=state:
            raise ProjectError("Source snapshot or destination changed during input review.")
        if not dry_run and not can_apply:
            raise ProjectError("Destination already has saved input. Review again with --replace-existing.")
        if not dry_run and changed:
            require_plain(root / "resource", directory=True)
            target.parent.mkdir(exist_ok=True)
            require_plain(target.parent, directory=True)
            replace_bytes(target,incoming,exclusive=before_bytes is None)
    return {**plan, "planSHA256": digest, "saved": not dry_run and changed}

