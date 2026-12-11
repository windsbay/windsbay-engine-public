"""Read WindsBay projects and manage their editable scene sidecar."""

import contextlib
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_HALF_UP
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile

from scene_bindings import build_bindings, materialize_runtime


MANIFEST = "windsbay.project.json"
SCENE = "windsbay.scene.json"
EXTENSION = "windsbay.extension.json"
PROJECT_FIELDS = {"schemaVersion", "scriptApiVersion", "id", "entry", "diagnosticEntry", "requiredResources"}
PROJECT_ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
BASENAME = re.compile(r"[A-Za-z0-9_-]{1,64}")
SCRIPT = re.compile(r"[A-Za-z0-9_-]{1,64}\.c")
ENTITY = re.compile(r'CreateEntity\(\s*&?\s*(\w+)\s*,\s*"([^"]+)"')
MODEL = re.compile(r'SendMessage\(\s*&?\s*(\w+)\s*,\s*"ls"\s*,\s*20500\s*,\s*"([^"]+)"')
MAX_SCENE_OBJECTS = 64
MIN_SCALE = 0.01
MAX_SCALE = 100.0
OBJECT_FIELDS = {"id", "model", "position", "yawDegrees"}
OPTIONAL_OBJECT_FIELDS = {"scale", "material", "clip"}


class ProjectError(ValueError):
    pass


def require_plain(path, directory=False):
    info = path.lstat()
    reparse = getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    type_check = stat.S_ISDIR if directory else stat.S_ISREG
    if reparse or not type_check(info.st_mode):
        raise ProjectError(f"Требуется обычный файл или каталог: {path}")


def rooted_files(root):
    require_plain(root, directory=True)
    for folder, directories, files in os.walk(root, followlinks=False):
        folder = Path(folder)
        directories.sort()
        for directory in directories:
            require_plain(folder / directory, directory=True)
        for file in sorted(files):
            path = folder / file
            require_plain(path)
            yield path


def existing(path):
    return os.path.lexists(path)


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def unique_fields(pairs):
    parsed = {}
    for key, value in pairs:
        if key in parsed:
            raise ProjectError(f"Повторяющееся поле JSON: {key}")
        parsed[key] = value
    return parsed


def read_json(path):
    require_plain(path)
    data = path.read_bytes()
    if len(data) > 1024 * 1024:
        raise ProjectError(f"Слишком большой JSON: {path.name}")
    try:
        value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique_fields)
    except (ValueError, UnicodeError) as error:
        raise ProjectError(f"Некорректный {path.name}: {error}") from error
    if not isinstance(value, dict):
        raise ProjectError(f"{path.name} должен содержать объект JSON")
    return value, data


def check_version(data, field):
    version = data.get(field)
    if type(version) is not int or version != 1:
        raise ProjectError(f"Несовместимая версия {field}: {version!r}. Поддерживается 1.")


def validate_resource(relative):
    if not isinstance(relative, str):
        raise ProjectError("Пути ресурсов должны быть строками")
    relative = relative.replace("\\", "/")
    parts = relative.split("/")
    if len(parts) < 2 or parts[0] != "resource":
        raise ProjectError(f"Ресурс должен находиться в resource/: {relative}")
    if any(not part or part.endswith((".", " ")) or re.search(r'[<>:"|?*\x00-\x1f]', part) for part in parts):
        raise ProjectError(f"Недопустимый путь ресурса: {relative}")
    return relative


@dataclass(frozen=True)
class SceneObject:
    id: str
    model: str
    x: float
    y: float
    z: float
    yaw: float
    scale: float = 1.0
    material: str | None = None
    clip: str | None = None

    def as_data(self):
        data = dict(id=self.id, model=self.model, position=[self.x, self.y, self.z], yawDegrees=self.yaw)
        if self.scale != 1.0:
            data["scale"] = self.scale
        if self.material is not None:
            data["material"] = self.material
        if self.clip is not None:
            data["clip"] = self.clip
        return data


def parse_object(row):
    if not isinstance(row, dict) or not OBJECT_FIELDS <= set(row) <= OBJECT_FIELDS | OPTIONAL_OBJECT_FIELDS:
        raise ProjectError("Для объекта нужны id, model, position и yawDegrees")
    name = row["id"]
    model = row["model"]
    if not isinstance(name, str) or not BASENAME.fullmatch(name):
        raise ProjectError("Имя объекта должно содержать латинские буквы, цифры, дефис или подчёркивание")
    if not isinstance(model, str) or not BASENAME.fullmatch(model):
        raise ProjectError("Нужно имя модели GM без расширения")
    position = row["position"]
    if not isinstance(position, list) or len(position) != 3:
        raise ProjectError("Позиция должна содержать X, Y, Z")
    values = position + [row["yawDegrees"]]
    limits = (1000.0, 1000.0, 1000.0, 3600.0)
    if any(type(n) not in (int, float) or not -limit <= n <= limit for n, limit in zip(values, limits)):
        raise ProjectError("Координаты и угол должны быть конечными числами в допустимом диапазоне")
    scale = row.get("scale", 1.0)
    if type(scale) not in (int, float) or not MIN_SCALE <= scale <= MAX_SCALE:
        raise ProjectError(f"Масштаб должен быть от {MIN_SCALE:g} до {MAX_SCALE:g}")
    for field in ("material", "clip"):
        if field in row and (not isinstance(row[field], str) or not BASENAME.fullmatch(row[field])):
            raise ProjectError(f"Недопустимый идентификатор {field}")
    return SceneObject(name, model, *(float(n) for n in values), float(scale), row.get("material"), row.get("clip"))


