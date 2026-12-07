"""Read and sample local glTF 2.0 skeletons for the editor timeline."""

import base64
from bisect import bisect_right
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import struct
from urllib.parse import unquote, urlsplit

from project_model import ProjectError, require_plain, unique_fields


IDENTITY = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
WIDTHS = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4, 'MAT4': 16}
COMPONENTS = {5121: 'B', 5123: 'H', 5125: 'I', 5126: 'f'}


def imported_uri(path, uri, root, must_exist=True):
    """Resolve an external URI with no network or access outside the selected asset root."""
    if not isinstance(uri, str):
        raise ProjectError('URI glTF должен быть строкой')
    if uri.startswith('data:'):
        return None
    parts = urlsplit(uri)
    relative = unquote(parts.path)
    if (parts.scheme or parts.netloc or parts.query or parts.fragment or not relative or
            PurePosixPath(relative).is_absolute() or re.search(r'[<>:"|?*\\\x00-\x1f]', relative)):
        raise ProjectError(f'Некорректная ссылка glTF: {uri}')
    target = Path(os.path.abspath(path.parent / relative))
    if not target.is_relative_to(root):
        raise ProjectError(f'Зависимость glTF вне каталога ресурсов: {uri}')
    if must_exist:
        for parent in reversed(target.parents):
            if parent.is_relative_to(root):
                require_plain(parent, directory=True)
        require_plain(target)
    return target


def read_gltf(path, binary=False):
    require_plain(path)
    payload = None
    if path.suffix.casefold() == '.glb':
        with path.open('rb') as stream:
            if (header := stream.read(12)) and len(header) == 12:
                magic, version, length = struct.unpack('<4sII', header)
                if magic != b'glTF' or version != 2 or length != path.stat().st_size:
                    raise ProjectError(f'Некорректный заголовок GLB: {path.name}')
            else:
                raise ProjectError(f'Усечённый GLB: {path.name}')
            section = stream.read(8)
            if len(section) != 8:
                raise ProjectError(f'Нет JSON в GLB: {path.name}')
            size, kind = struct.unpack('<I4s', section)
            if kind != b'JSON' or size > 16 * 1024 * 1024 or 20 + size > length:
                raise ProjectError(f'Некорректный JSON-блок GLB: {path.name}')
            text = stream.read(size)
            if binary and (section := stream.read(8)):
                if len(section) != 8:
                    raise ProjectError(f'Усечённый BIN в GLB: {path.name}')
                size, kind = struct.unpack('<I4s', section)
                if kind != b'BIN\0' or size > 128 * 1024 * 1024 or stream.tell() + size != length:
                    raise ProjectError(f'Некорректный BIN в GLB: {path.name}')
                payload = stream.read(size)
    else:
        if path.stat().st_size > 16 * 1024 * 1024:
            raise ProjectError(f'Слишком большой glTF: {path.name}')
        text = path.read_bytes()
    document = json.loads(text.decode('utf-8-sig'), object_pairs_hook=unique_fields)
    if not isinstance(document, dict) or document.get('asset', {}).get('version') != '2.0':
        raise ProjectError(f'Ожидается glTF 2.0: {path.name}')
    return document, payload


def sequence(values, width):
    if len(values) != width or not all(type(value) in (float, int) and math.isfinite(value) for value in values):
        raise ProjectError('Некорректный вектор в glTF')
    return tuple(values)


def normalize(q):
    length = math.hypot(*q)
    if length <= 1e-8:
        raise ProjectError('Нулевая ориентация в glTF')
    return tuple(value / length for value in q)


def slerp(first, second, ratio):
    first, second = normalize(first), normalize(second)
    dot = sum(a * b for a, b in zip(first, second))
    if dot < 0:
        second, dot = tuple(-value for value in second), -dot
    if dot > .9995:
        return normalize(tuple(a + (b - a) * ratio for a, b in zip(first, second)))
    angle = math.acos(min(1.0, dot))
    a = math.sin((1 - ratio) * angle) / math.sin(angle)
    b = math.sin(ratio * angle) / math.sin(angle)
    return tuple(a * x + b * y for x, y in zip(first, second))


def column_matrix(values):
    return tuple(values[column * 4 + row] for row in range(4) for column in range(4))


def multiply(first, second):
    return tuple(sum(first[row * 4 + term] * second[term * 4 + column] for term in range(4))
                 for row in range(4) for column in range(4))


def trs(translation, rotation, scale):
    x, y, z, w = normalize(rotation)
    sx, sy, sz = scale
    tx, ty, tz = translation
    return (
        (1 - 2 * (y*y + z*z)) * sx, 2 * (x*y - z*w) * sy, 2 * (x*z + y*w) * sz, tx,
        2 * (x*y + z*w) * sx, (1 - 2 * (x*x + z*z)) * sy, 2 * (y*z - x*w) * sz, ty,
        2 * (x*z - y*w) * sx, 2 * (y*z + x*w) * sy, (1 - 2 * (x*x + y*y)) * sz, tz,
        0, 0, 0, 1,
    )


