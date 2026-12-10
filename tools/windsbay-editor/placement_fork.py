"""Fork a saved stock project without one placement; never edit the source."""
from copy import copy
from hashlib import file_digest, sha256
import os
from pathlib import Path
import re
from shutil import copyfile
from tempfile import TemporaryDirectory

from project_export import _plain_path
from project_model import (
    EXTENSION, MANIFEST, SCENE, Project, ProjectError, existing, json_bytes,
    read_json, require_plain, rooted_files, validate_resource,
)
from scene_preflight import require_preflight, scene_preflight
from scene_selection import SELECTIONS, list_selections
from scene_triggers import require_stock_trigger_context

_STOCK = Path(__file__).with_name("template")
_SCRIPTS = frozenset(f"editor_{part}.c" for part in
                     ("check", "environment", "extension", "objects", "scene", "world"))
_PLACEHOLDERS = {
    "editor_objects.c": b"int SpawnEditorObjects() { return 1; }\n",
    "editor_extension.c": b"void WindsBayExtensionReady() {}\n",
}
_RESOURCE_SUFFIXES = frozenset((".gm", ".dds", ".png", ".jpg", ".jpeg", ".tga",
                                ".tx", ".wav", ".fx", ".ini", ".json", ".glb"))
_MAX_TOTAL = 512 * 1024 * 1024


def _stock_source(project):
    root = project.root
    if existing(root / EXTENSION):
        raise ProjectError("Placement forks do not support custom project extensions.")
    require_stock_trigger_context(root, purpose="Placement forks")
    if project.manifest["diagnosticEntry"] != "editor_check.c":
        raise ProjectError("Placement forks require the stock diagnostic entry.")
    program = root / "program"
    scripts = {path.relative_to(program).as_posix() for path in rooted_files(program)}
    if scripts != _SCRIPTS:
        raise ProjectError("Placement forks require exactly the stock program scripts.")
    for name in ("editor_check.c", *_PLACEHOLDERS):
        path = program / name
        if _plain_path(path).st_size > 64 * 1024:
            raise ProjectError(f"Unsupported stock script: {path.name}.")
        data = path.read_bytes().replace(b"\r\n", b"\n")
        canonical = (_STOCK / "program" / name).read_bytes().replace(b"\r\n", b"\n")
        if data != canonical and data != _PLACEHOLDERS.get(name):
            raise ProjectError(f"Placement forks cannot copy a customized program/{name}.")


def _locked_source(root):
    if existing(root / ".windsbay-editor.lock"):
        raise ProjectError("The source editor is saving. Close it and retry the placement fork.")


def _digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _ledger(root):
    _locked_source(root)
    names = {MANIFEST, SCENE, "engine.ini"}
    if existing(root / SELECTIONS):
        names.add(SELECTIONS)
    names.update(f"program/{name}" for name in _SCRIPTS)
    for path in rooted_files(root / "resource"):
        name = path.relative_to(root).as_posix()
        if path.suffix.casefold() not in _RESOURCE_SUFFIXES or validate_resource(name) != name:
            raise ProjectError(f"Cannot fork an unrecognized project resource: {name}")
        names.add(name)
        if len(names) > 4096:
            raise ProjectError("A placement fork supports at most 4096 authored files.")
    if len({name.casefold() for name in names}) != len(names):
        raise ProjectError("The fork input has ambiguous case-insensitive paths.")
    total = 0
    result = {}
    for name in sorted(names):
        path = root / name
        size = _plain_path(path).st_size
        total += size
        if total > _MAX_TOTAL:
            raise ProjectError("A placement fork supports at most 512 MiB of authored files.")
        result[name] = {"size": size, "sha256": _digest(path)}
    _locked_source(root)
    return result


def _destination(root, directory):
    directory = Path(directory).absolute()
    _plain_path(directory.parent, directory=True)
    name = directory.name
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}", name):
        raise ProjectError("Use a new folder name of Latin letters, digits, hyphens or underscores.")
    target = directory.parent.resolve() / name
    if target == root or root in target.parents or existing(target):
        raise ProjectError("Choose a new output directory outside the source project.")
    return target