def snap(value, step, maximum):
    if type(step) not in (int, float) or not (step == 0 or 0.00000001 <= step <= maximum):
        raise ProjectError("Шаг привязки должен быть нулём или положительным числом в допустимом диапазоне")
    if step == 0:
        return value
    increment = Decimal(str(step))
    units = (Decimal(str(value)) / increment).to_integral_value(rounding=ROUND_HALF_UP)
    return float(units * increment)


def exact_fields(data, expected, name):
    if set(data) != expected:
        raise ProjectError(f"Неподдерживаемые поля {name}; нужны {', '.join(sorted(expected))}")


def read_extension(root):
    data, content = read_json(root / EXTENSION)
    check_version(data, "extensionApiVersion")
    exact_fields(data, {"extensionApiVersion", "id", "script"}, EXTENSION)
    name = data["id"]
    path = data["script"]
    if not isinstance(name, str) or not PROJECT_ID.fullmatch(name):
        raise ProjectError("Недопустимый идентификатор расширения")
    if not isinstance(path, str) or not SCRIPT.fullmatch(path):
        raise ProjectError("Скрипт расширения должен быть простым именем .c внутри program/")
    if path.lower() in {"editor_extension.c", "editor_objects.c"}:
        raise ProjectError("Имя зарезервировано редактором")
    require_plain(root / "program", directory=True)
    require_plain(root / "program" / path)
    return data, content


@contextlib.contextmanager
def locked_project(root):
    lock = root / ".windsbay-editor.lock"
    try:
        handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as error:
        raise ProjectError("Проект уже сохраняется в другом экземпляре") from error
    try:
        os.close(handle)
        yield
    finally:
        lock.unlink()


def replace_bytes(path, data, *, exclusive=False):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".windsbay-", delete=False) as stream:
        pending = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            pending.unlink()
            raise
    try:
        if exclusive:
            os.link(pending, path)
        else:
            os.replace(pending, path)
    finally:
        if pending.exists():
            pending.unlink()


def next_copy_name(name, occupied):
    for index in range(1, len(occupied) + 2):
        suffix = "-copy" if index == 1 else f"-copy-{index}"
        candidate = name[:64 - len(suffix)] + suffix
        if candidate.casefold() not in occupied:
            return candidate
    raise ProjectError("Нет свободного имени для копии.")


def validate_array_parameters(count, step, remaining):
    if type(count) is not int or not 1 <= count <= remaining:
        raise ProjectError(f"Количество копий должно быть от 1 до {remaining}.")
    if len(step) != 3 or any(type(n) not in (int, float) or not -2000 <= n <= 2000 for n in step):
        raise ProjectError("Укажите допустимый шаг X, Y, Z от −2000 до 2000.")
    if max(map(abs, step)) < 0.000001:
        raise ProjectError("Шаг по одной из осей должен быть не меньше 0,000001 по модулю.")


@dataclass(frozen=True)
class _LightingHistoryEdit:
    before: bytes | None
    after: bytes


@dataclass(frozen=True)
class _GroupPlacementHistoryEdit:
    before: tuple
    after: tuple
    placed: tuple


@dataclass(frozen=True)
class _ModelRebindHistoryEdit:
    before: tuple
    after: tuple
    ids: tuple


def read_scene_placements(root):
    scene, saved_data = read_json(root / SCENE)
    check_version(scene, "sceneSchemaVersion")
    exact_fields(scene, {"sceneSchemaVersion", "objects"}, SCENE)
    if not isinstance(scene["objects"], list) or len(scene["objects"]) > 64:
        raise ProjectError("Сцена поддерживает до 64 объектов")
    objects = [parse_object(row) for row in scene["objects"]]
    if len({item.id.casefold() for item in objects}) != len(objects):
        raise ProjectError("Имена объектов в сцене должны быть уникальны")
    return objects, saved_data


def read_project_header(root):
    manifest, _ = read_json(root / MANIFEST)
    check_version(manifest, "schemaVersion")
    check_version(manifest, "scriptApiVersion")
    exact_fields(manifest, PROJECT_FIELDS, MANIFEST)
    if not isinstance(manifest["id"], str) or not PROJECT_ID.fullmatch(manifest["id"]):
        raise ProjectError("Недопустимый идентификатор проекта")
    for field in ("entry", "diagnosticEntry"):
        script = manifest[field]
        if not isinstance(script, str) or not SCRIPT.fullmatch(script):
            raise ProjectError(f"{field} должен быть простым именем файла .c")
    scripts = set(rooted_files(root / "program"))
    for field in ("entry", "diagnosticEntry"):
        if root / "program" / manifest[field] not in scripts:
            raise ProjectError(f"Отсутствует сценарий {manifest[field]}")
    require_plain(root / "engine.ini")
    resources = manifest["requiredResources"]
    if not isinstance(resources, list):
        raise ProjectError("requiredResources должен содержать массив")
    required = {validate_resource(value) for value in resources}
    return manifest, required, scripts


