"""WindsBay Editor desktop application and CLI."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from project_model import Project, ProjectError, new_project
from services import TEMPLATE, defaults, export, launch, launch_saved_preview, require_native_frame, runtime_readiness
from scene_bindings import configure_npc
from scene_groups import make_group, place_group_series, update_group
from material_profiles import set_texture_quality
from reimport_resource import reimport


def main(argv=None):
    parser = argparse.ArgumentParser(description="WindsBay Editor 1.4.0")
    release, launcher = defaults()
    parser.add_argument("--release", type=Path, default=release)
    parser.add_argument("--launcher", type=Path, default=launcher)
    sub = parser.add_subparsers(dest="command")
    gui = sub.add_parser("gui", help="открыть редактор")
    gui.add_argument("project", type=Path, nargs="?")
    inspect = sub.add_parser("inspect", help="показать свойства проекта")
    inspect.add_argument("project", type=Path)
    create = sub.add_parser("new", help="создать проект из шаблона")
    create.add_argument("directory", type=Path)
    create.add_argument("--id", required=True)
    create.add_argument("--empty", action="store_true", help="без встроенной гавани и объектов")
    create.add_argument("--water", action="store_true", help="процедурная вода для пустой сцены")
    for action in ("add", "transform"):
        edit = sub.add_parser(action, help="разместить объект" if action == "add" else "изменить трансформацию")
        edit.add_argument("project", type=Path)
        edit.add_argument("id")
        if action == "add":
            edit.add_argument("model")
        edit.add_argument("--position", nargs=3, type=float, required=True, metavar=("X", "Y", "Z"))
        edit.add_argument("--yaw", type=float, default=0.0, help="поворот в градусах")
        edit.add_argument("--scale", type=float, default=None)
    save_pick = sub.add_parser("save-selection", help="Save a reusable editor-only set of scene object IDs")
    save_pick.add_argument("project",type=Path)
    save_pick.add_argument("name")
    save_pick.add_argument("members",nargs="+")
    save_pick.add_argument("--replace",action="store_true",help="Replace an existing set explicitly")
    list_picks = sub.add_parser("list-selections", help="List named editor selections and missing object IDs")
    list_picks.add_argument("project",type=Path)
    describe_pick = sub.add_parser("describe-selection", help="Inspect one saved selection and its live scene objects")
    describe_pick.add_argument("project",type=Path)
    describe_pick.add_argument("name")
    rename_pick = sub.add_parser("rename-selection", help="Rename an editor selection without changing its object IDs")
    rename_pick.add_argument("project",type=Path)
    rename_pick.add_argument("name")
    rename_pick.add_argument("new_name")
    remove_pick = sub.add_parser("remove-selection", help="Remove an editor selection, not its scene objects")
    remove_pick.add_argument("project",type=Path)
    remove_pick.add_argument("name")
    duplicate = sub.add_parser("duplicate", help="дублировать объект")
    duplicate.add_argument("project", type=Path)
    duplicate.add_argument("id")
    duplicate.add_argument("--name")
    duplicate_group = sub.add_parser("duplicate-group", help="Copy selected linked placements with one common offset and an explicit ID prefix")
    duplicate_group.add_argument("project",type=Path)
    duplicate_group.add_argument("ids",nargs="+")
    duplicate_group.add_argument("--prefix",required=True)
    duplicate_group.add_argument("--offset",type=float,nargs=3,required=True,metavar=("X","Y","Z"))
    move = sub.add_parser("translate", help="сместить несколько объектов одним вектором")
    move.add_argument("project", type=Path)
    move.add_argument("ids", nargs="+")
    move.add_argument("--offset", required=True, type=float, nargs=3, metavar=("X", "Y", "Z"))
    move.add_argument("--grid", default=0.0, type=float, help="привязать только смещение к сетке")
    move.add_argument("--dry-run",action="store_true",help="Report the exact targets and resulting positions without saving")
    move.add_argument("--expected-plan-sha256",help="Require the exact plan returned by an earlier translate --dry-run")
    rebind_model = sub.add_parser("rebind-model", help="Change the GM of selected objects while keeping their saved bindings and transforms")
    rebind_model.add_argument("project",type=Path)
    rebind_model.add_argument("model")
    rebind_model.add_argument("ids",nargs="+")
    rebind_model.add_argument("--expected-model",required=True)
    rebind_model.add_argument("--dry-run",action="store_true",help="Validate and report the proposed change without saving")
    rebind_model.add_argument("--preview-dir",type=Path,help="With --dry-run, save before/after D3D11 to a fresh directory")
    rebind_model.add_argument("--expected-scene-sha256",help="Require the exact saved scene reviewed in a previous dry-run")
    rotate = sub.add_parser("rotate-group", help="повернуть объекты вокруг выбранной точки")
    rotate.add_argument("project", type=Path)
    rotate.add_argument("pivot")
    rotate.add_argument("ids", nargs="+")
    rotate.add_argument("--degrees", required=True, type=float)
    rotate.add_argument("--angle", default=0.0, type=float, help="привязать угол к указанному шагу")
    rotate.add_argument("--dry-run",action="store_true",help="Report the exact targets, pivot and resulting transforms without saving")
    rotate.add_argument("--expected-plan-sha256",help="Require the exact plan returned by an earlier rotate-group --dry-run")
    mirror = sub.add_parser("mirror-group", help="Reflect selected placements through an anchored vertical plane, without mirroring mesh geometry")
    mirror.add_argument("project",type=Path)
    mirror.add_argument("pivot")
    mirror.add_argument("ids",nargs="+")
    mirror.add_argument("--axis",choices=("x","z"),required=True,help="World coordinate to reflect")
    mirror.add_argument("--positions-only",action="store_true",help="Keep existing object facing")
    aim = sub.add_parser("aim-group", help="Point selected objects toward a fixed object, changing only yaw")
    aim.add_argument("project",type=Path)
    aim.add_argument("anchor")
    aim.add_argument("ids",nargs="+")
    aim.add_argument("--away",action="store_true",help="Point away from the anchor instead")
    aim.add_argument("--yaw-offset",type=float,default=0.0,help="Degrees added to each object's heading")
    scale_group = sub.add_parser("scale-group", help="масштабировать объекты вокруг выбранной точки")
    scale_group.add_argument("project", type=Path)
    scale_group.add_argument("pivot")
    scale_group.add_argument("ids", nargs="+")
    scale_group.add_argument("--factor", required=True, type=float)
    scale_group.add_argument("--positions-only", action="store_true", help="не изменять размеры моделей")
    scale_group.add_argument("--dry-run",action="store_true",help="Report proposed spacing and size changes without saving")
    scale_group.add_argument("--expected-plan-sha256",help="Require the exact plan returned by scale-group --dry-run")
    binding = sub.add_parser("bind", help="назначить материал и клип объекта")
    binding.add_argument("project", type=Path)
    binding.add_argument("id")
    binding.add_argument("--material")
    binding.add_argument("--clip")
    replace = sub.add_parser("reimport", help="переимпортировать ресурс с сохранением ID")
    replace.add_argument("project", type=Path)
    replace.add_argument("resource", help="существующий относительный путь resource/...")
    replace.add_argument("source", type=Path)
    glb = sub.add_parser("import-glb", help="импортировать статическую GLB как модель проекта")
    glb.add_argument("project", type=Path)
    glb.add_argument("source", type=Path)
    glb.add_argument("--asset-id", required=True)
    glb.add_argument("--replace-existing", action="store_true",
                     help="заменить существующую статическую модель, сохранив её ID")
    clip = sub.add_parser("import-clip", help="запечь анимацию скелетной GLB и добавить клип в проект")
    clip.add_argument("project", type=Path)
    clip.add_argument("source", type=Path)
    clip.add_argument("--asset-id", required=True)
    clip.add_argument("--animation", type=int, required=True, help="индекс анимации, начиная с нуля")
    clip.add_argument("--frames", type=int, default=8, help="число GM-поз от 2 до 16")
    godot_prepare = sub.add_parser("godot-prepare", help="подготовить копию сцены для 3D-редактора Godot")
    godot_prepare.add_argument("project", type=Path)
    godot_prepare.add_argument("workspace", type=Path)
    godot_prepare.add_argument("--previews", type=Path, required=True, help="каталог GLB с именами моделей GM")
    godot_prepare.add_argument("--godot", type=Path, required=True)
    godot_open = sub.add_parser("godot-open", help="открыть подготовленную сцену в 3D-редакторе Godot")
    godot_open.add_argument("workspace", type=Path)
    godot_open.add_argument("--godot", type=Path, required=True)
    godot_apply = sub.add_parser("godot-apply", help="применить расстановку из Godot к новой копии проекта")
    godot_apply.add_argument("project", type=Path)
    godot_apply.add_argument("workspace", type=Path)
    godot_apply.add_argument("directory", type=Path)
    godot_apply.add_argument("--godot", type=Path, required=True)
    godot_build = sub.add_parser("godot-build", help="собрать сцену Godot в новый ZIP WindsBay")
    godot_build.add_argument("project", type=Path)
    godot_build.add_argument("workspace", type=Path)
    godot_build.add_argument("archive", type=Path)
    godot_build.add_argument("--godot", type=Path, required=True)
    godot_material = sub.add_parser("import-godot-material", help="получить материал WindsBay из GLB")
    godot_material.add_argument("project", type=Path)
    godot_material.add_argument("source", type=Path)
    godot_material.add_argument("--asset-id", required=True)
    godot_material.add_argument("--material-index", type=int, default=0)
    godot_material.add_argument("--godot", type=Path, required=True)
    fbx = sub.add_parser("import-fbx", help="импорт одной статической FBX-модели через Blender 4.5")
    fbx.add_argument("project", type=Path)
    fbx.add_argument("source", type=Path)
    fbx.add_argument("--asset-id", required=True)
    fbx.add_argument("--blender", type=Path, required=True)
    fbx.add_argument("--expected-fbx-sha256")
    fbx.add_argument("--diffuse-dds", help="Existing project resource/textures/<name>.dds: one opaque BC1 surface")
    fbx_check = sub.add_parser("inspect-fbx", help="Validate a static FBX and report converted X/Y/Z dimensions without creating a project resource")
    fbx_check.add_argument("source", type=Path)
    fbx_check.add_argument("--asset-id", required=True)
    fbx_check.add_argument("--blender", type=Path, required=True)
    fbx_check.add_argument("--expected-size-meters", type=float, nargs=3, metavar=("X", "Y", "Z"))
    fbx_check.add_argument("--tolerance-meters", type=float, default=0.01)
    fbx_update = sub.add_parser("reimport-fbx", help="Replace a static FBX mesh without changing its resource ID")
    fbx_update.add_argument("project", type=Path)
    fbx_update.add_argument("source", type=Path)
    fbx_update.add_argument("--asset-id", required=True)
    fbx_update.add_argument("--blender", type=Path, required=True)
    fbx_update.add_argument("--expected-mesh-sha256", required=True)
    fbx_update.add_argument("--expected-fbx-sha256")
    fbx_update.add_argument("--keep-diffuse-dds-sha256",
                            help="Confirm the only DDS already referenced by the current textured FBX GM")
    fbx_diffuse = sub.add_parser("replace-fbx-diffuse", help="Replace the single DDS of a static FBX GM without reimporting geometry")
    fbx_diffuse.add_argument("project",type=Path)
    fbx_diffuse.add_argument("--asset-id",required=True)
    fbx_diffuse.add_argument("--diffuse-dds",required=True)
    fbx_diffuse.add_argument("--expected-mesh-sha256",required=True)
    fbx_diffuse.add_argument("--expected-previous-dds-sha256",required=True)
    fbx_diffuse.add_argument("--expected-new-dds-sha256",required=True)
    group = sub.add_parser("make-group", help="сохранить объекты как переиспользуемую группу")
    group.add_argument("project", type=Path)
    group.add_argument("group")
    group.add_argument("members", nargs="+", help="первый id задаёт начало и ориентацию")
    pack_kit = sub.add_parser("export-group-kit", help="Export a source-only portable group with exact resources")
    pack_kit.add_argument("project", type=Path)
    pack_kit.add_argument("group")
    pack_kit.add_argument("archive", type=Path)
    verify_kit = sub.add_parser("verify-group-kit", help="Validate a portable group including resource dependencies")
    verify_kit.add_argument("archive", type=Path)
    verify_kit.add_argument("--sha256")
    import_kit = sub.add_parser("import-group-kit", help="Import a portable group without overwriting local resources")
    import_kit.add_argument("project", type=Path)
    import_kit.add_argument("archive", type=Path)
    import_kit.add_argument("--sha256")
    update_kit = sub.add_parser("update-group", help="Refresh an existing template from scene objects")
    update_kit.add_argument("project", type=Path)
    update_kit.add_argument("group")
    update_kit.add_argument("members", nargs="+", help="Object IDs or saved selection; first object is the anchor")
    update_mode = update_kit.add_mutually_exclusive_group(required=True)
    update_mode.add_argument("--dry-run", action="store_true", help="Review old and proposed template without writing")
    update_mode.add_argument("--expected-plan-sha256", help="Apply the exact reviewed template update")
    placement = sub.add_parser("place-group", help="разместить новую копию группы")
    placement.add_argument("project", type=Path)
    placement.add_argument("group")
    placement.add_argument("prefix")
    placement.add_argument("--position", type=float, nargs=3, required=True, metavar=("X", "Y", "Z"))
    placement.add_argument("--yaw", type=float, default=0.0)
    placement.add_argument("--scale", type=float, default=1.0)
    placement.add_argument("--also", action="append", nargs=6, default=[],
                           metavar=("PREFIX","X","Y","Z","YAW","SCALE"),
                           help="Add an explicit pose for the same group; all instances are saved together")
    placement.add_argument("--dry-run", action="store_true", help="Report every new object without saving")
    variant = sub.add_parser("apply-group-variant", help="Review and replace exact saved group members")
    variant.add_argument("project", type=Path)
    variant.add_argument("before")
    variant.add_argument("after")
    variant.add_argument("--prefix", required=True)
    variant.add_argument("--position", type=float, nargs=3, required=True, metavar=("X","Y","Z"))
    variant.add_argument("--yaw", type=float, default=0.0)
    variant.add_argument("--scale", type=float, default=1.0)
    decision = variant.add_mutually_exclusive_group(required=True)
    decision.add_argument("--dry-run", action="store_true")
    decision.add_argument("--apply-plan", dest="expected_plan_sha256", metavar="SHA256")
    panel = sub.add_parser("create-bsp-panel", help="Author a wall or floor GM with a planar BSP leaf")
    panel.add_argument("project", type=Path)
    panel.add_argument("id")
    panel.add_argument("--plane", choices=("wall","floor"), required=True)
    panel.add_argument("--width", type=float, required=True, help="Local X extent, in engine units")
    panel.add_argument("--length", type=float, required=True, help="Height for a wall, depth for a floor")
    material = sub.add_parser("create-material", help="Author a native v1 diffuse material from project DDS and FX resources")
    material.add_argument("project", type=Path)
    material.add_argument("id")
    material.add_argument("--fx", required=True)
    material.add_argument("--technique", required=True)
    material.add_argument("--low", required=True)
    material.add_argument("--high", required=True)
    revise_material = sub.add_parser("update-material", help="Review and update an existing native v1 diffuse material")
    revise_material.add_argument("project", type=Path)
    revise_material.add_argument("id")
    for option in ("fx", "technique", "low", "high"):
        revise_material.add_argument("--"+option, required=True)
    decision = revise_material.add_mutually_exclusive_group(required=True)
    decision.add_argument("--dry-run", action="store_true", help="Review the exact plan without changing files")
    decision.add_argument("--expected-plan-sha256", help="Apply only the exact previously reviewed plan")
    quality = sub.add_parser("texture-quality", help="выбрать разрешение текстур в сборке и предпросмотре")
    quality.add_argument("project", type=Path)
    quality.add_argument("mode", choices=("low", "high"))
    quality.add_argument("--dry-run", action="store_true", help="Report projected DDS and GM aliases without writing")
    actor = sub.add_parser("configure-npc", help="настроить патруль и взаимодействие клипа")
    actor.add_argument("project", type=Path)
    actor.add_argument("clip")
    patrol = actor.add_mutually_exclusive_group(required=True)
    patrol.add_argument("--offset", type=float, nargs=2, metavar=("DX", "DZ"),
                        help="Legacy two-point patrol; requires --seconds for one leg")
    patrol.add_argument("--waypoint", action="append", type=float, nargs=4,
                        metavar=("DX","DZ","TRAVEL","HOLD"),
                        help="Timed patrol leg; repeat 2–8 times, ending at DX/DZ 0/0")
    actor.add_argument("--seconds", type=float)
    actor.add_argument("--radius", type=float, required=True)
    actor.add_argument("--cue", required=True)
    trigger = sub.add_parser("configure-trigger", help="Author a native 3D trigger zone")
    trigger.add_argument("project", type=Path)
    trigger.add_argument("id")
    trigger.add_argument("--cue", required=True)
    trigger.add_argument("--min", dest="minimum", type=float, nargs=3, required=True, metavar=("X", "Y", "Z"))
    trigger.add_argument("--max", dest="maximum", type=float, nargs=3, required=True, metavar=("X", "Y", "Z"))
    trigger_mode = trigger.add_mutually_exclusive_group()
    trigger_mode.add_argument("--once", action="store_true", help="Emit only the first entry until scene reload")
    trigger_mode.add_argument("--dwell-ms", type=int, help="Require 250..5000 ms of fresh in-zone position samples")
    trigger_mode.add_argument("--use-toggle", action="store_true", help="Toggle only on stock Interact inside the zone")
    trigger.add_argument("--replace-existing", action="store_true")
    rename_event = sub.add_parser("fork-renamed-trigger", help="Copy a stock scene with one reviewed trigger ID rename")
    rename_event.add_argument("project", type=Path)
    rename_event.add_argument("old")
    rename_event.add_argument("new")
    rename_event.add_argument("destination", type=Path)
    decision = rename_event.add_mutually_exclusive_group(required=True)
    decision.add_argument("--dry-run", action="store_true")
    decision.add_argument("--apply-plan", dest="expected_plan_sha256", metavar="SHA256")
    zones = sub.add_parser("list-triggers", help="List authored trigger zones without editing the project")
    zones.add_argument("project", type=Path)
    from scene_lighting import PROFILES
    rename_place = sub.add_parser("fork-renamed-placement", help="Review and copy a stock scene with one static placement ID changed")
    rename_place.add_argument("project", type=Path)
    rename_place.add_argument("old")
    rename_place.add_argument("new")
    rename_place.add_argument("destination", type=Path)
    rename_review = rename_place.add_mutually_exclusive_group(required=True)
    rename_review.add_argument("--dry-run", action="store_true")
    rename_review.add_argument("--apply-plan")
    scene_fork = sub.add_parser("fork-saved-scene", help="Copy the reviewed authoring closure of one saved stock static scene")
    scene_fork.add_argument("project", type=Path)
    scene_fork.add_argument("destination", type=Path)
    scene_fork.add_argument("--id", required=True, dest="new_project_id")
    copy_mode = scene_fork.add_mutually_exclusive_group(required=True)
    copy_mode.add_argument("--dry-run", action="store_true")
    copy_mode.add_argument("--apply-plan", dest="expected_plan_sha256", metavar="SHA256")
    fork = sub.add_parser("fork-without-placement", help="Create a reviewed editable copy without one saved placement")
    fork.add_argument("project", type=Path)
    fork.add_argument("object")
    fork.add_argument("destination", type=Path)
    fork_review = fork.add_mutually_exclusive_group(required=True)
    fork_review.add_argument("--dry-run", action="store_true")
    fork_review.add_argument("--expected-plan-sha256")

    lod = sub.add_parser("configure-scene-lod", help="Author one static native render LOD")
    lod.add_argument("project", type=Path)
    lod.add_argument("--object")
    lod.add_argument("--far-model")
    lod.add_argument("--distance", type=float)
    lod.add_argument("--hysteresis", type=float)
    lod.add_argument("--remove", action="store_true")
    camera = sub.add_parser("configure-start-camera", help="Author the native scene's initial view")
    camera.add_argument("project", type=Path)
    camera.add_argument("--position", type=float, nargs=3, required=True, metavar=("X", "Y", "Z"))
    camera.add_argument("--pitch", type=float, required=True)
    camera.add_argument("--yaw", type=float, required=True)
    camera.add_argument("--distance", type=float, default=5.0)
    show = sub.add_parser("show-start-camera", help="Read the native scene's initial view")
    show.add_argument("project", type=Path)
    for command_name in ("configure-scene-audio", "remove-scene-audio", "list-scene-audio"):
        audio = sub.add_parser(command_name, help="Manage native trigger-edge PCM WAV cues")
        audio.add_argument("project", type=Path)
        if command_name != "list-scene-audio":
            audio.add_argument("trigger")
            audio.add_argument("phase", choices=("enter", "exit"))
        if command_name == "configure-scene-audio":
            audio.add_argument("--wav", required=True)
            audio.add_argument("--gain", type=float, default=0.5)
            audio.add_argument("--replace-existing", action="store_true")
    mix = sub.add_parser("mix-scene-audio", help="Review and save a gain balance for existing scene PCM cues")
    mix.add_argument("project", type=Path)
    mix.add_argument("--edge", action="append", nargs=3, default=[], metavar=("TRIGGER","PHASE","GAIN"))
    mix.add_argument("--clip", action="append", nargs=3, default=[], metavar=("OBJECT","EVENT","GAIN"))
    decision = mix.add_mutually_exclusive_group(required=True)
    decision.add_argument("--dry-run", action="store_true")
    decision.add_argument("--apply-plan", dest="expected_plan_sha256", metavar="SHA256")
    relink_audio = sub.add_parser("relink-scene-audio", help="Restore a missing shared WAV across existing stock PCM cues")
    relink_audio.add_argument("project", type=Path)
    relink_audio.add_argument("missing")
    relink_audio.add_argument("replacement")
    choice = relink_audio.add_mutually_exclusive_group(required=True)
    choice.add_argument("--dry-run", action="store_true")
    choice.add_argument("--apply-plan", dest="expected_plan_sha256", metavar="SHA256")
    for clip_audio_command in ("configure-clip-audio", "remove-clip-audio"):
        clip_audio = sub.add_parser(clip_audio_command, help="Manage one-shot PCM WAV on a named baked clip event")
        clip_audio.add_argument("project", type=Path)
        clip_audio.add_argument("object")
        clip_audio.add_argument("event")
        if clip_audio_command == "configure-clip-audio":
            clip_audio.add_argument("--wav", required=True)
            clip_audio.add_argument("--gain", type=float, default=0.5)
            clip_audio.add_argument("--replace-existing", action="store_true")
    for animation_command in ("configure-clip-transition", "configure-clip-sequence", "remove-clip-transition", "list-clip-transitions"):
        anim = sub.add_parser(animation_command, help="Manage native two-state baked clip transitions")
        anim.add_argument("project", type=Path)
        if animation_command != "list-clip-transitions":
            anim.add_argument("object")
        if animation_command == "configure-clip-transition":
            anim.add_argument("trigger")
        if animation_command in ("configure-clip-transition", "configure-clip-sequence"):
            anim.add_argument("alternate")
            anim.add_argument("--replace-existing", action="store_true")
    frame_event = sub.add_parser("configure-clip-event", help="Author an existing baked clip frame marker")
    frame_event.add_argument("project", type=Path)
    frame_event.add_argument("clip")
    frame_event.add_argument("event")
    marker_action = frame_event.add_mutually_exclusive_group(required=True)
    marker_action.add_argument("--add", type=int, metavar="FRAME")
    marker_action.add_argument("--move", type=int, nargs=2, metavar=("FROM", "TO"))
    marker_action.add_argument("--remove", type=int, metavar="FRAME")
    frame_event.add_argument("--dry-run", action="store_true")

    lighting = sub.add_parser("configure-lighting", help="Author native D3D11 environment lighting")
    lighting.add_argument("project", type=Path)
    lighting.add_argument("profile", choices=PROFILES)
    lighting.add_argument("--sun-direction", type=float, nargs=3, metavar=("X", "Y", "Z"),
                          help="author one above-horizon D3D11 directional source; requires direct-only rendering")
    lighting.add_argument("--point-light", type=float, nargs=8,
                          metavar=("X", "Y", "Z", "RADIUS", "R", "G", "B", "INTENSITY"),
                          help="author one world-space direct-only D3D11 point light (linear RGB)")
    lighting.add_argument("--sun-shadows", action="store_true")
    lighting.add_argument("--contact-shadows", action="store_true")
    lighting.add_argument("--harbor-water", action="store_true")
    lighting.add_argument("--harbor-shore", action="store_true")
    controls = sub.add_parser("configure-input", help="Remap existing stock Interact and movement keys for this project")
    controls.add_argument("project", type=Path)
    controls.add_argument("--interact", metavar="A-Z")
    controls.add_argument("--forward", metavar="A-Z")
    controls.add_argument("--left", metavar="A-Z")
    controls.add_argument("--right", metavar="A-Z")
    controls.add_argument("--back", metavar="A-Z")
    controls.add_argument("--reset", action="store_true", help="restore stock E interaction and WASD movement")
    import_controls = sub.add_parser("import-input", help="Review and transfer an existing stock input snapshot")
    import_controls.add_argument("project", type=Path)
    import_controls.add_argument("snapshot", type=Path)
    import_controls.add_argument("--replace-existing", action="store_true")
    import_decision = import_controls.add_mutually_exclusive_group(required=True)
    import_decision.add_argument("--dry-run", action="store_true")
    import_decision.add_argument("--apply-plan")
    show_controls = sub.add_parser("show-input", help="Read project-local stock input bindings")
    show_controls.add_argument("project", type=Path)
    show = sub.add_parser("show-lighting", help="Read the authored D3D11 environment settings")
    show.add_argument("project", type=Path)
    observer = sub.add_parser("configure-trigger-observer", help="Select the native position source for trigger zones")
    observer.add_argument("project", type=Path)
    source = observer.add_mutually_exclusive_group(required=True)
    source.add_argument("--npc", metavar="OBJECT")
    source.add_argument("--external", action="store_true")
    action = sub.add_parser("configure-scene-action", help="Move a native scene object when a trigger changes")
    action.add_argument("project", type=Path)
    action.add_argument("trigger")
    action.add_argument("phase", choices=("enter","exit"))
    action.add_argument("object")
    action.add_argument("--position", type=float, nargs=3, required=True, metavar=("X","Y","Z"))
    action.add_argument("--yaw", type=float, required=True)
    action.add_argument("--scale", type=float, required=True)
    action.add_argument("--seconds", type=float, required=True)
    action.add_argument("--requires-flag", help="Require a live project-supplied milestone flag")
    action.add_argument("--replace-existing", action="store_true")
    for command_name in ("remove-trigger", "remove-scene-action"):
        retire = sub.add_parser(command_name, help="Review and retire one saved native trigger or action")
        retire.add_argument("project", type=Path)
        retire.add_argument("trigger")
        if command_name == "remove-scene-action":
            retire.add_argument("phase", choices=("enter","exit"))
            retire.add_argument("object")
        review = retire.add_mutually_exclusive_group(required=True)
        review.add_argument("--dry-run", action="store_true", help="List the exact removal or blockers without editing")
        review.add_argument("--expected-plan-sha256", help="Apply only the exact previously reviewed removal")
    actions = sub.add_parser("list-scene-actions", help="List authored trigger actions")
    actions.add_argument("project", type=Path)
    npc_action = sub.add_parser("configure-npc-action", help="Toggle an object on native NPC interaction")
    npc_action.add_argument("project", type=Path)
    npc_action.add_argument("npc")
    npc_action.add_argument("object")
    npc_action.add_argument("--position", type=float, nargs=3, required=True, metavar=("X", "Y", "Z"))
    npc_action.add_argument("--yaw", type=float, required=True)
    npc_action.add_argument("--scale", type=float, required=True)
    npc_action.add_argument("--seconds", type=float, required=True)
    npc_action.add_argument("--replace-existing", action="store_true")
    npc_actions = sub.add_parser("list-npc-actions", help="List authored NPC interaction actions")
    npc_actions.add_argument("project", type=Path)
    remove_npc = sub.add_parser("remove-npc-action", help="Remove the authored NPC action for a static object")
    remove_npc.add_argument("project", type=Path)
    remove_npc.add_argument("object")
    extension = sub.add_parser("install-extension")
    extension.add_argument("project", type=Path)
    extension.add_argument("source", type=Path)
    preview = sub.add_parser("launch")
    preview.add_argument("project", type=Path)
    preview.add_argument("instance", type=Path)
    preview.add_argument("--diagnostic", action="store_true")
    preview.add_argument("--wait", action="store_true")
    preview.add_argument("--adapter", choices=("hardware", "warp"), default="hardware",
                         help="WARP предназначен только для --diagnostic (без окна)")
    saved = sub.add_parser("preview", help="запустить сохранённую сцену с новым профилем")
    saved.add_argument("project", type=Path)
    saved.add_argument("directory", type=Path)
    alternate = saved.add_mutually_exclusive_group()
    alternate.add_argument("--alternate-scene", type=Path,
                       help="review one compatible static scene-v1 snapshot alongside the saved primary scene")
    alternate.add_argument("--alternate-project", type=Path,
                           help="stage one separate saved static project's referenced GM/DDS resources")
    alternate.add_argument("--catalog-scene", nargs=2, action="append", metavar=("NAME","SNAPSHOT"),
                           help="stage 2-7 saved v1 scenes over the primary resource root")
    alternate.add_argument("--require-bsp", action="append", metavar="OBJECT",
                           help="Require a verified stock planar BSP provider before single-scene preview")
    saved.add_argument("--diagnostic", action="store_true")
    saved.add_argument("--wait", action="store_true")
    saved.add_argument("--adapter", choices=("hardware", "warp"), default="hardware",
                       help="WARP предназначен только для --diagnostic (без окна)")
    bundle = sub.add_parser("build", aliases=["export"], help="собрать запускаемый ZIP")
    bundle.add_argument("project", type=Path)
    bundle.add_argument("archive", type=Path)
    pair_export = bundle.add_mutually_exclusive_group()
    pair_export.add_argument("--alternate-scene", type=Path,
                        help="include one compatible static scene-v1 snapshot alongside the primary scene")
    pair_export.add_argument("--alternate-project", type=Path,
                             help="include one separate static project's reviewed GM/DDS closure")
    pair_export.add_argument("--catalog-scene", nargs=2, action="append", metavar=("NAME","SNAPSHOT"),
                             help="include 2-7 saved static v1 scenes over the primary resource root")
    check = sub.add_parser("check-scene", help="Проверить ресурсы без экспорта")
    check.add_argument("project", type=Path)
    bsp = sub.add_parser("inspect-scene-bsp", help="Inspect saved GM BSP providers without launching")
    bsp.add_argument("project", type=Path)
    bsp.add_argument("--require", action="append", default=[], metavar="OBJECT",
                     help="Require a verified planar BSP leaf on this saved static placement (repeatable)")
    uses = sub.add_parser("uses-resource", help="показать объекты, использующие ресурс сцены")
    uses.add_argument("project", type=Path)
    uses.add_argument("resource", help="путь от resource/...")
    bound = sub.add_parser("object-resources", help="проверить фактические ресурсы объекта")
    bound.add_argument("project", type=Path)
    bound.add_argument("id")
    compare = sub.add_parser("compare-scene-resources", help="Compare the bound resources of two saved scenes without changing them")
    compare.add_argument("project", type=Path, help="source authored project")
    compare.add_argument("target", type=Path, help="separate target authored project")
    recovery = sub.add_parser("recover-scene", help="Inspect or safely fork a validated unsaved editor recovery")
    recovery.add_argument("project", type=Path)
    recovery_mode = recovery.add_mutually_exclusive_group(required=True)
    recovery_mode.add_argument("--inspect", action="store_true")
    recovery_mode.add_argument("--to", type=Path, help="New recovery project folder on Windows")
    recovery_mode.add_argument("--preview", type=Path, help="Run a pinned draft in a new hidden native diagnostic instance")
    recovery.add_argument("--sha256", help="Pin the exact recovery snapshot reported by --inspect")
    repeat = sub.add_parser("repeat-preview", help="Compare two exact captures and D3D11 draw/upload counters")
    repeat.add_argument("project", type=Path)
    repeat.add_argument("directory", type=Path, help="New output directory with two isolated diagnostics")
    repeat.add_argument("--adapter", choices=("hardware", "warp"), required=True)
    verify_bundle = sub.add_parser("verify-export", help="проверить ZIP экспорта без распаковки и запуска")
    verify_bundle.add_argument("archive", type=Path)
    verify_bundle.add_argument("--sha256", help="ожидаемый SHA-256 архива из независимого источника")
    restore_bundle = sub.add_parser("restore-export", help="Restore a SHA-pinned guarded export into a new Windows directory")
    restore_bundle.add_argument("archive", type=Path)
    restore_bundle.add_argument("destination", type=Path)
    restore_bundle.add_argument("--sha256", required=True, help="Independently supplied SHA-256 of the entire archive")
    sub.add_parser("runtime-info", help="проверить комплект D3D11 без запуска")
    check_release = sub.add_parser("release-check", help="Audit guarded Windows x64 release inputs without executing them")
    check_release.add_argument("--tool", type=Path, action="append", default=[],
                               help="additional explicit x64 PE file to audit; repeat for its sidecar binaries")
    check_release.add_argument("--project", type=Path, help="also check a selected saved scene and its runtime requirements")
    inventory = sub.add_parser("pcm-inventory", help="Inventory explicit PCM PE files without packaging or qualifying them")
    inventory.add_argument("engine", type=Path, help="existing engine.exe; read in place")
    inventory.add_argument("allocator_directory", type=Path, help="existing directory for the two pinned allocator files")
    inventory.add_argument("--viewer", type=Path, help="optional existing WindsBay D3D11 viewer, separate from runtime")
    provenance = sub.add_parser("verify-release-provenance", help="Review exact PCM archive notices and local source evidence without releasing")
    provenance.add_argument("archive", type=Path)
    provenance.add_argument("--sha256", required=True, help="independent SHA-256 of the entire archive")
    provenance.add_argument("--evidence", type=Path)
    provenance.add_argument("--evidence-sha256")
    provenance.add_argument("--evidence-directory", type=Path)
    options = parser.parse_args(argv)
    try:
        command = options.command or "gui"
        if command == "gui":
            from editor_ui import run
            run(getattr(options, "project", None), options.release, options.launcher)
            return 0
        if command == "runtime-info":
            result = runtime_readiness(options.release, options.launcher)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result["ready"] else 1
        if command == "pcm-inventory":
            from pcm_inventory import pcm_inventory
            result = pcm_inventory(options.engine, options.allocator_directory, options.viewer)
        elif command == "check-scene":
            from dependency_readiness import check_scene_dependencies
            result = check_scene_dependencies(options.project)
        elif command == "verify-release-provenance":
            from release_provenance import release_provenance
            result = release_provenance(options.archive, options.sha256, evidence=options.evidence,
                                        evidence_pin=options.evidence_sha256, evidence_root=options.evidence_directory)
        elif command == "release-check":
            from release_readiness import release_check
            result = release_check(options.release, options.launcher, options.tool, options.project)
        elif command == "verify-export":
            from verify_export import verify_export
            result = verify_export(options.archive, options.sha256)
        elif command == "restore-export":
            from restore_export import restore_export
            result = restore_export(options.archive, options.destination, options.sha256)
        elif command == "verify-group-kit":
            from group_package import verify_group_kit
            result = verify_group_kit(options.archive, options.sha256)
        elif command == "inspect-fbx":
            from fbx_integration import inspect_fbx
            result = inspect_fbx(options.source, options.asset_id, options.blender,
                                 expected_size=options.expected_size_meters, tolerance=options.tolerance_meters)
        elif command == "new":
            result = new_project(TEMPLATE, options.directory, options.id, empty=options.empty, water=options.water).inspect()
        elif command == "godot-open":
            from godot_placements import open_scene

            result = open_scene(options.workspace, options.godot)
        else:
            project = Project(options.project)
            if command in {"translate","duplicate-group","rebind-model","rotate-group",
                           "mirror-group","aim-group","scale-group"}:
                from scene_selection import resolve_selection_ids
                options.ids=resolve_selection_ids(project,options.ids)
            if command == "inspect":
                result = project.inspect()
            elif command == "compare-scene-resources":
                from scene_resource_compare import compare_scene_resources
                result = compare_scene_resources(project, Project(options.target))
            elif command == "inspect-scene-bsp":
                from scene_bsp import inspect_scene_bsp
                result = inspect_scene_bsp(project, options.require)
            elif command == "uses-resource":
                from resource_index import ResourceIndex
                from resource_usage import asset_usage
                index = ResourceIndex(project.root)
                index.refresh()
                result = asset_usage(project, index, options.resource)
            elif command == "object-resources":
                from resource_index import ResourceIndex
                from resource_usage import binding_location
                index = ResourceIndex(project.root)
                index.refresh()
                result = {"object": options.id, "bindings": [
                    binding_location(project, index, options.id, slot) for slot in ("model", "material", "clip")
                ]}
            elif command in {"add", "transform"}:
                coordinates = (*options.position, options.yaw)
                if command == "add":
                    scale = options.scale if options.scale is not None else 1.0
                    result = project.add(options.id, options.model, *coordinates, scale).as_data()
                else:
                    result = project.transform(options.id, *coordinates, options.scale).as_data()
                project.save()
            elif command == "duplicate":
                result = project.duplicate(options.id, options.name).as_data()
                project.save()
            elif command == "bind":
                result = project.bind(options.id, material=options.material, clip=options.clip).as_data()
                project.object_script()
                project.save()
            elif command == "reimport":
                changed = reimport(project, options.resource, options.source)
                result = {"resource": changed.relative_to(project.root).as_posix()}
            elif command == "import-glb":
                from glb_integration import import_glb_model

                result = import_glb_model(project, options.source, options.asset_id,
                                          replace_existing=options.replace_existing)
            elif command == "import-clip":
                from clip_import import import_clip

                result = import_clip(project, options.source, options.asset_id, options.animation, options.frames)
            elif command in {"godot-prepare", "godot-apply", "godot-build"}:
                from godot_placements import apply, build, prepare

                if command == "godot-prepare":
                    result = prepare(project, options.workspace, options.previews, options.godot,
                                     options.release, options.launcher)
                elif command == "godot-apply":
                    result = apply(project, options.workspace, options.directory, options.godot)
                else:
                    result = build(project, options.workspace, options.archive, options.godot,
                                   options.release, options.launcher)
            elif command == "import-godot-material":
                from godot_materials import import_glb_material

                result = import_glb_material(project, options.source, options.asset_id, options.material_index,
                                             options.godot)
            elif command in {"import-fbx", "reimport-fbx"}:
                from fbx_integration import import_fbx_model

                result = import_fbx_model(project, options.source, options.asset_id, options.blender,
                                          expected_mesh=getattr(options, "expected_mesh_sha256", None),
                                          expected_fbx=options.expected_fbx_sha256,
                                          diffuse_dds=getattr(options, "diffuse_dds", None),
                                          keep_diffuse_sha256=getattr(options, "keep_diffuse_dds_sha256", None))
            elif command == "replace-fbx-diffuse":
                from fbx_integration import replace_fbx_diffuse

                result = replace_fbx_diffuse(project,options.asset_id,options.diffuse_dds,
                    expected_mesh=options.expected_mesh_sha256, expected_old_dds=options.expected_previous_dds_sha256,
                    expected_new_dds=options.expected_new_dds_sha256)
            elif command == "save-selection":
                from scene_selection import save_selection
                result=save_selection(project,options.name,options.members,allow_replace=options.replace)
            elif command == "list-selections":
                from scene_selection import list_selections
                result=list_selections(project)
            elif command == "describe-selection":
                from scene_selection import describe_selection
                result=describe_selection(project,options.name)
            elif command == "rename-selection":
                from scene_selection import rename_selection
                result=rename_selection(project,options.name,options.new_name)
            elif command == "remove-selection":
                from scene_selection import remove_selection
                result=remove_selection(project,options.name)
            elif command == "make-group":
                from scene_selection import resolve_selection_ids
                result = make_group(project, options.group,resolve_selection_ids(project,options.members))
            elif command == "recover-scene":
                from session_recovery import SessionRecovery
                recovery = SessionRecovery()
                if options.inspect:
                    if options.sha256:
                        raise ProjectError("Use --sha256 with --to or --preview, not --inspect.")
                    draft = recovery.inspect(project)
                    result = draft.report() if draft is not None else {"recoverable": False}
                elif options.preview is not None:
                    process, result = recovery.preview(project, options.preview, options.sha256,
                                                       options.release, options.launcher)
                    result["pid"] = process.pid
                    try:
                        result["exitCode"] = process.wait(timeout=45)
                    except subprocess.TimeoutExpired:
                        process.terminate()
                        process.wait(timeout=5)
                        raise ProjectError("Recovered preview timed out.")
                    if result["exitCode"]:
                        raise ProjectError("Recovered preview failed; see the new instance diagnostics.")
                    result["renderer"] = require_native_frame(result["ProfileDirectory"], "hardware")
                else:
                    result = recovery.fork(project, options.to, options.sha256)
            elif command == "export-group-kit":
                from group_package import export_group_kit
                result = export_group_kit(project, options.group, options.archive)
            elif command == "import-group-kit":
                from group_package import import_group_kit
                result = import_group_kit(project, options.archive, options.sha256)
            elif command == "update-group":
                from scene_selection import resolve_selection_ids
                result = update_group(project, options.group, resolve_selection_ids(project, options.members),
                                      dry_run=options.dry_run, expected_plan_sha256=options.expected_plan_sha256)
            elif command == "place-group":
                placements = [(options.prefix, options.position, options.yaw, options.scale)]
                for prefix, x, y, z, yaw, scale in options.also:
                    placements.append((prefix, [float(x), float(y), float(z)], float(yaw), float(scale)))
                placed = place_group_series(project, options.group, placements, dry_run=options.dry_run)
                if not options.dry_run:
                    project.save()
                result = {"objects": [item.as_data() for item in placed]}
            elif command == "apply-group-variant":
                from group_variant_apply import apply_variant
                result = apply_variant(project, options.before, options.after, options.prefix,
                                       options.position, options.yaw, options.scale, dry_run=options.dry_run,
                                       expected_plan=options.expected_plan_sha256)
            elif command == "create-bsp-panel":
                from bsp_panel_authoring import create_bsp_panel
                result = create_bsp_panel(project, options.id, options.plane, options.width, options.length)
            elif command == "create-material":
                from material_profiles import create_material
                result = create_material(project, options.id, options.fx, options.technique, options.low, options.high)
            elif command == "update-material":
                from material_revision import update_material
                result = update_material(project, options.id, options.fx, options.technique, options.low, options.high,
                                         dry_run=options.dry_run, expected_plan=options.expected_plan_sha256)
            elif command == "texture-quality":
                result = set_texture_quality(project, options.mode, dry_run=options.dry_run)
            elif command == "configure-npc":
                config = dict(radius=options.radius,cue=options.cue)
                if options.waypoint is not None:
                    if options.seconds is not None:
                        raise ValueError("--seconds applies only to --offset; each waypoint has its own travel time")
                    config["waypoints"] = options.waypoint
                else:
                    if options.seconds is None:
                        raise ValueError("--offset requires --seconds for one leg")
                    config.update(offsetXZ=options.offset,seconds=options.seconds)
                result = configure_npc(project, options.clip, config)
            elif command == "translate":
                if options.dry_run or options.expected_plan_sha256 is not None:
                    from translate_review import translate_with_review
                    result=translate_with_review(project,options.ids,options.offset,grid=options.grid,
                                                 dry_run=options.dry_run,
                                                 expected_plan=options.expected_plan_sha256)
                else:
                    moved=project.translate_objects(options.ids,options.offset,grid=options.grid)
                    if moved:
                        project.save()
                    result={"objects":[item.as_data() for item in moved]}
            elif command == "duplicate-group":
                copies=project.duplicate_group(options.ids,options.prefix,options.offset)
                project.save()
                result={"objects":[item.as_data() for item in copies]}
            elif command == "rebind-model":
                from rebind_review import rebind_with_review
                result = rebind_with_review(project,options.ids,options.model,options.expected_model,
                                            options.release,options.launcher,dry_run=options.dry_run,
                                            preview_dir=options.preview_dir,
                                            expected_scene_sha256=options.expected_scene_sha256)
            elif command == "rotate-group":
                if options.dry_run or options.expected_plan_sha256 is not None:
                    from translate_review import rotate_with_review
                    result=rotate_with_review(project,options.pivot,options.ids,options.degrees,angle=options.angle,
                                              dry_run=options.dry_run,expected_plan=options.expected_plan_sha256)
                else:
                    moved=project.rotate_objects(options.pivot,options.ids,options.degrees,angle=options.angle)
                    if moved:
                        project.save()
                    result={"objects":[item.as_data() for item in moved]}
            elif command == "mirror-group":
                mirrored=project.mirror_objects(options.pivot,options.ids,options.axis,
                                                positions_only=options.positions_only)
                if mirrored:
                    project.save()
                result={"objects":[item.as_data() for item in mirrored]}
            elif command == "aim-group":
                aimed=project.aim_objects(options.anchor,options.ids,away=options.away,yaw_offset=options.yaw_offset)
                if aimed:
                    project.save()
                result={"objects":[item.as_data() for item in aimed]}
            elif command == "scale-group":
                if options.dry_run or options.expected_plan_sha256 is not None:
                    from translate_review import scale_with_review
                    result=scale_with_review(project,options.pivot,options.ids,options.factor,
                                             positions_only=options.positions_only,dry_run=options.dry_run,
                                             expected_plan=options.expected_plan_sha256)
                else:
                    moved=project.scale_objects(options.pivot,options.ids,options.factor,
                                                positions_only=options.positions_only)
                    if moved:
                        project.save()
                    result={"objects":[item.as_data() for item in moved]}
            elif command == "configure-trigger":
                from scene_triggers import configure_trigger
                result = configure_trigger(project,dict(id=options.id,cue=options.cue,
                    minimum=options.minimum,maximum=options.maximum,
                    mode="use-toggle" if options.use_toggle else "once" if options.once else "edges",
                    **({"dwellMs": options.dwell_ms} if options.dwell_ms is not None else {})),
                    options.replace_existing)
            elif command == "list-triggers":
                from scene_triggers import read_scene_triggers, read_trigger_observer
                project.require_editable()
                mode, npc, _ = read_trigger_observer(project.root, project.objects)
                result = {"zones":read_scene_triggers(project.root), "observer":{"mode":mode, "npc":npc}}
            elif command == "configure-scene-lod":
                from scene_lod import configure_lod
                values = (options.object, options.far_model, options.distance, options.hysteresis)
                if options.remove:
                    if any(value is not None for value in values):
                        raise ProjectError("Use --remove without other LOD settings.")
                    result = configure_lod(project, None)
                elif any(value is None for value in values):
                    raise ProjectError("Specify --object, --far-model, --distance and --hysteresis.")
                else:
                    result = configure_lod(project, dict(lodSchemaVersion=1, **{
                        "object": options.object, "farModel": options.far_model,
                        "distance": options.distance, "hysteresis": options.hysteresis,
                    }))
            elif command == "configure-start-camera":
                from scene_camera import configure_start_camera
                result = configure_start_camera(project, dict(position=options.position,
                    pitchDegrees=options.pitch, yawDegrees=options.yaw, distance=options.distance))
            elif command == "show-start-camera":
                from scene_camera import read_start_camera
                project.require_editable()
                result = {"authored":read_start_camera(project.root)}
            elif command == "relink-scene-audio":
                from scene_audio_relink import relink_scene_audio
                result = relink_scene_audio(project, options.missing, options.replacement,
                                            dry_run=options.dry_run, expected=options.expected_plan_sha256)
            elif command == "mix-scene-audio":
                from scene_audio_mix import mix_scene_audio
                result = mix_scene_audio(project,options.edge,options.clip,dry_run=options.dry_run,
                                         expected_plan=options.expected_plan_sha256)
            elif command in {"configure-scene-audio", "remove-scene-audio", "list-scene-audio"}:
                from scene_audio import configure_audio, read_scene_audio
                from scene_triggers import read_scene_triggers
                if command == "list-scene-audio":
                    result = {"cues": read_scene_audio(project.root, read_scene_triggers(project.root), project.objects)}
                elif command == "remove-scene-audio":
                    result = configure_audio(project, options.trigger, options.phase, remove=True)
                else:
                    result = configure_audio(project, options.trigger, options.phase, wav=options.wav,
                                             gain=options.gain, replace_existing=options.replace_existing)
            elif command in {"configure-clip-audio", "remove-clip-audio"}:
                from scene_audio import configure_audio
                if command == "remove-clip-audio":
                    result = configure_audio(project, options.object, options.event, clip=True, remove=True)
                else:
                    result = configure_audio(project, options.object, options.event, clip=True, wav=options.wav,
                                             gain=options.gain, replace_existing=options.replace_existing)
            elif command in {"configure-clip-transition", "configure-clip-sequence", "remove-clip-transition", "list-clip-transitions"}:
                from scene_clip_transitions import configure_transition, read_rows, resolve_transitions
                if command == "list-clip-transitions":
                    resolve_transitions(project.root, project.objects)
                    result = {"transitions": read_rows(project.root)}
                elif command == "remove-clip-transition":
                    result = configure_transition(project, options.object, remove=True)
                else:
                    result = configure_transition(project, options.object, getattr(options, "trigger", None),
                                                  options.alternate, on_complete=command == "configure-clip-sequence",
                                                  replace_existing=options.replace_existing)
            elif command == "configure-input":
                from scene_input import configure_input
                result = configure_input(project, interact=options.interact, forward=options.forward,
                                         left=options.left, right=options.right, back=options.back, reset=options.reset)
            elif command == "import-input":
                from input_transfer import transfer_input
                result = transfer_input(project, options.snapshot, dry_run=options.dry_run,
                                        expected_plan=options.apply_plan, replace_existing=options.replace_existing)
            elif command == "show-input":
                from scene_input import show_input
                result = show_input(project)
            elif command == "configure-clip-event":
                from clip_event_authoring import configure_clip_event
                if options.add is not None:
                    operation, frame, destination = "add", options.add, None
                elif options.move is not None:
                    operation, (frame, destination) = "move", options.move
                else:
                    operation, frame, destination = "remove", options.remove, None
                result = configure_clip_event(project, options.clip, options.event, operation, frame, destination,
                                              dry_run=options.dry_run)
            elif command == "configure-lighting":
                from scene_lighting import configure_lighting
                result = configure_lighting(project, options.profile, sunShadows=options.sun_shadows,
                    contactShadows=options.contact_shadows, harborWater=options.harbor_water,
                    harborShore=options.harbor_shore, sun_direction=options.sun_direction,
                    point_light=options.point_light)
            elif command == "show-lighting":
                from scene_lighting import read_lighting
                project.require_editable()
                result = {"authored":read_lighting(project.root)}
            elif command == "configure-trigger-observer":
                from scene_triggers import configure_trigger_observer
                result = configure_trigger_observer(project, options.npc)
            elif command == "configure-npc-action":
                from npc_scene_actions import configure_npc_action
                result = configure_npc_action(project, dict(npc=options.npc, object=options.object,
                    position=options.position, yawDegrees=options.yaw, scale=options.scale,
                    seconds=options.seconds), options.replace_existing)
            elif command == "remove-npc-action":
                from npc_scene_actions import remove_npc_action
                result = remove_npc_action(project, options.object)
            elif command == "list-npc-actions":
                from npc_scene_actions import read_npc_actions
                project.require_editable()
                result = {"actions":read_npc_actions(project.root, project.objects)}
            elif command == "configure-scene-action":
                from scene_actions import configure_scene_action
                row = dict(trigger=options.trigger,phase=options.phase,object=options.object,
                           position=options.position,yawDegrees=options.yaw,scale=options.scale,seconds=options.seconds)
                if options.requires_flag is not None:
                    row["requiresFlag"] = options.requires_flag
                result = configure_scene_action(project,row,options.replace_existing)
            elif command == "fork-renamed-trigger":
                from trigger_rename import fork_renamed_trigger
                result = fork_renamed_trigger(project, options.old, options.new, options.destination,
                                              dry_run=options.dry_run, expected_plan=options.expected_plan_sha256)
            elif command == "fork-renamed-placement":
                from placement_rename import fork_renamed_placement
                result = fork_renamed_placement(project, options.old, options.new, options.destination,
                                                dry_run=options.dry_run, expected_plan=options.apply_plan)
            elif command == "fork-saved-scene":
                from saved_scene_fork import fork_saved_scene
                result = fork_saved_scene(project, options.destination, options.new_project_id,
                                          dry_run=options.dry_run, expected=options.expected_plan_sha256)
            elif command == "fork-without-placement":
                from placement_fork import fork_placement
                result = fork_placement(project, options.object, options.destination, dry_run=options.dry_run,
                                        expected_plan=options.expected_plan_sha256)
            elif command in {"remove-trigger", "remove-scene-action"}:
                from event_retirement import retire_event
                action = (options.phase, options.object) if command == "remove-scene-action" else None
                result = retire_event(project, options.trigger, action, dry_run=options.dry_run,
                                      expected_plan=options.expected_plan_sha256)
            elif command == "list-scene-actions":
                from scene_actions import read_scene_actions
                from scene_triggers import read_scene_triggers
                project.require_editable()
                result = {"actions":read_scene_actions(project.root,read_scene_triggers(project.root),project.objects)}
            elif command == "install-extension":
                project.install_extension(options.source)
                result = project.extension
            elif command == "repeat-preview":
                from preview_evidence import repeat_preview
                result = repeat_preview(project, options.release, options.launcher, options.directory,
                                        adapter=options.adapter)
            elif command in {"launch", "preview"}:
                if command == "preview":
                    process, result = launch_saved_preview(project, options.release, options.launcher,
                                                           options.directory, options.diagnostic, adapter=options.adapter,
                                                           alternate_scene=options.alternate_scene,
                                                           alternate_project=options.alternate_project,
                                                           catalog_scenes=options.catalog_scene,
                                                           require_bsp=options.require_bsp or ())
                else:
                    process, result = launch(project, options.release, options.launcher,
                                             options.instance, options.diagnostic, adapter=options.adapter)
                result["pid"] = process.pid
                if options.wait or options.diagnostic:
                    try:
                        result["exitCode"] = process.wait(timeout=45 if options.diagnostic else None)
                    except subprocess.TimeoutExpired:
                        process.terminate()
                        process.wait(timeout=5)
                        raise ProjectError("Диагностический запуск не завершился")
                if options.diagnostic and not result["exitCode"]:
                    result["renderer"] = require_native_frame(result["ProfileDirectory"], options.adapter)
            else:
                result = export(project, options.release, options.launcher, options.archive,
                                alternate_scene=options.alternate_scene, alternate_project=options.alternate_project,
                                catalog_scenes=options.catalog_scene)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(result.get("exitCode", 0) != 0)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"WB_EDITOR_ERROR {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
