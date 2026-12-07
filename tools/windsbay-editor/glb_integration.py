"""Import a static GLB into an editable scene as a new or explicitly replaced GM resource."""

import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import subprocess
import sys
import tempfile

from project_model import ProjectError, locked_project, read_json, replace_bytes, require_plain
from resource_index import gm_info


def importer_path():
    here = Path(__file__).resolve().parent
    for folder in (here / "asset-import", here.parent / "windsbay-asset-import"):
        importer = folder / "import_glb.py"
        if importer.is_file():
            require_plain(folder, directory=True)
            require_plain(importer)
            return importer
    raise ProjectError("В этой сборке отсутствует средство импорта GLB.")


def import_glb_model(project, source, asset, *, replace_existing=False):
    project.require_editable()
    name = f"{asset}.gm"
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", asset) or PureWindowsPath(name).is_reserved():
        raise ProjectError("ID модели должен начинаться с латинской буквы и содержать только строчные буквы, цифры и подчёркивания.")
    source = Path(source).absolute()
    if source.suffix.casefold() != ".glb":
        raise ProjectError("Выбери файл .glb.")
    require_plain(source)
    resources = project.root / "resource"
    models = resources / "models"
    relative = f"resource/models/{name}"

    target = models / name

    def check_target():
        require_plain(resources, directory=True)
        require_plain(models, directory=True)
        matches = [path for path in models.iterdir() if path.name.casefold() == name]
        if not replace_existing:
            if matches:
                raise ProjectError("Модель с таким ID уже существует. Выбери новый ID.")
            return None
        if [path.name for path in matches] != [name] or relative not in project.resources:
            raise ProjectError("Для замены нужна существующая модель с точным ID.")
        require_plain(target)
        # A baked clip can reference this GM even if nothing in the current scene uses it.
        animations = resources / "animations"
        if animations.exists() or animations.is_symlink():
            require_plain(animations, directory=True)
            for path in animations.iterdir():
                if path.name.casefold().endswith(".clip.json"):
                    clip, _ = read_json(path)
                    frames = clip.get("frames") if isinstance(clip, dict) else None
                    if not isinstance(frames, list) or not all(isinstance(frame, str) for frame in frames):
                        raise ProjectError("Отказ замены: не удалось проверить кадры клипа.")
                    if any(frame.casefold() == asset for frame in frames):
                        raise ProjectError("Кадр клипа нельзя заменять как статическую модель.")
        gm_info(target)
        return hashlib.sha256(target.read_bytes()).digest()

    previous = check_target()
    importer = importer_path()
    with tempfile.TemporaryDirectory(prefix="windsbay-glb-") as directory:
        staged = Path(directory) / "checked"
        command = [sys.executable, "-B", str(importer), str(source), str(staged), "--asset-id", asset]
        try:
            result = subprocess.run(command, cwd=directory, capture_output=True, timeout=30,
                                    encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired as error:
            raise ProjectError("Импорт GLB не завершился за 30 секунд.") from error
        if result.returncode:
            stderr = result.stderr.strip()
            prefix = "GLB import failed: "
            detail = stderr[len(prefix):][:240] if stderr.startswith(prefix) else ""
            raise ProjectError(f"Не удалось импортировать статическую GLB. {detail}".rstrip())
        report = json.loads(result.stdout)
        compiled = staged / name
        gm_info(compiled)
        payload = compiled.read_bytes()
        if report["assetId"] != asset or report["meshSHA256"] != hashlib.sha256(payload).hexdigest():
            raise ProjectError("Модель GM не совпала с отчётом импорта.")
        with locked_project(project.root):
            if check_target() != previous:
                raise ProjectError("Модель изменилась во время импорта. Повтори операцию.")
            # Keep scene bindings intact; publish only the validated GM, atomically.
            if previous != hashlib.sha256(payload).digest():
                replace_bytes(target, payload, exclusive=not replace_existing)
    project.resources = tuple(sorted(set(project.resources) | {relative}))
    project.models.add(asset)
    return {"resource": relative, **report}
