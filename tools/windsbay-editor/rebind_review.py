"""Review an editor model rebind without touching the saved scene."""
from copy import copy
from dataclasses import replace
import hashlib
from pathlib import Path
import re
import tempfile

from project_model import ProjectError, SCENE, json_bytes, require_plain
from services import outside


REVIEW_SIZE=(800,480)


def scene_hash(data):
    return hashlib.sha256(data).hexdigest()


def validate_scene_file(project):
    path=project.root/SCENE
    require_plain(path)
    if path.read_bytes()!=project.saved_data:
        raise ProjectError("Saved scene changed while reviewing the proposed model rebind.")


def capture_comparison(project, before, changed, release, launcher, initial):
    # Lazy import keeps a text-only dry-run independent of the viewport.
    from runtime_viewport import ViewCamera, frame_inputs_stamp, render_frame

    if initial is None:
        raise ProjectError("Cannot safely stamp the preview inputs. Use --dry-run without --preview-dir.")
    center=tuple(sum(getattr(o,axis) for o in changed)/len(changed) for axis in ("x","y","z"))
    spread=max(max(abs(o.x-center[0]),abs(o.y-center[1]),abs(o.z-center[2])) for o in changed)
    camera=replace(ViewCamera(),distance=min(45.0,max(5.0,4.0+2.8*spread))).aim_at(center)
    rendered=[]
    for label,scene in (("before",before),("after",project)):
        validate_scene_file(project)
        if frame_inputs_stamp(project.root,release,launcher)!=initial:
            raise ProjectError("Preview inputs changed during model rebind; no comparison was saved.")
        data, renderer=render_frame(scene,release,launcher,camera,REVIEW_SIZE)
        if frame_inputs_stamp(project.root,release,launcher)!=initial:
            raise ProjectError("Preview inputs changed during model rebind; no comparison was saved.")
        rendered.append((label,data,renderer))
    validate_scene_file(project)
    return rendered,center,camera


def rebind_with_review(project,names,model,expected_model,release,launcher,*,dry_run=False,preview_dir=None,
                       expected_scene_sha256=None):
    project.require_editable()
    if preview_dir is not None and not dry_run:
        raise ProjectError("--preview-dir requires --dry-run; the saved scene was not changed.")
    validate_scene_file(project)
    previous_scene_sha=scene_hash(project.saved_data)
    if expected_scene_sha256 is not None:
        if not re.fullmatch(r"[a-fA-F0-9]{64}",expected_scene_sha256):
            raise ProjectError("Expected the saved scene SHA-256 (64 hexadecimal digits).")
        if expected_scene_sha256.lower()!=previous_scene_sha:
            raise ProjectError("Saved scene SHA-256 differs from the reviewed scene.")
    initial=None
    before=None
    output=None
    if preview_dir is not None:
        from runtime_viewport import frame_inputs_stamp
        output=outside(project,Path(preview_dir))
        require_plain(output.parent,directory=True)
        if output.exists():
            raise ProjectError("Choose a fresh comparison directory outside the project.")
        # Project.change replaces the object list; copy its current state for the
        # first frame and do not share mutation bookkeeping with the trial edit.
        before=copy(project)
        before.history=list(project.history)
        before.redo_stack=list(project.redo_stack)
        initial=frame_inputs_stamp(project.root,release,launcher)

    rebound=project.rebind_models(names,model,expected_model=expected_model)
    result={"objects":[item.as_data() for item in rebound]}
    if not dry_run:
        if rebound:
            project.save()
        return result

    validate_scene_file(project)
    result.update(saved=False,changed=bool(rebound),beforeModel=expected_model,afterModel=model,
                  beforeSceneSHA256=previous_scene_sha,
                  afterSceneSHA256=scene_hash(json_bytes(project.scene_data())) if rebound else previous_scene_sha,
                  preview=None)
    if output is not None and rebound:
        frames,center,camera=capture_comparison(project,before,rebound,release,launcher,initial)
        result["preview"] = {"directory":str(output),"dimensions":list(REVIEW_SIZE),
                             "cameraTarget":list(center),"cameraDistance":camera.distance,
                             "frames":{label:{"file":label+".png","sha256":scene_hash(data),"renderer":renderer}
                                       for label,data,renderer in frames}}
        # Never leave half a pair if capture failed or a file could not be written.
        with tempfile.TemporaryDirectory(prefix="wb-rebind-review-",dir=output.parent) as temp:
            bundle=Path(temp)/"pair"
            bundle.mkdir()
            for label,data,_ in frames:
                (bundle/(label+".png")).write_bytes(data)
            (bundle/"rebind-review.json").write_bytes(json_bytes(result))
            validate_scene_file(project)
            from runtime_viewport import frame_inputs_stamp
            if frame_inputs_stamp(project.root,release,launcher)!=initial:
                raise ProjectError("Preview inputs changed during model rebind; no comparison was saved.")
            bundle.rename(output)
    return result
