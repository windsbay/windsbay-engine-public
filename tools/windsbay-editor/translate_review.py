"""Review a batch move using the editor's normal scene validation."""
from hashlib import sha256
import re

from project_model import ProjectError, SCENE, json_bytes, require_plain


def _scene_unchanged(project):
    path=project.root/SCENE
    require_plain(path)
    if path.read_bytes()!=project.saved_data:
        raise ProjectError("Saved scene changed while reviewing the proposed translation.")


def translate_with_review(project,names,offset,*,grid,dry_run,expected_plan):
    if expected_plan is not None and not re.fullmatch(r"[a-fA-F0-9]{64}",expected_plan):
        raise ProjectError("Expected the translation plan SHA-256 (64 hexadecimal digits).")
    _scene_unchanged(project)
    existing={obj.id:obj for obj in project.objects}
    # Use the actual mutation on this in-memory CLI project so validation,
    # snapping, and the proposed serialization cannot drift from normal apply.
    moved=project.translate_objects(names,offset,grid=grid)
    updated={obj.id:obj for obj in moved}
    plan={"beforeSceneSHA256":sha256(project.saved_data).hexdigest(),
          "afterSceneSHA256":sha256(json_bytes(project.scene_data()) if moved else project.saved_data).hexdigest(),
          "targets":[{"id":name,
                      "beforePosition":existing[name].as_data()["position"],
                      "afterPosition":updated.get(name,existing[name]).as_data()["position"]} for name in names]}
    # Bind resolved membership/order as well as scene bytes, including no-op
    # moves; a changed named selection must not silently apply a reviewed plan.
    digest=sha256(json_bytes(plan)).hexdigest()
    if expected_plan is not None and expected_plan.lower()!=digest:
        raise ProjectError("Translation plan SHA-256 differs from the reviewed plan.")
    _scene_unchanged(project)
    if moved and not dry_run:
        project.save()
    return {**plan,"planSHA256":digest,"changed":bool(moved),"saved":bool(moved and not dry_run)}