def fork_placement(project, object_id, directory, *, dry_run, expected_plan=None):
    if dry_run == (expected_plan is not None):
        raise ProjectError("Choose dry run or supply the previously reviewed placement plan SHA-256.")
    if expected_plan is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", expected_plan):
        raise ProjectError("Expected a placement plan SHA-256 (64 hexadecimal digits).")
    project.require_editable()
    root = project.root
    target = _destination(root, directory)
    if project.dirty:
        raise ProjectError("The placement fork reads only the saved scene. Save/reopen first.")
    ledger = _ledger(root)
    if ledger[SCENE]["sha256"] != sha256(project.saved_data).hexdigest():
        raise ProjectError("Saved scene changed since open; review again.")
    if read_json(root / MANIFEST)[0] != project.manifest:
        raise ProjectError("Project manifest changed since open; review again.")
    _stock_source(project)
    matches = [item for item in project.objects if item.id == object_id]
    if not matches:
        raise ProjectError(f"No saved placement with the exact ID {object_id}.")
    require_preflight(scene_preflight(project), operation="placement fork review")
    candidate = copy(project)
    candidate.objects = [item for item in project.objects if item.id != object_id]
    blockers = list(scene_preflight(candidate)["issues"])
    for selection in list_selections(project)["selections"]:
        if object_id in selection["ids"]:
            blockers.append({"object": object_id, "resource": SELECTIONS,
                             "detail": f"Saved selection @{selection['name']} references this placement."})
    scene, raw = read_json(root / SCENE)
    if raw != project.saved_data:
        raise ProjectError("Saved scene changed during review.")
    scene["objects"] = [row for row in scene["objects"] if row["id"] != object_id]
    content = json_bytes(scene)
    plan = {
        "operation": "fork-without-placement", "projectId": project.id,
        "sourceRootSHA256": sha256(os.path.normcase(str(root)).encode()).hexdigest(),
        "destination": str(target), "remove": matches[0].as_data(),
        "beforeCount": len(project.objects), "afterCount": len(candidate.objects),
        "beforeSceneSHA256": ledger[SCENE]["sha256"],
        "afterSceneSHA256": sha256(content).hexdigest(),
        "reviewedInputsSHA256": sha256(json_bytes(ledger)).hexdigest(),
        "authoredFileCount": len(ledger), "blockers": blockers, "canApply": not blockers,
    }
    digest = sha256(json_bytes(plan)).hexdigest()
    if expected_plan is not None and expected_plan.lower() != digest:
        raise ProjectError("Placement plan SHA-256 differs from the reviewed plan; rerun dry run.")
    if blockers and not dry_run:
        paths = ", ".join(sorted({row["resource"] for row in blockers}))
        raise ProjectError(f"Placement {object_id} still has references: {paths}. Do not cascade.")
    if not dry_run:
        if os.name != "nt":
            raise ProjectError("Placement fork publication requires Windows no-clobber rename.")
        with TemporaryDirectory(prefix=".placement-fork-", dir=target.parent) as temp:
            stage = Path(temp) / "project"
            stage.mkdir()
            (stage / "resource" / "models").mkdir(parents=True)
            for name, metadata in ledger.items():
                dest = stage / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                if name == SCENE:
                    dest.write_bytes(content)
                else:
                    source = root / name
                    if _plain_path(source).st_size != metadata["size"]:
                        raise ProjectError(f"Fork input changed during copying: {name}")
                    copyfile(source, dest)
                    if _digest(dest) != metadata["sha256"]:
                        raise ProjectError(f"Fork input changed during copying: {name}")
            reopened = Project(stage)
            if reopened.objects != candidate.objects or reopened.saved_data != content:
                raise ProjectError("Detached scene differs from the reviewed placement plan.")
            _stock_source(reopened)
            require_preflight(scene_preflight(reopened), operation="placement fork publication")
            if _ledger(root) != ledger:
                raise ProjectError("Source authoring inputs changed during fork preparation; review again.")
            _stock_source(project)
            if _destination(root, target) != target:
                raise ProjectError("The output folder changed during fork preparation.")
            stage.rename(target)
    else:
        if _ledger(root) != ledger:
            raise ProjectError("Source authoring inputs changed during dry run; review again.")
        _stock_source(project)
    return {**plan, "planSHA256": digest, "saved": not dry_run,
            "sourceUnchanged": True, "exitCode": int(bool(blockers))}

