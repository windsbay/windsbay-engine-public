"""Read-only preflight for scene-referenced resources, before packaging."""
import struct

from dds_validation import dds_file_info
from project_model import ProjectError, require_plain, validate_resource
from resource_index import gm_info
from scene_bindings import binding_path, build_bindings, descriptors
from scene_triggers import OBSERVER_PATH, TRIGGER_PATH, read_scene_triggers, read_trigger_observer, validate_use_context
from scene_actions import ACTION_PATH, read_scene_actions
from scene_audio import AUDIO_PATH, scene_audio_issues
from scene_clip_transitions import TRANSITION_PATH, resolve_transitions
from npc_scene_actions import NPC_ACTION_PATH, read_npc_actions, require_action_budget
from scene_lighting import LIGHTING_PATH, read_lighting
from scene_camera import CAMERA_PATH, read_start_camera, runtime_camera_scripts
from scene_input import INPUT_PATH, read_input, runtime_input_script
from scene_lod import LOD_PATH, model_path, read_lod


def scene_preflight(project):
    issues = []
    checked_paths = {}
    checked_models = {}
    checked_textures = {}

    def plain(relative):
        if relative not in checked_paths:
            try:
                parts = validate_resource(relative).split("/")
                path = project.root
                for part in parts[:-1]:
                    path = path / part
                    require_plain(path, directory=True)
                require_plain(path / parts[-1])
                checked_paths[relative] = ""
            except FileNotFoundError:
                checked_paths[relative] = "Файл отсутствует."
            except (OSError, ValueError) as error:
                checked_paths[relative] = str(error)
        return checked_paths[relative]

    def issue(owner, path, detail):
        issues.append({"object": owner, "resource": path, "detail": detail})

    def check_texture(relative):
        if relative not in checked_textures:
            error = plain(relative)
            # GM files can share a texture. Check the same DDS payload contract
            # as import, once per scene check; leave other formats alone.
            if not error and relative.casefold().endswith(".dds"):
                try:
                    dds_file_info(project.root / relative)
                except (OSError, ValueError, struct.error) as failure:
                    error = str(failure)
            checked_textures[relative] = error
        return checked_textures[relative]

    def check_model(relative):
        if relative not in checked_models:
            error = plain(relative)
            findings = []
            if error:
                findings.append((relative, error))
            else:
                try:
                    textures, _ = gm_info(project.root / relative)
                except (OSError, ValueError, struct.error) as error:
                    findings.append((relative, str(error)))
                else:
                    for texture in dict.fromkeys(textures):
                        if error := check_texture(texture):
                            findings.append((texture, error))
            checked_models[relative] = findings
        return checked_models[relative]

    for relative in sorted(project.required):
        if project.editable and relative.startswith("resource/models/") and relative.casefold().endswith(".gm"):
            for path, error in check_model(relative):
                issue(None, path, f"{relative}: {error}" if path != relative else error)
        elif error := plain(relative):
            issue(None, relative, error)

    # Read only assets referenced by the live scene, including baked clip frames.
    # An unused, incomplete authoring template does not invalidate this scene.
    if project.editable:
        try:
            camera = read_start_camera(project.root)
            if camera is not None:
                runtime_camera_scripts(project.root, camera)
        except (OSError, ValueError, KeyError, TypeError) as error:
            issue(None, CAMERA_PATH, str(error))
        try:
            runtime_input_script(project.root, read_input(project.root))
        except (OSError, ValueError, KeyError, TypeError) as error:
            issue(None, INPUT_PATH, str(error))
        try:
            read_lighting(project.root)
        except (OSError, ValueError, KeyError, TypeError) as error:
            issue(None, LIGHTING_PATH, str(error))
        try:
            read_trigger_observer(project.root, project.objects)
        except (OSError, ValueError, KeyError, TypeError) as error:
            issue(None, OBSERVER_PATH, str(error))
        try:
            triggers = read_scene_triggers(project.root)
            validate_use_context(project.root,triggers,project.objects)
        except (OSError, ValueError) as error:
            issue(None, TRIGGER_PATH, str(error))
        else:
            try:
                issues.extend(scene_audio_issues(project.root, triggers, project.objects))
            except (OSError, ValueError, KeyError, TypeError) as error:
                issue(None, AUDIO_PATH, str(error))
            try:
                trigger_actions = read_scene_actions(project.root,triggers,project.objects)
            except (OSError, ValueError) as error:
                issue(None, ACTION_PATH, str(error))
            else:
                try:
                    require_action_budget(trigger_actions, read_npc_actions(project.root, project.objects))
                except (OSError, ValueError, KeyError, TypeError) as error:
                    issue(None, NPC_ACTION_PATH, str(error))
        try:
            if lod := read_lod(project.root, project.objects):
                for relative, error in check_model(model_path(lod[0]["farModel"])):
                    issue(lod[0]["object"], relative, error)
        except (OSError, ValueError, KeyError, TypeError, struct.error) as error:
            issue(None, LOD_PATH, str(error))
        try:
            transitions = resolve_transitions(project.root,project.objects)
        except (OSError, ValueError, KeyError, TypeError) as error:
            issue(None, TRANSITION_PATH, str(error))
            transitions = {}
        for obj in project.objects:
            models = [obj.model]
            bound = [binding_path(kind, value) for kind, value in
                     (("material", obj.material), ("clip", obj.clip)) if value]
            invalid = False
            for relative in bound:
                if error := plain(relative):
                    issue(obj.id, relative, error)
                    invalid = True
            if bound and not invalid:
                try:
                    _, frames, *_ = descriptors(project.root, obj)
                except (OSError, ValueError, KeyError, TypeError) as error:
                    issue(obj.id, ", ".join(bound), str(error))
                else:
                    models.extend(frames)
            if obj.id in transitions:
                models.extend(descriptors(project.root,transitions[obj.id][1])[1])
            for relative, error in dict.fromkeys(
                pair for model in dict.fromkeys(models) for pair in check_model(f"resource/models/{model}.gm")
            ):
                issue(obj.id, relative, error)
        if not issues:
            try:
                build_bindings(project.root, project.objects)
            except (OSError, ValueError, KeyError, TypeError) as error:
                issue(None, "Привязки сцены", str(error))
    return {"ok": not issues, "editable_scene": project.editable, "objects": len(project.objects),
            "issues": issues, "exitCode": int(bool(issues))}


def scene_issue_owner(item):
    owner = item.get("displayObject") or item["object"] or "Проект"
    if item.get("event"):
        return f"{owner} / {item['event']}"
    if trigger := item.get("trigger"):
        owner = f"Триггер {trigger}"
        if item.get("phase"):
            owner = f"{owner} / {item['phase']}"
    return owner


def require_preflight(report, *, operation="экспортом"):
    if report["ok"]:
        return
    lines = []
    for item in report["issues"][:12]:
        lines.append(f"{scene_issue_owner(item)} → {item['resource']}: {item['detail']}")
    if len(report["issues"]) > len(lines):
        lines.append(f"Остальные проблемы: {len(report['issues']) - len(lines)}. Полный список: check-scene.")
    raise ProjectError(f"Исправьте ресурсы перед {operation}:\n" + "\n".join(lines))
