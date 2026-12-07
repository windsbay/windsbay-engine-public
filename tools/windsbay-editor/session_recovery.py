"""Project-local identity with a separate editor profile for unsaved scene recovery."""

import hashlib
import os
from pathlib import Path

from project_model import SCENE, ProjectError, exact_fields, json_bytes, parse_object, read_json, require_plain, replace_bytes


def location_id(project):
    return hashlib.sha256(os.path.normcase(str(project.root)).encode("utf-8")).hexdigest()


def base_hash(project):
    return hashlib.sha256(project.saved_data).hexdigest()


class SessionRecovery:
    def __init__(self, path=None):
        default = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "WindsBay" / "Editor"
        self.root = Path(path or os.environ.get("WINDSBAY_EDITOR_PROFILE") or default).absolute()

    def path(self, project):
        return self.root / ("recovery-" + location_id(project) + ".json")

    def snapshot(self, project, selection):
        # WB-RM-1802: never touch the scene file. A crash can leave only the last atomic recovery version.
        if not project.editable or not project.dirty:
            return False
        path = self.path(project)
        self.root.mkdir(parents=True, exist_ok=True)
        require_plain(self.root, directory=True)
        data = {"version": 1, "project": project.id, "base": base_hash(project),
                "scene": project.scene_data(), "selection": selection}
        content = json_bytes(data)
        if os.path.lexists(path):
            require_plain(path)
            if path.stat().st_size == len(content) and path.read_bytes() == content:
                return False
        replace_bytes(path, content)
        return True

    def forget(self, project):
        path = self.path(project)
        if not os.path.lexists(path):
            return
        require_plain(self.root, directory=True)
        require_plain(path)
        # Keep the existing file slot but mark the snapshot intentionally discarded.
        replace_bytes(path, json_bytes({"version": 1, "discarded": True}))

    def load(self, project):
        if not project.editable or not os.path.lexists(self.path(project)):
            return None
        require_plain(self.root, directory=True)
        data, _ = read_json(self.path(project))
        if data == {"version": 1, "discarded": True}:
            return None
        exact_fields(data, {"version", "project", "base", "scene", "selection"}, "Восстановление")
        if type(data["version"]) is not int or data["version"] != 1 or data["project"] != project.id:
            raise ProjectError("Версия или проект черновика восстановления не совпадают.")
        if data["base"] != base_hash(project):
            raise ProjectError("Сцена была изменена на диске. Несохранённая копия не применена и сохранена.")
        scene = data["scene"]
        exact_fields(scene if isinstance(scene, dict) else {}, {"sceneSchemaVersion", "objects"}, SCENE)
        if (type(scene["sceneSchemaVersion"]) is not int or scene["sceneSchemaVersion"] != 1 or
                not isinstance(scene["objects"], list) or len(scene["objects"]) > 64):
            raise ProjectError("Некорректная сцена в сохранённом сеансе.")
        if any(not isinstance(obj, dict) for obj in scene["objects"]):
            raise ProjectError("Некорректный объект в сохранённом сеансе.")
        objects = [parse_object(obj) for obj in scene["objects"]]
        ids = {obj.id.casefold() for obj in objects}
        if len(ids) != len(objects):
            raise ProjectError("Сохранённый сеанс содержит повторяющиеся имена объектов.")
        for obj in objects:
            project.require_model(obj.model)
        selected = data["selection"]
        if selected is not None and (not isinstance(selected, str) or selected not in {obj.id for obj in objects}):
            selected = None
        return objects, selected
