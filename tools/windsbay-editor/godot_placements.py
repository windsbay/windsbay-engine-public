"""Use the Godot editor to place objects in a copy of a native WindsBay project."""

import hashlib
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from project_model import SCENE, ProjectError, existing, json_bytes, locked_project, parse_object, read_json, require_plain
from services import export, outside


TEMPLATE = Path(__file__).with_name("godot_bridge")
BRIDGE = "placement_bridge.gd"
INPUT = "windsbay-input.json"
GODOT_SCENE = "windsbay.tscn"


def executable(path):
    godot = path.absolute()
    require_plain(godot)
    return godot


def call_bridge(godot, workspace, *args):
    result = subprocess.run(
        [str(executable(godot)), "--headless", "--path", str(workspace),
         "--script", f"res://{BRIDGE}", "--", *map(str, args)],
        cwd=workspace, capture_output=True, encoding="utf-8", errors="replace", timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise ProjectError(f"Ошибка моста Godot: {detail}")


def locked_source(project):
    if (project.root / SCENE).read_bytes() != project.saved_data:
        raise ProjectError("Сцена WindsBay изменилась. Подготовь новый проект Godot.")


def prepare(project, workspace, preview_directory, godot, release, launcher):
    project.require_editable()
    workspace = outside(project, workspace)
    require_plain(workspace.parent, directory=True)
    if existing(workspace):
        raise ProjectError("Выбери новый каталог Godot")
    require_plain(preview_directory, directory=True)
    required = {item.model for item in project.objects}
    for model in required:
        require_plain(preview_directory / f"{model}.glb")
    models = sorted(model for model in project.models if existing(preview_directory / f"{model}.glb"))
    with tempfile.TemporaryDirectory(prefix="windsbay-godot-", dir=workspace.parent) as temp:
        stage = Path(temp) / "scene"
        (stage / "models").mkdir(parents=True)
        for name in ("project.godot", BRIDGE):
            shutil.copyfile(TEMPLATE / name, stage / name)
        shutil.copytree(TEMPLATE / "addons", stage / "addons", ignore=shutil.ignore_patterns("*.uid"))
        (stage / INPUT).write_bytes(project.saved_data)
        (stage / "windsbay-catalog.json").write_bytes(json_bytes({"models": models}))
        (stage / "windsbay-tool.json").write_bytes(json_bytes({
            "python": sys.executable, "editor": str(Path(__file__).with_name("editor.py")),
            "source": str(project.root), "runtime": str(release.resolve()), "launcher": str(launcher.resolve()),
        }))
        for model in models:
            require_plain(preview_directory / f"{model}.glb")
            shutil.copyfile(preview_directory / f"{model}.glb", stage / "models" / f"{model}.glb")
        call_bridge(godot, stage, "prepare")
        require_plain(stage / GODOT_SCENE)
        require_plain(project.root / SCENE)
        locked_source(project)
        stage.rename(workspace)
    return {"workspace": str(workspace), "scene": str(workspace / GODOT_SCENE),
            "objects": len(project.objects), "previewModels": len(models)}


def open_scene(workspace, godot):
    workspace = workspace.absolute()
    require_plain(workspace, directory=True)
    for name in ("project.godot", GODOT_SCENE, INPUT):
        require_plain(workspace / name)
    process = subprocess.Popen([str(executable(godot)), "--editor", "--path", str(workspace),
                                f"res://{GODOT_SCENE}"], cwd=workspace)
    return {"workspace": str(workspace), "pid": process.pid}


def same(a, b):
    return math.isclose(a, b, rel_tol=1e-7, abs_tol=1e-5)


def placements(project, edits):
    if type(edits.get("version")) is not int or edits["version"] != 1:
        raise ProjectError("Несовместимая версия размещений Godot")
    if edits.get("sourceSha256") != hashlib.sha256(project.saved_data).hexdigest():
        raise ProjectError("Сцена WindsBay изменилась. Подготовь новый проект Godot.")
    rows = edits.get("objects")
    if not isinstance(rows, list) or not all(isinstance(row, dict) and isinstance(row.get("id"), str) for row in rows):
        raise ProjectError("Некорректный список объектов Godot")
    incoming = {row["id"]: row for row in rows}
    originals = {item.id: item for item in project.objects}
    if len(rows) > 64 or len({key.casefold() for key in incoming}) != len(rows) or not originals.keys() <= incoming.keys():
        raise ProjectError("Сохрани существующие объекты и используй уникальные ID. Максимум 64 объекта.")
    updated, changed = [], []
    for old in project.objects:
        row = incoming[old.id]
        if row.get("model") != old.model:
            raise ProjectError(f"{old.id}: замена модели через Godot недоступна")
        scale = row.get("scale")
        amount = uniform_scale(scale, old.id)
        item = parse_object({**old.as_data(), "position": row.get("position"), "yawDegrees": row.get("yawDegrees"),
                             "scale": old.scale if same(amount, old.scale) else amount})
        position = [new if not same(new, prev) else prev for new, prev in
                    zip((item.x, item.y, item.z), (old.x, old.y, old.z), strict=True)]
        yaw = old.yaw if abs(math.remainder(item.yaw - old.yaw, 360)) < 1e-4 else item.yaw
        item = parse_object({**item.as_data(), "position": position, "yawDegrees": yaw})
        updated.append(item)
        if item != old:
            changed.append(item.id)
    for name, row in incoming.items():
        if name in originals:
            continue
        copied = originals.get(row.get("copyOf")) if isinstance(row.get("copyOf"), str) else None
        if copied and copied.model != row.get("model"):
            raise ProjectError(f"{name}: модель дубликата отличается от исходной")
        item = parse_object({**(copied.as_data() if copied else {}), "id": name, "model": row.get("model"),
                             "position": row.get("position"), "yawDegrees": row.get("yawDegrees"),
                             "scale": uniform_scale(row.get("scale"), name)})
        project.require_model(item.model)
        updated.append(item)
        changed.append(item.id)
    return updated, changed


def uniform_scale(values, name):
    if not isinstance(values, list) or len(values) != 3 or not all(
        type(value) in (float, int) and 0.01 <= value <= 100 for value in values
    ) or not all(same(value, values[0]) for value in values):
        raise ProjectError(f"{name}: нужен равномерный масштаб от 0,01 до 100")
    return values[0]


def apply(project, workspace, destination, godot):
    project.require_editable()
    workspace = outside(project, workspace)
    destination = outside(project, destination)
    require_plain(workspace, directory=True)
    require_plain(destination.parent, directory=True)
    if existing(destination) or destination.resolve().is_relative_to(workspace.resolve()):
        raise ProjectError("Выбери новый каталог WindsBay вне проекта Godot")
    for name in ("project.godot", BRIDGE, INPUT, GODOT_SCENE):
        require_plain(workspace / name)
    if (workspace / BRIDGE).read_bytes() != (TEMPLATE / BRIDGE).read_bytes():
        raise ProjectError("Мост Godot изменён. Подготовь новый проект Godot.")
    if (workspace / INPUT).read_bytes() != project.saved_data:
        raise ProjectError("Сцена WindsBay изменилась. Подготовь новый проект Godot.")
    with tempfile.TemporaryDirectory(prefix="windsbay-placement-", dir=destination.parent) as temp:
        edits_file = Path(temp) / "placements.json"
        call_bridge(godot, workspace, "export", edits_file)
        updates, changed = placements(project, read_json(edits_file)[0])
        stage = Path(temp) / "project"
        with locked_project(project.root):
            require_plain(project.root / SCENE)
            locked_source(project)
            original = project.objects
            project.objects = updates
            try:
                project.materialize(stage)
                raw, _ = read_json(project.root / SCENE)
                changed_rows = {item.id: item.as_data() for item in updates if item.id in changed}
                if changed_rows:
                    raw["objects"] = [changed_rows.pop(row["id"], row) for row in raw["objects"]]
                    raw["objects"].extend(changed_rows.values())
                    (stage / SCENE).write_bytes(json_bytes(raw))
                else:
                    (stage / SCENE).write_bytes(project.saved_data)
            finally:
                project.objects = original
        os.rename(stage, destination)
    return {"project": str(destination), "changed": changed, "objects": len(updates)}


def build(project, workspace, archive, godot, release, launcher):
    archive = outside(project, archive)
    workspace = outside(project, workspace)
    require_plain(archive.parent, directory=True)
    require_plain(workspace.parent, directory=True)
    if existing(archive):
        raise ProjectError("Выбери имя нового ZIP")
    with tempfile.TemporaryDirectory(prefix="windsbay-godot-build-", dir=workspace.parent) as temp:
        destination = Path(temp) / "project"
        result = apply(project, workspace, destination, godot)
        bundle = export(type(project)(destination), release, launcher, archive)
    return {**bundle, "changed": result["changed"], "objects": result["objects"]}
