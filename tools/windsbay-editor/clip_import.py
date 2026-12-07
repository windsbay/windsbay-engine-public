"""Bake and register a GLB animation as a runtime frame clip."""

import os
from pathlib import Path
import re
import struct
import tempfile

from bake_actor import bake_actor
from clip_preview import GltfPreview
from project_model import ProjectError, json_bytes, locked_project, require_plain
from resource_index import descriptor, gm_info, sha256
from scene_bindings import binding_path


def publish_files(project, files):
    with locked_project(project.root):
        require_plain(project.root / "resource", directory=True)
        paths = {project.root / relative: origin for relative, origin in files.items()}
        directories = {path.parent for path in paths}
        existing_names = {}
        for directory in directories:
            if os.path.lexists(directory):
                require_plain(directory, directory=True)
                existing_names[directory] = {path.name.casefold() for path in directory.iterdir()}
            else:
                existing_names[directory] = set()
        for target in paths:
            if target.name.casefold() in existing_names[target.parent]:
                raise ProjectError(f"Ресурс с таким именем уже существует: {target.name}")

        published = []
        created_directories = []
        try:
            for directory in directories:
                if not os.path.lexists(directory):
                    directory.mkdir()
                    created_directories.append(directory)
                require_plain(directory, directory=True)
            for target, origin in paths.items():
                # The descriptor is linked last, after all of its GM dependencies.
                os.link(origin, target)
                published.append((target, origin))
        except BaseException:
            for target, origin in reversed(published):
                if target.is_file() and target.samefile(origin):
                    target.unlink()
            for directory in created_directories:
                if not any(directory.iterdir()):
                    directory.rmdir()
            raise


def import_clip(project, source, asset, animation, frames=8):
    project.require_editable()
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,40}", asset):
        raise ProjectError("Для id клипа используй строчные латинские буквы, цифры и подчёркивания.")
    source = Path(source).absolute()
    if source.suffix.lower() != ".glb":
        raise ProjectError("Выбери GLB со скелетом и анимацией.")
    require_plain(source)

    relative = binding_path("clip", asset)
    with tempfile.TemporaryDirectory(prefix=".windsbay-clip-", dir=project.root) as directory:
        staged = Path(directory) / "frames"
        try:
            rig = GltfPreview(source)
            baked = bake_actor(rig, animation, staged, asset, frames)
        except (IndexError, KeyError, TypeError, OverflowError, struct.error) as error:
            raise ProjectError("Некорректная геометрия или анимация GLB.") from error
        models = [row["model"] for row in baked["frames"]]
        files = {f"resource/models/{name}.gm": staged / f"{name}.gm" for name in models}
        for row, path in zip(baked["frames"], files.values(), strict=True):
            gm_info(path)
            if sha256(path) != row["sha256"]:
                raise ProjectError("Хеш кадра GM не совпал с отчётом запекания.")
        clip = {"schemaVersion": 1, "id": asset, "fps": baked["fps"], "frames": models}
        clip_file = staged / Path(relative).name
        clip_file.write_bytes(json_bytes(clip))
        descriptor(clip_file, "clip")
        files[relative] = clip_file
        publish_files(project, files)

    project.models.update(models)
    project.resources = tuple(sorted(set(project.resources).union(files)))
    return {"resource": relative, "model": models[0], **clip}
