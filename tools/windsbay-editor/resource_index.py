"""Index project assets and local authoring sources without changing project files."""

from dataclasses import dataclass, field
import hashlib
import math
import os
from pathlib import Path
from dds_validation import dds_file_info
import re
import struct

from clip_preview import imported_uri, read_gltf, sequence
from project_model import BASENAME, ProjectError, check_version, read_json, require_plain, rooted_files, validate_resource
from scene_bindings import clip_events, clip_npc, clip_rig
from scene_groups import read_group
from material_profiles import material_diffuse


TEXTURE_TYPES = {'.dds', '.png', '.jpg', '.jpeg', '.tga', '.tx'}
GM_HEADER = struct.Struct('<11i7f')


@dataclass(frozen=True)
class ResourceRecord:
    key: str
    name: str
    relative_path: str
    path: Path
    kind: str
    sha256: str
    dependencies: tuple = ()
    missing: tuple = ()
    asset_id: str | None = None
    metadata: dict = field(default_factory=dict)
    error: str = ''

    @property
    def assignable(self):
        return self.kind in {'material', 'clip'} and not self.error and not self.missing

    @property
    def placeable(self):
        if self.kind == 'group':
            return self.relative_path == f'resource/groups/{self.path.name}' and not self.error and not self.missing
        return self.kind == 'model' and self.relative_path == f'resource/models/{self.path.name}' and not self.error


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def gm_info(path):
    with path.open('rb') as data:
        header = data.read(GM_HEADER.size)
        if len(header) != GM_HEADER.size:
            raise ProjectError('Усечённый заголовок GM')
        version, _, name_size, names, count, slots, _, _, objects, tris, _ = GM_HEADER.unpack(header)[:11]
        if (version != 825110581 or min(name_size, names, count, slots, objects, tris) < 0 or
                name_size + 4 * (names + count) > min(path.stat().st_size - GM_HEADER.size, 4 * 1024 * 1024)):
            raise ProjectError('Некорректный заголовок GM')
        strings = data.read(name_size)
        data.seek(4 * names, 1)
        offsets = struct.unpack(f'<{count}i', data.read(4 * count))
    textures = []
    for offset in offsets:
        end = strings.find(b'\0', offset)
        if not 0 <= offset < end:
            raise ProjectError('Некорректное имя текстуры GM')
        name = strings[offset:end].decode('utf-8')
        textures.append(validate_resource(f'resource/textures/{name}'))
    return textures, {'material_slots': slots, 'parts': objects, 'triangles': tris}


def descriptor(path, kind):
    data, _ = read_json(path)
    name = data.get('id')
    check_version(data, 'schemaVersion')
    if not isinstance(name, str) or not BASENAME.fullmatch(name):
        raise ProjectError('Некорректный id ресурса')
    if path.name != f'{name}.{kind}.json':
        raise ProjectError('Имя ресурса должно совпадать с id')
    if kind == 'material':
        if set(data) - {'diffuse'} != {'schemaVersion', 'id', 'technique', 'resource'} or not isinstance(data['technique'], str) or not data['technique']:
            raise ProjectError('Для материала нужны техника и файл эффекта')
        resource = validate_resource(data['resource'])
        if not resource.startswith('resource/techniques/') or not resource.endswith('.fx'):
            raise ProjectError('Техника должна использовать FX в resource/techniques/')
        diffuse = material_diffuse(data)
        return name, (resource, *diffuse.values()) if diffuse else (resource,), {
            'technique': data['technique'], 'diffuse': diffuse,
        }
    if set(data) - {'rig', 'animation', 'events', 'npc'} != {'schemaVersion', 'id', 'fps', 'frames'}:
        raise ProjectError('Для клипа нужны fps и кадры GM')
    frames, fps = data['frames'], data['fps']
    if (type(fps) not in (int, float) or not math.isfinite(fps) or fps <= 0 or not isinstance(frames, list) or
            not frames or any(not isinstance(frame, str) or not BASENAME.fullmatch(frame) for frame in frames)):
        raise ProjectError('Некорректная частота или последовательность кадров GM')
    dependencies = tuple(f'resource/models/{frame}.gm' for frame in frames)
    if rig := clip_rig(data):
        dependencies += (rig[0],)
    return name, dependencies, {
        'frames': tuple(frames), 'fps': fps, 'duration': len(frames) / fps,
        'rig': rig, 'events': clip_events(data, len(frames)), 'npc': clip_npc(data),
    }


def resource_kind(path, relative):
    if relative.startswith('resource/materials/') and path.name.endswith('.material.json'):
        return 'material'
    if relative.startswith('resource/animations/') and path.name.endswith('.clip.json'):
        return 'clip'
    if relative.startswith('resource/groups/') and path.name.endswith('.group.json'):
        return 'group'
    return {'.gm': 'model', '.glb': 'gltf', '.gltf': 'gltf', '.fx': 'effect',
            '.wav': 'audio', '.ogg': 'audio', '.bin': 'buffer'}.get(
        path.suffix.casefold(), 'texture' if path.suffix.casefold() in TEXTURE_TYPES else 'file')


