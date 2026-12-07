"""Review batch transforms using the editor's normal scene validation."""
from hashlib import sha256
import re

from project_model import ProjectError, SCENE, json_bytes, require_plain


def _scene_unchanged(project,operation):
    path=project.root/SCENE
    require_plain(path)
    if path.read_bytes()!=project.saved_data:
        raise ProjectError(f"Saved scene changed while reviewing the proposed {operation.lower()}.")


def _review(project,names,apply,*,operation,dry_run,expected_plan,pivot=None,operation_id=None,axis_review=None,settings=None):
    if expected_plan is not None and not re.fullmatch(r"[a-fA-F0-9]{64}",expected_plan):
        raise ProjectError("Expected the translation plan SHA-256 (64 hexadecimal digits).")
    _scene_unchanged(project,operation)
    existing={obj.id:obj for obj in project.objects}
    # Use the actual mutation on this in-memory CLI project so validation,
    # snapping, and the proposed serialization cannot drift from normal apply.
    moved=apply()
    updated={obj.id:obj for obj in moved}
    targets=[]
    for name in names:
        before=existing[name]
        after=updated.get(name,before)
        row={"id":name,"beforePosition":before.as_data()["position"],
             "afterPosition":after.as_data()["position"]}
        if axis_review=="yaw":
            row.update(beforeYawDegrees=before.yaw,afterYawDegrees=after.yaw)
        elif axis_review=="scale":
            row.update(beforeScale=before.scale,afterScale=after.scale)
        targets.append(row)
    plan={"beforeSceneSHA256":sha256(project.saved_data).hexdigest(),
          "afterSceneSHA256":sha256(json_bytes(project.scene_data()) if moved else project.saved_data).hexdigest(),
          "targets":targets}
    if pivot is not None:
        # Keep translation digests stable; rotations additionally bind the
        # exact pivot even where two placements share the same coordinates.
        plan.update(operation=operation_id,pivot={"id":pivot,"position":existing[pivot].as_data()["position"]})
    if settings is not None:
        plan.update(settings)
    # Bind resolved membership/order as well as scene bytes, including no-op
    # moves; a changed named selection must not silently apply a reviewed plan.
    digest=sha256(json_bytes(plan)).hexdigest()
    if expected_plan is not None and expected_plan.lower()!=digest:
        raise ProjectError(f"{operation} plan SHA-256 differs from the reviewed plan.")
    _scene_unchanged(project,operation)
    if moved and not dry_run:
        project.save()
    return {**plan,"planSHA256":digest,"changed":bool(moved),"saved":bool(moved and not dry_run)}


def translate_with_review(project,names,offset,*,grid,dry_run,expected_plan):
    return _review(project,names,lambda:project.translate_objects(names,offset,grid=grid),
                   operation="Translation",dry_run=dry_run,expected_plan=expected_plan)


def rotate_with_review(project,pivot,names,degrees,*,angle,dry_run,expected_plan):
    return _review(project,names,lambda:project.rotate_objects(pivot,names,degrees,angle=angle),
                   operation="Rotation",dry_run=dry_run,expected_plan=expected_plan,
                   pivot=pivot,operation_id="rotate-group",axis_review="yaw")


def scale_with_review(project,pivot,names,factor,*,positions_only,dry_run,expected_plan):
    # Bind the selected mode even for factor=1, when both modes serialize the
    # same scene bytes: reviewing spacing alone must not approve full resize.
    return _review(project,names,lambda:project.scale_objects(pivot,names,factor,positions_only=positions_only),
                   operation="Scaling",dry_run=dry_run,expected_plan=expected_plan,
                   pivot=pivot,operation_id="scale-group",axis_review="scale",
                   settings={"factor":factor,"positionsOnly":positions_only})