@dataclass(frozen=True)
class PreviewClip:
    name: str
    start: float
    duration: float
    channels: tuple


@dataclass(frozen=True)
class PreviewFrame:
    node_positions: tuple
    bones: tuple
    skin_matrices: tuple
    animated_nodes: tuple
    node_matrices: tuple


@dataclass(frozen=True)
class Channel:
    node: int
    attribute: str
    times: tuple
    keys: tuple
    interpolation: str

    def at(self, time):
        cubic = self.interpolation == 'CUBICSPLINE'
        stride = 3 if cubic else 1
        offset = 1 if cubic else 0
        index = max(0, bisect_right(self.times, time) - 1)
        first = self.keys[index * stride + offset]
        rotation = self.attribute == 'rotation'
        if time <= self.times[0] or index == len(self.times) - 1 or self.interpolation == 'STEP':
            return normalize(first) if rotation else first
        second = self.keys[(index + 1) * stride + offset]
        interval = self.times[index + 1] - self.times[index]
        weight = (time - self.times[index]) / interval
        if cubic:
            outgoing = self.keys[index * 3 + 2]
            incoming = self.keys[(index + 1) * 3]
            w2, w3 = weight ** 2, weight ** 3
            result = tuple((2*w3 - 3*w2 + 1)*a + (w3 - 2*w2 + weight)*interval*b +
                           (-2*w3 + 3*w2)*c + (w3 - w2)*interval*d
                           for a, b, c, d in zip(first, outgoing, second, incoming))
            return normalize(result) if rotation else result
        if rotation:
            return slerp(first, second, weight)
        return tuple(a + (b - a) * weight for a, b in zip(first, second))


def lookup(items, index):
    if type(index) is not int or not 0 <= index < len(items):
        raise ProjectError('Некорректный индекс в glTF')
    return items[index]