class ResourceIndex:
    def __init__(self, project_root, source_roots=()):
        root = Path(os.path.abspath(project_root))
        require_plain(root, directory=True)
        self.root = root
        self.source_roots = tuple(Path(os.path.abspath(path)) for path in source_roots)
        self.records = {}

    def gltf_records(self, path, key, relative, root, digest, indexed_paths):
        document, _ = read_gltf(path)
        dependencies = []
        missing = []
        for item in [*document.get('buffers', []), *document.get('images', [])]:
            if 'uri' not in item:
                continue
            target = imported_uri(path, item['uri'], root, must_exist=False)
            if target is None:
                continue
            name = indexed_paths.get(target, str(target.relative_to(root).as_posix()))
            dependencies.append(name)
            if not os.path.lexists(target):
                missing.append(name)
            else:
                imported_uri(path, item['uri'], root)
        dependencies = tuple(dict.fromkeys(dependencies))
        missing = tuple(dict.fromkeys(missing))
        source = {'allowed_root': str(root)}
        yield ResourceRecord(key, path.name, relative, path, 'gltf', digest, dependencies, missing,
                             metadata={**source, 'skins': len(document.get('skins', [])),
                                       'clips': len(document.get('animations', []))})
        for index, animation in enumerate(document.get('animations', [])):
            name = animation.get('name') or f'Клип {index + 1}'
            if not isinstance(name, str):
                raise ProjectError('Имя клипа glTF должно быть строкой')
            yield ResourceRecord(f'{key}#clip={index}', name, relative, path, 'gltf_clip', digest,
                                 dependencies, missing, metadata={**source, 'clip_index': index})
        for index, material in enumerate(document.get('materials', [])):
            name = material.get('name') or f'Материал {index + 1}'
            if not isinstance(name, str):
                raise ProjectError('Имя материала glTF должно быть строкой')
            factors = material.get('pbrMetallicRoughness', {})
            color = sequence(factors.get('baseColorFactor', (1, 1, 1, 1)), 4)
            yield ResourceRecord(f'{key}#material={index}', name, relative, path, 'gltf_material', digest,
                                 dependencies, missing, metadata={'base_color': color})

    def refresh(self):
        paths = {path: (path.relative_to(self.root).as_posix(), self.root)
                 for path in rooted_files(self.root / 'resource')}
        for index, path in enumerate(self.source_roots, 1):
            if path.is_dir():
                folder = path
                files = rooted_files(folder)
            else:
                require_plain(path)
                folder, files = path.parent, (path,)
            for entry in files:
                if entry.suffix.casefold() in TEXTURE_TYPES | {'.glb', '.gltf', '.bin'} and entry not in paths:
                    paths[entry] = (f'source:{index}/{entry.relative_to(folder).as_posix()}', folder)
        indexed_paths = {path: key for path, (key, _) in paths.items()}
        present = {key.casefold() for key in indexed_paths.values()}
        records = {}
        for path, (key, root) in sorted(paths.items(), key=lambda item: item[1][0].casefold()):
            digest = ''
            kind = resource_kind(path, key)
            try:
                digest = sha256(path)
                if kind == 'gltf':
                    records.update((item.key, item) for item in list(self.gltf_records(path, key, key, root, digest, indexed_paths)))
                    continue
                asset_id, dependencies, metadata = None, (), {}
                if kind in {'material', 'clip'}:
                    asset_id, dependencies, metadata = descriptor(path, kind)
                elif kind == 'group':
                    asset_id, members, dependencies = read_group(path)
                    metadata = {'members': tuple(item.id for item in members), 'scene_members': members}
                elif kind == 'model':
                    dependencies, metadata = gm_info(path)
                    asset_id = path.stem
                elif path.suffix.casefold() == '.dds':
                    metadata = dds_file_info(path)
                elif kind == 'effect' and path.stat().st_size < 1024 * 1024:
                    metadata = {'techniques': tuple(re.findall(r'(?im)^[ \t]*technique[ \t]+(\w+)',
                                                               path.read_text(encoding='utf-8-sig', errors='replace')))}
                dependencies = tuple(dict.fromkeys(dependencies))
                missing = tuple(reference for reference in dependencies if reference.casefold() not in present)
                records[key] = ResourceRecord(key, path.name, key, path, kind, digest, dependencies, missing, asset_id, metadata)
            except (OSError, ValueError, UnicodeError, KeyError, TypeError, AttributeError, struct.error) as error:
                records[key] = ResourceRecord(key, path.name, key, path, kind, digest, error=str(error))
        self.records = records
        return tuple(records.values())

    def get(self, key):
        return self.records.get(key)
