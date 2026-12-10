"""Review a scoped edit of an existing native v1 diffuse material."""
from contextlib import nullcontext
from hashlib import sha256
import os
import re

from material_profiles import material_diffuse, texture_quality
from project_export import _hash_file, _plain_path
from project_model import (
    BASENAME, ProjectError, SCENE, json_bytes, locked_project, read_json,
    replace_bytes, validate_resource,
)
from scene_bindings import binding_path, validate_material_definition

_MAX_INPUT = 64 * 1024 * 1024


def _scene_bytes(project):
    path = project.root / SCENE
    _plain_path(path)
    saved = project.saved_data
    if (saved is None or project.dirty or path.stat().st_size != len(saved)
            or path.read_bytes() != saved):
        raise ProjectError("Saved scene changed or is unsaved; reopen it before updating a material.")
    return saved


def _inputs(root, materials):
    paths = {"engine.ini"}
    for material in materials:
        diffuse = material_diffuse(material)
        if diffuse is None:
            raise ProjectError("Update supports only existing native v1 Low/High diffuse materials.")
        paths.add(validate_resource(material.get("resource")))
        paths.update(diffuse.values())
    result = {}
    for relative in sorted(paths):
        path = root / relative
        if _plain_path(path).st_size > _MAX_INPUT:
            raise ProjectError(f"Material review input exceeds 64 MiB: {relative}")
        digest, size = _hash_file(path)
        if size > _MAX_INPUT:
            raise ProjectError(f"Material review input exceeds 64 MiB: {relative}")
        result[relative] = {"sha256": digest, "bytes": size}
    return result


def update_material(project, name, fx, technique, low, high, *, dry_run, expected_plan=None):
    project.require_editable()
    if not isinstance(name, str) or not BASENAME.fullmatch(name):
        raise ProjectError("Use an existing native material ID.")
    if dry_run == (expected_plan is not None):
        raise ProjectError("Choose dry run or supply the previously reviewed plan SHA-256.")
    if expected_plan is not None and not re.fullmatch(r"[a-fA-F0-9]{64}", expected_plan):
        raise ProjectError("Expected the material plan SHA-256 (64 hexadecimal digits).")
    root = project.root
    relative = binding_path("material", name)
    target = root / relative

    with (nullcontext() if dry_run else locked_project(root)):
        scene = _scene_bytes(project)
        _plain_path(target)
        current, current_bytes = read_json(target)
        proposed = {"schemaVersion": 1, "id": name, "resource": fx, "technique": technique,
                    "diffuse": {"low": low, "high": high}}
        inputs = _inputs(root, (current, proposed))
        validate_material_definition(root, name, current)
        _, _, _, sizes = validate_material_definition(root, name, proposed)
        quality = texture_quality(root)
        changed = current != proposed
        after_bytes = json_bytes(proposed) if changed else current_bytes
        plan = {
            "operation": "update-native-v1-diffuse-material",
            "projectId": project.id,
            "projectRootSHA256": sha256(os.path.normcase(str(root)).encode("utf-8")).hexdigest(),
            "material": relative,
            "savedSceneSHA256": sha256(scene).hexdigest(),
            "beforeMaterialSHA256": sha256(current_bytes).hexdigest(),
            "afterMaterialSHA256": sha256(after_bytes).hexdigest(),
            "before": current,
            "after": proposed,
            "sizes": {quality_id: list(size) for quality_id, size in sizes.items()},
            "activeTextureQuality": quality,
            "affectedSavedObjects": [
                {"id": item.id, "sceneObjectSHA256": sha256(json_bytes(item.as_data())).hexdigest()}
                for item in project.objects if item.material == name
            ],
            "inputs": inputs,
        }
        digest = sha256(json_bytes(plan)).hexdigest()
        if expected_plan is not None and expected_plan.lower() != digest:
            raise ProjectError("Material plan SHA-256 differs from the reviewed plan; rerun dry run.")
        # Recheck the approved state and bytes before returning a plan or
        # performing the one atomic replacement. Other editor writers share
        # the project lock during apply; this is not a filesystem-wide lock.
        _scene_bytes(project)
        _plain_path(target)
        if target.read_bytes() != current_bytes or _inputs(root, (current, proposed)) != inputs:
            raise ProjectError("Material or its resource bytes changed during review; retry.")
        if changed and not dry_run:
            replace_bytes(target, after_bytes)
    return {**plan, "planSHA256": digest, "changed": changed, "saved": changed and not dry_run}