class GltfPreview:
    def __init__(self, path, allowed_root=None):
        self.path = Path(os.path.abspath(path))
        self.root = Path(os.path.abspath(allowed_root)) if allowed_root else self.path.parent
        if not self.path.is_relative_to(self.root):
            raise ProjectError('glTF вне выбранного каталога ресурсов')
        try:
            self.document, chunk = read_gltf(self.path, binary=True)
            self.buffers = self.load_buffers(chunk)
            self.nodes = self.document.get('nodes', [])
            self.parents = self.read_parents()
            self.skins = tuple(self.read_skin(skin) for skin in self.document.get('skins', []))
            self.clips = tuple(self.read_clip(animation, index) for index, animation in
                               enumerate(self.document.get('animations', [])))
            self.rest()
        except (KeyError, IndexError, TypeError, AttributeError, ValueError, UnicodeError, struct.error, OverflowError) as error:
            if isinstance(error, ProjectError):
                raise
            raise ProjectError(f'Некорректный glTF: {self.path.name}: {error}') from error

    def load_buffers(self, embedded):
        result = []
        for index, buffer in enumerate(self.document.get('buffers', [])):
            uri = buffer.get('uri')
            length = buffer['byteLength']
            if type(length) is not int or not 0 <= length <= 128 * 1024 * 1024:
                raise ProjectError('Неподдерживаемый размер буфера glTF')
            if uri is None:
                if index != 0 or embedded is None:
                    raise ProjectError('В glTF нет данных буфера')
                data = embedded
            elif (target := imported_uri(self.path, uri, self.root)) is None:
                prefix, data = uri.split(',', 1)
                if not prefix.endswith(';base64'):
                    raise ProjectError('Буфер URI glTF должен использовать base64')
                data = base64.b64decode(data, validate=True)
            else:
                if target.stat().st_size != length:
                    raise ProjectError(f'Размер буфера не совпадает: {target.name}')
                data = target.read_bytes()
            if len(data) < length or len(data) > length + 3:
                raise ProjectError('Размер буфера glTF не совпадает с заявленным')
            result.append(data[:length])
        return result

    def accessor(self, index, width):
        return self.mesh_accessor(index, width, {5126})

    def mesh_accessor(self, index, width, components):
        accessor = lookup(self.document.get('accessors', []), index)
        component = accessor.get('componentType')
        if (component not in components or WIDTHS.get(accessor.get('type')) != width or
                'sparse' in accessor or accessor.get('normalized')):
            raise ProjectError('Неподдерживаемый тип данных glTF')
        view = lookup(self.document.get('bufferViews', []), accessor['bufferView'])
        data = lookup(self.buffers, view['buffer'])
        view_start, size = view.get('byteOffset', 0), view['byteLength']
        code = COMPONENTS[component]
        fmt = struct.Struct(f'<{width}{code}')
        offset, stride = accessor.get('byteOffset', 0), view.get('byteStride', fmt.size)
        count = accessor['count']
        if not all(type(value) is int for value in (view_start, size, offset, stride, count)) or not (
                0 <= view_start <= view_start + size <= len(data) and offset >= 0 and stride >= fmt.size and
                stride % struct.calcsize(code) == 0 and count > 0 and offset + (count - 1) * stride + fmt.size <= size):
            raise ProjectError('Некорректные границы буфера glTF')
        return tuple(sequence(fmt.unpack_from(data, view_start + offset + row * stride), width)
                     for row in range(count))

    def read_parents(self):
        parents = [-1] * len(self.nodes)
        for index, node in enumerate(self.nodes):
            for child in node.get('children', []):
                if lookup(parents, child) != -1:
                    raise ProjectError('У узла glTF несколько родителей')
                parents[child] = index
        return parents

    def read_skin(self, skin):
        joints = tuple(skin['joints'])
        if not joints or len(set(joints)) != len(joints):
            raise ProjectError('Некорректный список костей glTF')
        for joint in joints:
            lookup(self.nodes, joint)
        inverse = tuple(column_matrix(row) for row in self.accessor(skin['inverseBindMatrices'], 16)) \
            if 'inverseBindMatrices' in skin else (IDENTITY,) * len(joints)
        if len(inverse) != len(joints):
            raise ProjectError('Число матриц привязки glTF не совпадает с числом костей')
        return joints, inverse

    def read_clip(self, animation, index):
        channels = []
        seen = set()
        for entry in animation['channels']:
            target = entry['target']
            node, attribute = target['node'], target['path']
            if attribute == 'weights':
                continue  # Morph weights do not change the joint preview.
            if attribute not in ('translation', 'rotation', 'scale') or (node, attribute) in seen:
                raise ProjectError('Неподдерживаемый канал glTF')
            seen.add((node, attribute))
            if 'matrix' in lookup(self.nodes, node):
                raise ProjectError('Анимируемый узел glTF должен использовать TRS')
            sampler = lookup(animation['samplers'], entry['sampler'])
            interpolation = sampler.get('interpolation', 'LINEAR')
            if interpolation not in ('STEP', 'LINEAR', 'CUBICSPLINE'):
                raise ProjectError('Неподдерживаемая интерполяция glTF')
            times = tuple(row[0] for row in self.accessor(sampler['input'], 1))
            keys = self.accessor(sampler['output'], 4 if attribute == 'rotation' else 3)
            if times[0] < 0 or any(a >= b for a, b in zip(times, times[1:])) or len(keys) != len(times) * (
                    3 if interpolation == 'CUBICSPLINE' else 1):
                raise ProjectError('Некорректные ключи клипа glTF')
            channels.append(Channel(node, attribute, times, keys, interpolation))
        start = min((item.times[0] for item in channels), default=0.0)
        end = max((item.times[-1] for item in channels), default=start)
        return PreviewClip(animation.get('name') or f'Клип {index + 1}', start, end - start, tuple(channels))

    def rest(self):
        return self.evaluate({})

    def sample(self, clip_index, seconds):
        if not math.isfinite(seconds):
            raise ProjectError('Некорректное время предпросмотра')
        clip = lookup(self.clips, clip_index)
        time = clip.start + min(clip.duration, max(0.0, seconds))
        return self.evaluate({(item.node, item.attribute): item.at(time) for item in clip.channels})

    def evaluate(self, animated):
        local = []
        for index, node in enumerate(self.nodes):
            if 'matrix' in node:
                local.append(column_matrix(sequence(node['matrix'], 16)))
            else:
                values = [animated.get((index, path), node.get(path, default)) for path, default in (
                    ('translation', (0, 0, 0)), ('rotation', (0, 0, 0, 1)), ('scale', (1, 1, 1)))]
                local.append(trs(*(sequence(value, width) for value, width in zip(values, (3, 4, 3)))))
        world = {}
        for node in range(len(self.nodes)):
            ancestor = node
            trail = []
            seen = set()
            while ancestor != -1 and ancestor not in world:
                if ancestor in seen:
                    raise ProjectError('Цикл в иерархии костей glTF')
                seen.add(ancestor)
                trail.append(ancestor)
                ancestor = self.parents[ancestor]
            parent_world = world.get(ancestor, IDENTITY)
            for current in reversed(trail):
                parent_world = multiply(parent_world, local[current])
                world[current] = parent_world
        joints = {joint for joint_set, _ in self.skins for joint in joint_set}
        bones = tuple((parent, node) for node, parent in enumerate(self.parents) if parent >= 0 and
                      (not joints or (parent in joints and node in joints)))
        return PreviewFrame(tuple((world[node][3], world[node][7], world[node][11]) for node in range(len(local))),
                            bones, tuple(tuple(multiply(world[joint], bind) for joint, bind in zip(js, inverse))
                                         for js, inverse in self.skins),
                            tuple(sorted({node for node, _ in animated})),
                            tuple(world[node] for node in range(len(local))))
