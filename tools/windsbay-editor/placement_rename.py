"""Reviewed detached renaming of a stock static v1 scene placement."""
from dataclasses import replace
from hashlib import sha256
import os
from pathlib import Path
import re
from shutil import copyfile
from tempfile import TemporaryDirectory

from placement_fork import _destination, _digest, _ledger, _stock_source
from project_export import _plain_path
from project_model import BASENAME, MANIFEST, SCENE, Project, ProjectError, json_bytes, read_json
from resource_index import descriptor
from scene_actions import ACTION_PATH, action_key, read_scene_actions
from scene_groups import read_group
from scene_lod import LOD_PATH
from scene_preflight import require_preflight, scene_preflight
from scene_selection import SELECTIONS, list_selections
from scene_triggers import read_scene_triggers
from npc_scene_actions import NPC_ACTION_PATH, read_npc_actions
from trigger_rename import _ASSET_JSON, _STOCK_JSON

_ROOT_NAMES = frozenset((MANIFEST, SCENE, SELECTIONS, "engine.ini", "program", "resource", ".windsbay-editor.lock"))


def _require_stock_ini(root):
    # Only the exact stock launch routing is accepted. Harmless stock display
    # options may differ, but duplicate assignments and custom INI fields are
    # not an authority for external scripts or a pre-existing runtime profile.
    def decode(path):
        _plain_path(path)
        if path.stat().st_size > 64 * 1024:
            raise ProjectError("Placement rename requires a small stock engine.ini.")
        fields = {}
        section = ""
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith((";", "#")):
                continue
            if re.fullmatch(r"\[[A-Za-z0-9_]+\]", line):
                section = line[1:-1].casefold()
                continue
            key, sep, value = line.partition("=")
            at = (section, key.strip().casefold())
            if not sep or at in fields:
                raise ProjectError("Placement rename requires unambiguous stock engine.ini fields.")
            fields[at] = value.strip()
        return fields

    template = Path(__file__).with_name("template")
    expected = decode(template / "engine.ini")
    actual = decode(root / "engine.ini")
    routing = ("program_directory", "run", "controls")
    if set(actual) - set(expected) or any(actual.get(("", k)) != expected[("", k)] for k in routing):
        raise ProjectError("Placement rename requires stock engine.ini routing without external scripts or profiles.")


def _snapshot(root):
    # Reject actual profile/save/recovery and unknown roots without opening them.
    extras = sorted(p.name for p in root.iterdir() if p.name not in _ROOT_NAMES)
    if extras:
        raise ProjectError(f"Unknown, recovery or save data at project root: {extras[0]}. Rename only a stock authoring project.")
    return _ledger(root)


def _check_json(root, ledger):
    for name in ledger:
        if not name.casefold().endswith(".json") or name in _STOCK_JSON:
            continue
        if not _ASSET_JSON.fullmatch(name):
            raise ProjectError(f"Unknown JSON sidecar may contain unmapped placement references: {name}")
        try:
            if name.endswith(".group.json"):
                read_group(root / name)
            else:
                descriptor(root / name, "clip" if name.endswith(".clip.json") else "material")
        except (ValueError, OSError) as exc:
            raise ProjectError(f"Unsupported JSON asset descriptor {name}: {exc}") from exc


def _edits(project, old, new, ledger):
    root = project.root
    scene, raw = read_json(root / SCENE)
    if raw != project.saved_data:
        raise ProjectError("Saved scene changed while reviewing rename.")
    matches = [row for row in scene["objects"] if row["id"] == old]
    if not matches:
        raise ProjectError(f"No saved placement with the exact ID {old}.")
    obj = next(item for item in project.objects if item.id == old)
    if obj.clip:
        raise ProjectError("Rename supports static placements only (no clip or NPC actor).")
    if (not isinstance(new, str) or not BASENAME.fullmatch(new) or
            new.casefold() in {item.id.casefold() for item in project.objects}):
        raise ProjectError("Use a new scene ID distinct even ignoring Windows case.")
    if any(row["object"] == old for row in read_npc_actions(root, project.objects)):
        raise ProjectError(f"Unsupported NPC target reference: {NPC_ACTION_PATH}; detach it first.")

    edits, counts = {}, {}

    def record(path, document, count):
        if count:
            edits[path] = json_bytes(document)
            counts[path] = count

    matches[0]["id"] = new  # Retain exact placement order and all authored fields.
    record(SCENE, scene, 1)
    if ACTION_PATH in ledger:
        zones = read_scene_triggers(root)
        actions = read_scene_actions(root, zones, project.objects)
        remapped = [{**row, "object": new} if row["object"] == old else row for row in actions]
        if sorted(remapped, key=action_key) != remapped:
            raise ProjectError("Rename would change stock action order for a shared trigger event.")
        doc, _ = read_json(root / ACTION_PATH)
        count = sum(row["object"] == old for row in doc["actions"])
        for row in doc["actions"]:
            if row["object"] == old:
                row["object"] = new
        record(ACTION_PATH, doc, count)
    if LOD_PATH in ledger:
        doc, _ = read_json(root / LOD_PATH)
        if doc["object"] == old:
            doc["object"] = new
            record(LOD_PATH, doc, 1)
    if SELECTIONS in ledger:
        selections = list_selections(project)["selections"]
        if any(s["missing"] for s in selections):
            raise ProjectError("Resolve missing members in existing selections before rename.")
        doc, _ = read_json(root / SELECTIONS)
        count = 0
        for ids in doc["selections"].values():
            if old in ids:
                ids[ids.index(old)] = new
                count += 1
        record(SELECTIONS, doc, count)
    return edits, counts, obj