class Project:
    def __init__(self, path):
        path = Path(path).absolute()
        require_plain(path, directory=True)
        self.root = path.resolve()
        self.manifest, self.required, scripts = read_project_header(self.root)
        self.resources = tuple(p.relative_to(self.root).as_posix() for p in rooted_files(self.root / "resource"))
        missing = self.required - set(self.resources)
        if missing:
            raise ProjectError(f"Отсутствует обязательный ресурс: {sorted(missing)[0]}")
        self.models = {
            PurePosixPath(resource).stem for resource in self.resources
            if resource.startswith("resource/models/") and resource.count("/") == 2
            and resource.endswith(".gm") and BASENAME.fullmatch(PurePosixPath(resource).stem)
        }
        self.editable = existing(self.root / SCENE)
        self.objects = []
        self.saved_data = None
        self.saved_objects = ()
        self.history = []
        self.redo_stack = []
        self.references = {}
        self.extension = None
        if self.editable:
            self.load_scene()
        else:
            self.inspect_scripts(scripts)
        if existing(self.root / EXTENSION):
            if not self.editable:
                raise ProjectError("Для расширений нужен проект с редактируемой сценой")
            self.extension, _ = read_extension(self.root)

    @property
    def id(self):
        return self.manifest["id"]

    def load_scene(self):
        objects, saved_data = read_scene_placements(self.root)
        for item in objects:
            self.require_model(item.model)
        self.objects = objects
        self.saved_data = saved_data
        self.saved_objects = tuple(objects)
        self.history.clear()
        self.redo_stack.clear()

    def reload(self):
        replacement = type(self)(self.root)
        self.__dict__.update(replacement.__dict__)

    def inspect_scripts(self, scripts):
        for script in sorted(scripts):
            if script.suffix.lower() != ".c" or script.stat().st_size > 1024 * 1024:
                continue
            source = script.read_text(encoding="utf-8-sig", errors="replace")
            for name, kind in ENTITY.findall(source):
                self.references.setdefault(name, {"type": kind, "script": script.name})
            for name, model in MODEL.findall(source):
                self.references.setdefault(name, {"type": "model", "script": script.name})["model"] = model

    def require_model(self, model):
        if model not in self.models:
            raise ProjectError(f"Модель отсутствует в resource/models: {model}.gm")

    def require_editable(self):
        if not self.editable:
            raise ProjectError("Сцена управляется сценариями. Для размещения создай проект из шаблона.")

    def add(self, name, model, x=0.0, y=0.64, z=0.0, yaw=0.0, scale=1.0):
        self.require_editable()
        item = parse_object(dict(id=name, model=model, position=[x, y, z], yawDegrees=yaw, scale=scale))
        self.require_model(model)
        self.append_object(item)
        return item

    def append_object(self, item):
        name = item.id
        if len(self.objects) >= MAX_SCENE_OBJECTS or any(current.id.casefold() == name.casefold() for current in self.objects):
            raise ProjectError("Имя занято или достигнут предел в 64 объекта")
        self.change([*self.objects, item])

    def find(self, name):
        for item in self.objects:
            if item.id == name:
                return item
        raise ProjectError(f"Нет объекта {name}")

    def transform(self, name, x, y, z, yaw, scale=None, *, grid=0.0, angle=0.0, scale_step=0.0):
        self.require_editable()
        before = self.find(name)
        data = dict(before.as_data(), position=[x, y, z], yawDegrees=yaw,
                    scale=before.scale if scale is None else scale)
        item = parse_object(data)
        data["position"] = [snap(value, grid, 1000.0) for value in (item.x, item.y, item.z)]
        data["yawDegrees"] = snap(item.yaw, angle, 3600.0)
        snapped_scale = snap(item.scale, scale_step, MAX_SCALE)
        if scale is not None:
            data["scale"] = snapped_scale if snapped_scale >= MIN_SCALE else max(MIN_SCALE, scale_step)
        return self.replace_object(before, parse_object(data))

    def translate_objects(self, names, offset, *, grid=0.0):
        """Apply one world-space offset; snap the delta, never the individual objects."""
        self.require_editable()
        names, offset = tuple(names), tuple(offset)
        if not names or len(set(names)) != len(names):
            raise ProjectError("Выберите непустой набор разных объектов.")
        if len(offset) != 3 or any(type(n) not in (int, float) or not -2000 <= n <= 2000 for n in offset):
            raise ProjectError("Смещение XYZ должно содержать три конечных числа от −2000 до 2000.")
        # Validate every destination first; an out-of-bounds or stale item cancels the entire move.
        delta = [snap(value, grid, 1000.0) for value in offset]
        updates = {}
        for name in names:
            before = self.find(name)
            old_position = (before.x, before.y, before.z)
            position = [value + step if step else value for value, step in zip(old_position, delta, strict=True)]
            after = parse_object(dict(before.as_data(), position=position))
            if after != before:
                updates[name] = after
        if updates:
            self.change([updates.get(item.id, item) for item in self.objects])
        return tuple(updates.values())

    def rotate_objects(self, anchor, targets, degrees, *, angle=0.0):
        """Rotate around a named object's world-Y axis without moving the anchor."""
        self.require_editable()
        names = tuple(targets)
        if not names or anchor in names or len(set(names)) != len(names):
            raise ProjectError("Выберите разные объекты, не включая точку вращения.")
        if type(degrees) not in (int, float) or not -3600 <= degrees <= 3600:
            raise ProjectError("Угол должен быть конечным числом от −3600 до 3600.")
        pivot = self.find(anchor)
        items = [self.find(name) for name in names]
        delta = math.fmod(snap(degrees, angle, 3600.0), 360.0)
        if delta == 0:
            return ()
        if delta % 90 == 0:
            # Exact quarter turns avoid residual noise and preserve stable exported positions.
            cosine, sine = ((1, 0), (0, 1), (-1, 0), (0, -1))[int(delta // 90) % 4]
        else:
            radians = math.radians(delta)
            cosine, sine = math.cos(radians), math.sin(radians)
        updates = {}
        for before in items:
            dx, dz = before.x - pivot.x, before.z - pivot.z
            x = pivot.x + dx * cosine + dz * sine
            z = pivot.z + dz * cosine - dx * sine
            yaw = before.yaw + delta
            if not -3600 <= yaw <= 3600:
                yaw = math.fmod(yaw, 360.0)
            # Validate the whole group before adding an undo record.
            after = parse_object(dict(before.as_data(), position=[x, before.y, z], yawDegrees=yaw))
            if after != before:
                updates[after.id] = after
        if updates:
            self.change([updates.get(item.id, item) for item in self.objects])
        return tuple(updates.values())

    def mirror_objects(self, anchor, targets, axis, *, positions_only=False):
        """Reflect placement around an anchored vertical plane, never the mesh."""
        self.require_editable()
        names=tuple(targets)
        if not names or anchor in names or len(set(names))!=len(names):
            raise ProjectError("Choose distinct scene object IDs outside the mirror anchor.")
        if axis not in ("x","z") or type(positions_only) is not bool:
            raise ProjectError("Mirror reflects the world X or Z placement coordinate.")
        pivot=self.find(anchor)
        items=[self.find(name) for name in names]
        updates={}
        for before in items:
            x,z,yaw=before.x,before.z,before.yaw
            if axis=="x":
                x=pivot.x+(pivot.x-x)
            else:
                z=pivot.z+(pivot.z-z)
            if not positions_only:
                # The editor's world-space forward vector is (sin(yaw),cos(yaw)).
                # Preserve scale/mesh winding; only mirror that direction vector.
                facing=-yaw if axis=="x" else 180.0-yaw
                if math.fmod(facing-yaw,360.0):
                    yaw=facing if -3600.0<=facing<=3600.0 else math.fmod(facing,360.0)
            after=parse_object(dict(before.as_data(),position=[x,before.y,z],yawDegrees=yaw))
            if after!=before:
                updates[after.id]=after
        # A late invalid destination must not leave the preceding placements mirrored.
        if updates:
            self.change([updates.get(item.id,item) for item in self.objects])
        return tuple(updates.values())

    def aim_objects(self, anchor, targets, *, away=False, yaw_offset=0.0):
        """Set independent world-Y headings without repositioning selected objects."""
        self.require_editable()
        names=tuple(targets)
        if not names or anchor in names or len(set(names))!=len(names):
            raise ProjectError("Choose distinct scene object IDs outside the aim anchor.")
        if type(away) is not bool or type(yaw_offset) not in (int,float) or not -180.0<=yaw_offset<=180.0:
            raise ProjectError("Aim yaw offset must be finite and within +/-180 degrees.")
        pivot=self.find(anchor)
        items=[self.find(name) for name in names]
        updates={}
        for before in items:
            dx,dz=pivot.x-before.x,pivot.z-before.z
            if math.hypot(dx,dz)<=1e-9:
                raise ProjectError(f"Object {before.id} shares the anchor's XZ position; its heading is undefined.")
            # World forward is (sin(yaw),cos(yaw)); preserve the closest
            # equivalent turn rather than adding/removing full revolutions.
            facing=math.degrees(math.atan2(dx,dz))+(180.0 if away else 0.0)+yaw_offset
            delta=math.remainder(facing-before.yaw,360.0)
            if abs(delta)<=1e-10:
                continue
            yaw=before.yaw+delta
            if not -3600.0<=yaw<=3600.0:
                yaw=math.remainder(yaw,360.0)
            updates[before.id]=parse_object(dict(before.as_data(),yawDegrees=yaw))
        # A late ambiguous position must leave the entire selection unchanged.
        if updates:
            self.change([updates.get(item.id,item) for item in self.objects])
        return tuple(updates.values())

    def scale_objects(self, anchor, targets, factor, *, positions_only=False):
        """Scale world offsets uniformly around an unchanged scene object."""
        self.require_editable()
        names = tuple(targets)
        if not names or anchor in names or len(set(names)) != len(names):
            raise ProjectError("Выберите разные объекты, не включая точку масштаба.")
        if type(factor) not in (int, float) or not MIN_SCALE <= factor <= MAX_SCALE:
            raise ProjectError(f"Множитель должен быть от {MIN_SCALE:g} до {MAX_SCALE:g}.")
        if type(positions_only) is not bool:
            raise ProjectError("Для режима «Только расстояния» требуется логическое значение.")
        pivot = self.find(anchor)
        items = [self.find(name) for name in names]
        if factor == 1:
            return ()
        origin = (pivot.x, pivot.y, pivot.z)
        updates = {}
        for before in items:
            position = [basis + (value - basis) * factor
                        for basis, value in zip(origin, (before.x, before.y, before.z), strict=True)]
            scale = before.scale if positions_only else before.scale * factor
            # A single invalid destination (coordinates or model scale) leaves all targets unchanged.
            after = parse_object(dict(before.as_data(), position=position, scale=scale))
            if after != before:
                updates[after.id] = after
        if updates:
            self.change([updates.get(item.id, item) for item in self.objects])
        return tuple(updates.values())

    def align_objects(self, anchor, targets, axis):
        """Set one world coordinate for several objects in a single undo step."""
        self.require_editable()
        if axis not in ("x", "y", "z"):
            raise ProjectError("Выберите ось X, Y или Z.")
        names = tuple(targets)
        if not names or anchor in names or len(set(names)) != len(names):
            raise ProjectError("Выберите разные объекты, не включая опорный.")
        reference = self.find(anchor)
        updates = {}
        # Resolve all IDs before mutating; a stale selection cannot move half a set.
        for name in names:
            item = self.find(name)
            if getattr(item, axis) != getattr(reference, axis):
                updates[name] = replace(item, **{axis: getattr(reference, axis)})
        if updates:
            self.change([updates.get(item.id, item) for item in self.objects])
        return tuple(updates.values())

    def distribute_objects(self, names, axis):
        """Space object origins evenly along one axis without moving the extremes."""
        self.require_editable()
        if axis not in ("x", "y", "z"):
            raise ProjectError("Выберите ось X, Y или Z.")
        names = tuple(names)
        if len(names) < 3 or len(set(names)) != len(names):
            raise ProjectError("Выберите не меньше трёх разных объектов.")
        # Resolve all IDs before calculating; ties follow IDs, not click order.
        items = sorted((self.find(name) for name in names),
                       key=lambda item: (getattr(item, axis), item.id.casefold(), item.id))
        low, high = getattr(items[0], axis), getattr(items[-1], axis)
        if low == high:
            return ()
        updates = {}
        for i, item in enumerate(items[1:-1], 1):
            value = low + (high - low) * (i / (len(items) - 1))
            if not math.isclose(value, getattr(item, axis), rel_tol=0, abs_tol=1e-10):
                updates[item.id] = replace(item, **{axis: value})
        if updates:
            self.change([updates.get(item.id, item) for item in self.objects])
        return tuple(updates.values())

    def bind(self, name, *, material=None, clip=None):
        self.require_editable()
        before = self.find(name)
        data = before.as_data()
        for field, value in (("material", material), ("clip", clip)):
            if value is None:
                data.pop(field, None)
            else:
                data[field] = value
        return self.replace_object(before, parse_object(data))

    def validate_model_payload(self, model):
        """Check an existing GM and the actual texture files its header names."""
        from dds_validation import dds_file_info
        from resource_index import gm_info

        self.require_model(model)
        resources=self.root/"resource"
        require_plain(resources,directory=True)
        require_plain(resources/"models",directory=True)
        target=resources/"models"/f"{model}.gm"
        require_plain(target)
        textures,_=gm_info(target)
        if textures:
            require_plain(resources/"textures",directory=True)
        for texture in textures:
            path=self.root/texture
            for parent in path.relative_to(resources/"textures").parents:
                require_plain(resources/"textures"/parent,directory=True)
            require_plain(path)
            if path.suffix.casefold()==".dds":
                dds_file_info(path)

    def rebind_models(self, names, model, *, expected_model):
        """Switch selected placements to another existing GM as one scene edit."""
        from scene_bindings import descriptors

        self.require_editable()
        names=tuple(names)
        if not names or len(set(names)) != len(names):
            raise ProjectError("Choose distinct scene object IDs for model rebinding.")
        if not BASENAME.fullmatch(model) or not BASENAME.fullmatch(expected_model):
            raise ProjectError("Expected valid old and new GM model IDs.")
        selected=[self.find(name) for name in names]
        for item in selected:
            if item.model!=expected_model:
                raise ProjectError(f"Object {item.id} currently uses {item.model}, not {expected_model}.")
        if model==expected_model:
            return ()
        self.validate_model_payload(model)
        # Match the inspector's compatibility rule without clearing any saved clip.
        changed={item.id:replace(item,model=model) for item in selected}
        for item in changed.values():
            if item.clip:
                _,frames,*_=descriptors(self.root,item)
                if frames and frames[0]!=model:
                    raise ProjectError(f"Object {item.id} keeps clip {item.clip}; its first frame requires {frames[0]}.")
        candidate=[changed.get(item.id,item) for item in self.objects]
        build_bindings(self.root,candidate)
        # A batch rebind is one reversible edit, with a known resource-bearing
        # target in either direction. Other placement steps retain their form.
        self.history.append(_ModelRebindHistoryEdit(tuple(self.objects),tuple(candidate),names))
        self.objects = candidate
        self.redo_stack.clear()
        return tuple(changed.values())

    def require_model_rebind_target(self, target, ids, operation):
        from scene_bindings import descriptors
        by_id = {item.id:item for item in target}
        validated = set()
        for name in ids:
            item = by_id[name]
            try:
                if item.model not in validated:
                    self.validate_model_payload(item.model)
                    validated.add(item.model)
                if item.clip:
                    _,frames,*_ = descriptors(self.root,item)
                    if frames and frames[0] != item.model:
                        raise ProjectError(f"Clip {item.clip} requires first frame {frames[0]}.")
            except (OSError, ValueError) as error:
                raise ProjectError(f"Cannot {operation} model rebind for {name}: {error}") from error
        build_bindings(self.root,target)

    def replace_object(self, before, item):
        if item != before:
            self.change([item if current == before else current for current in self.objects])
        return item

    def linear_array(self, name, count, step):
        """Create a row of linked-resource copies in one scene edit."""
        self.require_editable()
        validate_array_parameters(count, step, MAX_SCENE_OBJECTS - len(self.objects))
        source = self.find(name)
        self.require_model(source.model)
        model_dir = self.root / "resource/models"
        require_plain(self.root / "resource", directory=True)
        require_plain(model_dir, directory=True)
        require_plain(model_dir / f"{source.model}.gm")
        occupied = {item.id.casefold() for item in self.objects}
        copies = []
        for i in range(1, count + 1):
            ident = next_copy_name(source.id, occupied)
            position = [value + delta * i for value, delta in zip((source.x, source.y, source.z), step)]
            copies.append(parse_object(dict(source.as_data(), id=ident, position=position)))
            occupied.add(ident.casefold())
        combined = [*self.objects, *copies]
        # Check positions and aggregate clip limits before inserting the entire row.
        build_bindings(self.root, combined)
        self.change(combined)
        return tuple(copies)

    def duplicate(self, name, new_name=None):
        self.require_editable()
        before = self.find(name)
        if new_name is None:
            occupied = {item.id.casefold() for item in self.objects}
            new_name = next_copy_name(name, occupied)
        item = parse_object(dict(before.as_data(), id=new_name))
        self.append_object(item)
        return item

    def duplicate_group(self, names, prefix, offset):
        """Copy linked placements with a common world offset in one scene edit."""
        self.require_editable()
        names,offset=tuple(names),tuple(offset)
        if not names or len(set(names))!=len(names):
            raise ProjectError("Choose distinct scene object IDs for group duplication.")
        if not BASENAME.fullmatch(prefix):
            raise ProjectError("Choose a valid explicit prefix for copied object IDs.")
        if len(offset)!=3 or any(type(v) not in (int,float) or not -2000<=v<=2000 for v in offset):
            raise ProjectError("Group copy requires three finite XYZ offsets up to +/-2000.")
        if len(self.objects)+len(names)>MAX_SCENE_OBJECTS:
            raise ProjectError(f"Group copy would exceed the scene's {MAX_SCENE_OBJECTS} object limit.")
        originals=[self.find(name) for name in names]
        occupied={item.id.casefold() for item in self.objects}
        copies=[]
        for item in originals:
            name=f"{prefix}-{item.id}"
            if not BASENAME.fullmatch(name):
                raise ProjectError(f"Copied object ID exceeds scene limits: {name}. Choose a shorter prefix.")
            if name.casefold() in occupied:
                raise ProjectError(f"Copied object ID already exists: {name}. Choose another prefix.")
            occupied.add(name.casefold())
            position=[a+b if b else a for a,b in zip((item.x,item.y,item.z),offset,strict=True)]
            copies.append(parse_object(dict(item.as_data(),id=name,position=position)))
        # Every linked GM is checked once; materials/clips and aggregate frame
        # and event limits are verified across originals plus all proposed copies.
        for model in dict.fromkeys(item.model for item in copies):
            self.validate_model_payload(model)
        combined=[*self.objects,*copies]
        build_bindings(self.root,combined)
        self.change(combined)
        return tuple(copies)

    def change(self, objects):
        self.history.append(self.objects)
        self.objects = objects
        self.redo_stack.clear()

    def change_group_placement(self, objects, placed):
        # A stock group or row owns one logical history entry. Keep the
        # placed snapshots rather than re-reading a template that may change.
        self.history.append(_GroupPlacementHistoryEdit(tuple(self.objects), tuple(objects), tuple(placed)))
        self.objects = objects
        self.redo_stack.clear()

    def require_group_placement_redo(self, entry):
        from scene_bindings import descriptors

        # Validate dependencies of the placements being reintroduced. An
        # Undo that removes these placements must still work when one is lost.
        models = dict.fromkeys(item.model for item in entry.placed)
        for item in entry.placed:
            try:
                _, frames, *_ = descriptors(self.root, item)
            except (OSError, ValueError) as error:
                raise ProjectError(f"Cannot redo group placement {item.id}: {error}") from error
            models.update(dict.fromkeys(frames))
        for model in models:
            try:
                self.validate_model_payload(model)
            except (OSError, ValueError) as error:
                raise ProjectError(f"Cannot redo group placement with model {model}: {error}") from error
        build_bindings(self.root, entry.after)

    def record_lighting_edit(self, before, after):
        # The lighting authoring command calls this only after a real write.
        # Keeping an exact byte pair retains deliberately formatted sidecars.
        if before != after:
            self.history.append(_LightingHistoryEdit(before, after))
            self.redo_stack.clear()

    def history_changes_lighting(self, *, redo=False):
        entries = self.redo_stack if redo else self.history
        return bool(entries and isinstance(entries[-1], _LightingHistoryEdit))

    def require_history_scene_revision(self):
        # The caller holds the stock project writer lock. Compare exact saved
        # bytes, not the dirty in-memory scene or a freshly parsed equivalent.
        path = self.root / SCENE
        message = "Saved scene changed on disk; reload the project before using scene history."
        if self.saved_data is None or not existing(path):
            raise ProjectError(message)
        require_plain(path)
        with path.open("rb") as stream:
            if stream.read(len(self.saved_data) + 1) != self.saved_data:
                raise ProjectError(message)

    def _step_history(self, source, destination, *, redo):
        if not source:
            return False
        entry = source[-1]
        if isinstance(entry, _LightingHistoryEdit):
            from scene_lighting import restore_lighting_edit
            expected, target = (entry.before, entry.after) if redo else (entry.after, entry.before)
            # Do not consume the history entry on a stale/failed disk write.
            restore_lighting_edit(self, expected, target)
            destination.append(entry)
        elif isinstance(entry, _ModelRebindHistoryEdit):
            with locked_project(self.root):
                self.require_history_scene_revision()
                expected,target = (entry.before,entry.after) if redo else (entry.after,entry.before)
                if tuple(self.objects) != expected:
                    raise ProjectError("Model rebind history no longer matches the current scene.")
                self.require_model_rebind_target(target,entry.ids,"redo" if redo else "undo")
                self.require_history_scene_revision()
                destination.append(entry)
                self.objects = list(target)
                source.pop()
            return True
        elif isinstance(entry, _GroupPlacementHistoryEdit):
            with locked_project(self.root):
                self.require_history_scene_revision()
                expected, target = (entry.before, entry.after) if redo else (entry.after, entry.before)
                if tuple(self.objects) != expected:
                    raise ProjectError("Group placement history no longer matches the current scene.")
                if redo:
                    self.require_group_placement_redo(entry)
                    self.require_history_scene_revision()
                destination.append(entry)
                self.objects = list(target)
                source.pop()
            return True
        else:
            # Placement steps stay in memory until explicit Save. Refuse a
            # stale checkpoint before changing either the snapshot or cursor.
            with locked_project(self.root):
                self.require_history_scene_revision()
                destination.append(self.objects)
                self.objects = entry
                source.pop()
            return True
        source.pop()
        return True

    def undo(self):
        return self._step_history(self.history, self.redo_stack, redo=False)

    def redo(self):
        return self._step_history(self.redo_stack, self.history, redo=True)

    @property
    def can_undo(self):
        return bool(self.history)

    @property
    def can_redo(self):
        return bool(self.redo_stack)

    def scene_data(self):
        return {"sceneSchemaVersion": 1, "objects": [item.as_data() for item in self.objects]}

    @property
    def dirty(self):
        return self.saved_data is not None and tuple(self.objects) != self.saved_objects

    def save(self):
        self.require_editable()
        path = self.root / SCENE
        with locked_project(self.root):
            if not existing(path):
                raise ProjectError("Файл сцены изменился вне редактора. Открой проект заново.")
            require_plain(path)
            if path.read_bytes() != self.saved_data:
                raise ProjectError("Файл сцены изменился вне редактора. Открой проект заново.")
            # A dependency can disappear after a successful Undo/Redo. Guard
            # only existing placements whose model changes at this save.
            saved_models = {item.id:item.model for item in self.saved_objects}
            rebound = [item.id for item in self.objects
                       if item.id in saved_models and saved_models[item.id] != item.model]
            if rebound:
                self.require_model_rebind_target(self.objects,rebound,"save")
                self.require_history_scene_revision()
            content = json_bytes(self.scene_data())
            replace_bytes(path, content)
            self.saved_data = content
            self.saved_objects = tuple(self.objects)

    def install_extension(self, source):
        self.require_editable()
        source = Path(source).absolute()
        require_plain(source, directory=True)
        data, content = read_extension(source)
        relative = Path("program") / data["script"]
        target = self.root / relative
        with locked_project(self.root):
            require_plain(target.parent, directory=True)
            descriptor = self.root / EXTENSION
            from scene_triggers import read_scene_triggers
            if any(row["mode"] == "use-toggle" for row in read_scene_triggers(self.root)):
                raise ProjectError("Use-toggle zones require stock Interact ownership without a custom extension.")
            if existing(descriptor) or existing(target):
                raise ProjectError("Расширение уже установлено или имя скрипта занято")
            with target.open("xb") as output:
                try:
                    output.write((source / relative).read_bytes())
                    output.flush()
                except BaseException:
                    output.close()
                    target.unlink()
                    raise
            try:
                replace_bytes(descriptor, content)
            except BaseException:
                target.unlink()
                raise
        self.extension = data

    def inspect(self):
        return {
            "id": self.id, "schemaVersion": 1, "scriptApiVersion": 1, "editable": self.editable,
            "objects": [item.as_data() for item in self.objects], "scriptEntities": self.references,
            "resources": list(self.resources), "extension": self.extension,
        }

    def object_script(self, bindings=None, aliases=None, triggers=None, actions=None, *, describe=None, staged_root=None):
        from scene_actions import compile_scene_action_runtime, read_scene_actions, scene_action_calls
        from scene_audio import compile_audio_runtime, audio_script_calls, read_scene_audio
        from scene_lod import LOD_RUNTIME, lod_calls, read_lod
        from scene_bindings import staged_descriptions
        from scene_clip_transitions import read_rows as animation_transition_rows
        from npc_scene_actions import read_npc_actions
        from scene_triggers import compile_trigger_runtime, read_scene_triggers, read_trigger_observer, trigger_script_calls, validate_use_context

        def number(value):
            return f"{value:.8f}"

        aliases = aliases or {}
        if bindings is None:
            bindings = build_bindings(self.root, self.objects, aliases)
        bound_calls, _, clips = bindings
        if triggers is None:
            triggers = read_scene_triggers(self.root)
        if actions is None:
            actions = read_scene_actions(self.root,triggers,self.objects)
        native_root = staged_root or self.root
        npc_actions = read_npc_actions(native_root, self.objects, describe)
        audio_cues = read_scene_audio(native_root, triggers, self.objects, describe=describe)
        _, _, observer_index = read_trigger_observer(native_root, self.objects, describe)
        calls = list(trigger_script_calls(triggers, observer_index))
        helper = ['#include "scene_bindings.c"', ""] if bound_calls else []
        if triggers:
            validate_use_context(native_root, triggers, self.objects, describe=describe)
            helper.append(compile_trigger_runtime(triggers))
        conditions = any("requiresFlag" in row for row in actions)
        if actions or npc_actions:
            helper.append(compile_scene_action_runtime(conditions))
        for item in self.objects:
            operation = "EditorSpawn"
            model = aliases.get((item.material, item.model), item.model)
            arguments = f'"{item.id}", "{model}", {number(item.x)}, {number(item.y)}, ' \
                        f'{number(item.z)}, {number(math.radians(item.yaw))}'
            if item.scale != 1.0:
                operation = "EditorSpawnScaled"
                arguments += f", {number(item.scale)}"
            calls.append(f"    if ({operation}({arguments}) == 0) return 0;")
            calls.extend(bound_calls.get(item.id, ()))
        lod = read_lod(native_root, self.objects, actions=actions, npc=npc_actions)
        if lod:
            helper.append(LOD_RUNTIME)
            calls.extend(lod_calls(lod, aliases, describe or staged_descriptions(native_root)))
        calls.extend(scene_action_calls(actions, self.objects, npc_actions))
        if audio_cues:
            helper.append(compile_audio_runtime(audio_cues))
            calls.extend(audio_script_calls(audio_cues))
        if any("trigger" in row for row in animation_transition_rows(native_root)):
            calls.append('    SetEventHandler("WindsBayEditorTrigger", "WBEditorReadClipTransition", 0);')
        if clips:
            calls.append('    SetEventHandler("frame", "WBEditorTickClips", 0);')
        if any(item.scale != 1.0 for item in self.objects):
            helper.extend([
                "int EditorSpawnScaled(string id, string model, float x, float y, float z, float yaw, float scale)",
                "{",
                "    int index;",
                "    float c;",
                "    float s;",
                "    if (EditorSpawn(id, model, x, y, z, yaw) == 0) return 0;",
                "    index = editorCount - 1;",
                "    c = cos(yaw) * scale;",
                "    s = sin(yaw) * scale;",
                '    SendMessage(&editorEntities[index], "lffffffffffff", 20506, x, y, z,',
                "        c, 0.0, 0.0 - s, 0.0, scale, 0.0, s, 0.0, c);",
                '    Trace("WB_EDITOR_SCALE id=" + id + " scale=" + scale);',
                "    return 1;",
                "}",
                "",
            ])
        from scene_lifecycle import lifecycle_script
        return "\n".join([*helper, lifecycle_script(calls, clips, bool(triggers), bool(actions or npc_actions), bool(audio_cues), conditions=conditions, lod=bool(lod),
                     dwell=any("dwellMs" in row for row in triggers))])

    def materialize(self, destination):
        destination.mkdir()
        for name in (MANIFEST, "engine.ini"):
            shutil.copyfile(self.root / name, destination / name)
        for name in ("program", "resource"):
            directory = self.root / name
            for file in rooted_files(directory):
                target = destination / name / file.relative_to(directory)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, target)
        if self.editable:
            from material_profiles import selected_aliases
            from resource_index import gm_info
            from scene_bindings import staged_descriptions
            from scene_triggers import read_scene_triggers
            from scene_actions import read_scene_actions
            from scene_audio import audio_dependencies, read_scene_audio
            from scene_clip_transitions import resolve_transitions
            from scene_lighting import apply_staged_lighting
            from scene_camera import apply_staged_start_camera
            from scene_input import apply_staged_input
            from scene_lod import LOD_PATH, lod_material_proxy, model_path, read_lod

            apply_staged_lighting(destination)
            apply_staged_start_camera(destination)
            apply_staged_input(destination)

            # All quality variants and source assets stay intact; only the
            # isolated output adds GM texture aliases to its launch script.
            # Resolve only the bytes that are actually copied into this run. A
            # shared per-pass resolver avoids repeated material/clip checks but
            # keeps independent per-object animation/event budgets and emission.
            describe = staged_descriptions(destination)
            transitions = resolve_transitions(destination, self.objects, describe=describe)
            placements = [*self.objects, *(item for _, item in transitions.values())]
            lod = read_lod(destination, self.objects)
            if lod and (proxy := lod_material_proxy(lod)):
                placements.append(proxy)
            aliases = selected_aliases(destination, destination, placements, describe=describe)
            bindings = build_bindings(destination, self.objects, aliases, describe=describe, transitions=transitions)
            (destination / SCENE).write_bytes(json_bytes(self.scene_data()))
            program = destination / "program"
            triggers = read_scene_triggers(destination)
            actions = read_scene_actions(destination,triggers,self.objects)
            (program / "editor_objects.c").write_text(
                self.object_script(bindings, aliases, triggers, actions, describe=describe, staged_root=destination),
                encoding="ascii", newline="\n")
            if bindings[0]:
                materialize_runtime(program)
            extension_code = "void WindsBayExtensionReady() {}\n"
            if self.extension:
                script = PurePosixPath(self.extension["script"]).name
                extension_code = f'#include "{script}"\n'
                (destination / EXTENSION).write_bytes(json_bytes(self.extension))
            (program / "editor_extension.c").write_text(extension_code, encoding="ascii", newline="\n")
            models = {item.model for item in self.objects} | set(aliases.values())
            required = self.required | bindings[1] | {f"resource/models/{name}.gm" for name in models}
            required |= audio_dependencies(read_scene_audio(destination, triggers, self.objects, transitions=transitions, describe=describe))
            if lod:
                required.update((LOD_PATH, model_path(lod[0]["farModel"])))
            # Derive texture closure from the staged GM files, including declared script
            # models, clip frames and generated aliases; a ZIP alone cannot prove these links.
            for relative in sorted(required):
                if relative.startswith("resource/models/") and relative.casefold().endswith(".gm"):
                    textures, _ = gm_info(destination / relative)
                    for texture in textures:
                        require_plain(destination / texture)
                        required.add(texture)
            (destination / MANIFEST).write_bytes(json_bytes({**self.manifest, "requiredResources": sorted(required)}))


def stage_empty(source, destination, water):
    # Whitelist the editor's runtime skeleton. No sample project models or
    # scripts with implicit placements cross into a clean scene.
    program = destination / "program"
    program.mkdir(parents=True)
    (destination / "resource/models").mkdir(parents=True)
    required = ("resource/ini/fonts.ini", "resource/techniques/windsbay_quay.fx")
    for relative in ("engine.ini", *required,
                     "program/editor_world.c", "program/editor_scene.c", "program/editor_check.c"):
        file = source.root / relative
        target = destination / relative
        require_plain(file)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, target)
    (program / "editor_environment.c").write_text(
        "int EditorLoadEnvironment() { return " + ("EditorAddWater()" if water else "1") + "; }\n", encoding="ascii")
    (program / "editor_objects.c").write_text("int SpawnEditorObjects() { return 1; }\n", encoding="ascii")
    (program / "editor_extension.c").write_text("void WindsBayExtensionReady() {}\n", encoding="ascii")
    (destination / MANIFEST).write_bytes(json_bytes({**source.manifest, "requiredResources": list(required)}))
    (destination / SCENE).write_bytes(json_bytes(dict(sceneSchemaVersion=1, objects=[])))


def new_project(template, destination, id, *, empty=False, water=False):
    if not PROJECT_ID.fullmatch(id):
        raise ProjectError("Имя проекта должно состоять из строчных латинских букв, цифр и дефисов")
    destination = Path(destination).absolute()
    if existing(destination):
        raise ProjectError("Выбери новый каталог проекта")
    source = Project(template)
    source.require_editable()
    with tempfile.TemporaryDirectory(prefix="windsbay-new-", dir=destination.parent) as temp:
        staged = Path(temp) / "project"
        if empty:
            stage_empty(source, staged, water)
        else:
            if water:
                raise ProjectError("Параметр water применим только к пустому проекту")
            source.materialize(staged)
        manifest, _ = read_json(staged / MANIFEST)
        (staged / MANIFEST).write_bytes(json_bytes({**manifest, "id": id}))
        if existing(destination):
            raise ProjectError("Каталог проекта уже создан")
        staged.rename(destination)
    return Project(destination)