def fork_renamed_placement(project, old, new, directory, *, dry_run, expected_plan=None):
    if dry_run == (expected_plan is not None):
        raise ProjectError("Choose dry run or supply the reviewed placement rename SHA-256.")
    if expected_plan is not None and not re.fullmatch(r"[a-fA-F0-9]{64}", expected_plan):
        raise ProjectError("Expected 64 hexadecimal digits for the placement rename SHA-256.")
    project.require_editable()
    root = project.root
    target = _destination(root, directory)
    _stock_source(project)
    _require_stock_ini(root)
    ledger = _snapshot(root)
    if project.dirty or ledger[SCENE]["sha256"] != sha256(project.saved_data).hexdigest():
        raise ProjectError("Saved scene changed since open; review again.")
    if read_json(root / MANIFEST)[0] != project.manifest:
        raise ProjectError("Project manifest changed since open; review again.")
    _check_json(root, ledger)
    require_preflight(scene_preflight(project), operation="placement rename review")
    edits, counts, obj = _edits(project, old, new, ledger)
    plan = dict(operation="fork-renamed-placement", projectId=project.id,
                sourceRootSHA256=sha256(os.path.normcase(str(root)).encode()).hexdigest(),
                destination=str(target), oldObject=old, newObject=new,
                authoredFileCount=len(ledger), reviewedInputsSHA256=sha256(json_bytes(ledger)).hexdigest(),
                edits={path: dict(references=counts[path], beforeSHA256=ledger[path]["sha256"],
                                  afterSHA256=sha256(data).hexdigest()) for path,data in sorted(edits.items())})
    digest = sha256(json_bytes(plan)).hexdigest()
    if expected_plan is not None and expected_plan.lower() != digest:
        raise ProjectError("Placement rename plan SHA-256 differs; review the new dry run.")
    if _snapshot(root) != ledger:
        raise ProjectError("Placement rename source changed during review.")
    if not dry_run:
        if os.name != "nt":
            raise ProjectError("Placement rename publication requires Windows no-clobber rename.")
        with TemporaryDirectory(prefix=".placement-rename-", dir=target.parent) as temp:
            stage = Path(temp) / "project"
            (stage / "resource/models").mkdir(parents=True)
            for name, metadata in ledger.items():
                dest = stage / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                if name in edits:
                    dest.write_bytes(edits[name])
                else:
                    source = root / name
                    if _plain_path(source).st_size != metadata["size"]:
                        raise ProjectError(f"Placement rename input changed: {name}")
                    copyfile(source, dest)
                    if _digest(dest) != metadata["sha256"]:
                        raise ProjectError(f"Placement rename input changed: {name}")
            reopened = Project(stage)
            if reopened.objects != [replace(item, id=new) if item == obj else item for item in project.objects]:
                raise ProjectError("Prepared scene did not preserve stock placement order and bindings.")
            _stock_source(reopened)
            _require_stock_ini(stage)
            require_preflight(scene_preflight(reopened), operation="placement rename publication")
            if any(row["missing"] for row in list_selections(reopened)["selections"]):
                raise ProjectError("Prepared scene contains a broken saved selection.")
            after = _snapshot(stage)
            expect = {**ledger, **{p: {"size": len(b), "sha256": sha256(b).hexdigest()} for p,b in edits.items()}}
            if after != expect:
                raise ProjectError("Prepared stock project differs from the reviewed postimage.")
            if _snapshot(root) != ledger or _destination(root, target) != target:
                raise ProjectError("Placement rename source or destination changed before publication.")
            stage.rename(target)
    return {**plan, "planSHA256": digest, "saved": not dry_run, "sourceUnchanged": True}

