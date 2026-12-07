"""Export an editable scene to the native D3D11 viewport."""

import argparse
import math
from pathlib import Path
import struct
import sys

from clip_preview import GltfPreview, column_matrix, lookup
from project_model import Project, ProjectError, require_plain
from resource_index import GM_HEADER, descriptor, gm_info
from material_profiles import diffuse_for


GM_OBJECT = struct.Struct("<3i4f19i")
GM_BUFFER = struct.Struct("<2i")
GM_VERTEX = struct.Struct("<6fI2f")
VERTEX = struct.Struct("<6fI2f4B4f")
PLACEMENT = struct.Struct("<6fI")


def gm_mesh(path, texture_id, diffuse=None):
    require_plain(path)
    if path.stat().st_size > 64 * 1024 * 1024:
        raise ProjectError(f"Файл GM слишком велик: {path.name}")
    data = path.read_bytes()
    if len(data) < GM_HEADER.size:
        raise ProjectError(f"Усечённый GM: {path.name}")
    version, _, names_size, names, textures, materials, lights, labels, objects, triangles, buffers = (
        GM_HEADER.unpack_from(data)[:11]
    )
    if version != 825110581 or min(names_size, names, textures, materials, lights, labels, objects, triangles, buffers) < 0:
        raise ProjectError(f"Некорректный заголовок GM: {path.name}")
    material_start = GM_HEADER.size + names_size + (names + textures) * 4
    object_start = material_start + materials * 56 + lights * 80 + labels * 108
    triangle_start = object_start + objects * GM_OBJECT.size
    buffer_start = triangle_start + triangles * 6
    vertex_start = buffer_start + buffers * GM_BUFFER.size
    if vertex_start > len(data):
        raise ProjectError(f"Усечённый GM: {path.name}")

    streams = []
    for index in range(buffers):
        kind, length = GM_BUFFER.unpack_from(data, buffer_start + index * GM_BUFFER.size)
        stride = 36 + (kind & 3) * 8 + (kind >> 2) * 8
        if not 0 <= kind <= 7 or length < 0 or length % stride or vertex_start + length > len(data):
            raise ProjectError(f"Некорректный буфер GM: {path.name}")
        streams.append((kind, stride, vertex_start, length // stride))
        vertex_start += length

    output_vertices = bytearray()
    output_indices = []
    sections = bytearray()
    texture_paths, _ = gm_info(path)
    for index in range(objects):
        row = GM_OBJECT.unpack_from(data, object_start + index * GM_OBJECT.size)
        flags = row[2]
        buffer, face_count, face_start, vertex_count, base, material = row[7:13]
        if not flags & 1 or not face_count:
            continue
        if not 0 <= buffer < len(streams) or min(face_count, face_start, vertex_count, base) < 0:
            raise ProjectError(f"Некорректная геометрия GM: {path.name}")
        kind, stride, offset, available = streams[buffer]
        if kind >= 4 or base + vertex_count > available or face_start + face_count > triangles:
            raise ProjectError(f"Неподдерживаемая геометрия GM: {path.name}")
        start = len(output_vertices) // VERTEX.size
        for vertex in range(base, base + vertex_count):
            x, y, z, nx, ny, nz, argb, u, v = GM_VERTEX.unpack_from(data, offset + stride * vertex)
            if not all(math.isfinite(value) for value in (x, y, z, nx, ny, nz, u, v)):
                raise ProjectError(f"Некорректная вершина GM: {path.name}")
            rgba = (argb & 0xFF00FF00) | ((argb & 0xFF) << 16) | ((argb >> 16) & 0xFF)
            output_vertices += VERTEX.pack(x, y, z, nx, ny, nz, rgba, u, v, 0, 0, 0, 0, 0, 0, 0, 0)
        slot = 0
        if 0 <= material < materials:
            if diffuse is not None:
                slot = texture_id(diffuse)
            else:
                values = struct.unpack_from("<6I8i", data, material_start + material * 56)
                texture = values[10]
                if values[6] == 1 and 0 <= texture < len(texture_paths):
                    slot = texture_id(texture_paths[texture])
        sections += struct.pack("<3I", len(output_indices), face_count * 3, slot)
        for face in range(face_start, face_start + face_count):
            triangle = struct.unpack_from("<3H", data, triangle_start + face * 6)
            if max(triangle) >= vertex_count:
                raise ProjectError(f"Некорректный индекс GM: {path.name}")
            output_indices.extend(start + vertex for vertex in triangle)
    if not output_indices:
        raise ProjectError(f"В GM нет видимой геометрии: {path.name}")
    return (struct.pack("<5I", len(output_vertices) // VERTEX.size, len(output_indices), len(sections) // 12, 0, 0) +
            output_vertices + struct.pack(f"<{len(output_indices)}I", *output_indices) + sections)


def skinned_mesh(path, root, animation, textures_by_name, texture_id):
    preview = GltfPreview(path, root)
    meshes = [node for node in preview.nodes if "mesh" in node and "skin" in node]
    if len(meshes) != 1:
        raise ProjectError("Для скелетного просмотра нужен один меш с привязкой к скелету.")
    node = meshes[0]
    skin = node["skin"]
    joints = len(lookup(preview.skins, skin)[0])
    clip = lookup(preview.clips, animation)
    poses = max(1, math.ceil(clip.duration * 30))
    if joints > 128 or poses > 360:
        raise ProjectError("Скелетный клип превышает лимит костей или длительности предпросмотра.")
    mesh = lookup(preview.document["meshes"], node["mesh"])
    vertices = bytearray()
    indices = []
    sections = bytearray()
    for primitive in mesh["primitives"]:
        if primitive.get("mode", 4) != 4:
            raise ProjectError("Скелетный меш должен состоять из треугольников.")
        values = primitive["attributes"]
        positions = preview.accessor(values["POSITION"], 3)
        normals = preview.accessor(values["NORMAL"], 3)
        uv = preview.accessor(values["TEXCOORD_0"], 2)
        joint_rows = preview.mesh_accessor(values["JOINTS_0"], 4, {5121, 5123})
        weights = preview.accessor(values["WEIGHTS_0"], 4)
        faces = preview.mesh_accessor(primitive["indices"], 1, {5121, 5123, 5125})
        material = lookup(preview.document["materials"], primitive["material"])
        relative = textures_by_name.get(material.get("name", "") + "_basecolor.dds")
        slot = texture_id(relative) if relative else 0
        factor = material.get("pbrMetallicRoughness", {}).get("baseColorFactor", [1, 1, 1, 1])
        tint = 0xffffffff if slot else int.from_bytes(bytes(round(min(1, max(0, v)) * 255) for v in factor), "little")
        base = len(vertices) // VERTEX.size
        for point, normal, texcoord, bones, weight in zip(positions, normals, uv, joint_rows, weights, strict=True):
            total = sum(weight)
            if max(bones) >= joints or min(weight) < 0 or total <= 0:
                raise ProjectError("Недопустимый вес или индекс кости glTF.")
            vertices += VERTEX.pack(*point, *normal, tint, *texcoord, *bones, *(value / total for value in weight))
        if len(faces) % 3 or max(row[0] for row in faces) >= len(positions):
            raise ProjectError("Недопустимый индекс треугольника glTF.")
        sections += struct.pack("<3I", len(indices), len(faces), slot)
        indices.extend(base + index for index, in faces)
    matrices = bytearray()
    for frame in range(poses):
        for matrix in preview.sample(animation, frame / 30).skin_matrices[skin]:
            matrices += struct.pack("<16f", *column_matrix(matrix))
    return (struct.pack("<5I", len(vertices) // VERTEX.size, len(indices), len(sections) // 12, joints, poses) +
            vertices + struct.pack(f"<{len(indices)}I", *indices) + sections + matrices)


def dds_texture(path):
    require_plain(path)
    with path.open("rb") as file:
        header = file.read(128)
        if len(header) != 128 or header[:4] != b"DDS " or struct.unpack_from("<I", header, 4)[0] != 124:
            raise ProjectError(f"Некорректный DDS: {path.name}")
        height, width = struct.unpack_from("<2I", header, 12)
        encoding = {b"DXT1": (1, 8), b"DXT5": (3, 16)}.get(header[84:88])
        if not encoding or min(width, height) < 4 or max(width, height) > 4096 or width % 4 or height % 4:
            raise ProjectError(f"D3D11-предпросмотр поддерживает DDS BC1 и BC3: {path.name}")
        format_id, block = encoding
        size = width * height // 16 * block
        payload = file.read(size)
        if len(payload) != size:
            raise ProjectError(f"Усечённый DDS: {path.name}")
    return struct.pack("<3I", width, height, format_id) + payload


def export(project, destination):
    if not project.editable:
        raise ProjectError("Для D3D11-предпросмотра нужна редактируемая сцена")
    models = {}
    textures = {}
    textures_by_name = {Path(relative).name: relative for relative in project.resources
                        if relative.startswith("resource/textures/")}
    items = []

    def texture_id(relative):
        if relative not in project.resources:
            raise ProjectError(f"Текстура отсутствует в проекте: {relative}")
        if relative not in textures:
            textures[relative] = (len(textures) + 1, dds_texture(project.root / relative))
        return textures[relative][0]

    def frame(name, diffuse=None):
        key = (name, diffuse)
        if key not in models:
            relative = f"resource/models/{name}.gm"
            if relative not in project.resources:
                raise ProjectError(f"Ресурс отсутствует в проекте: {relative}")
            models[key] = (len(models), gm_mesh(project.root / relative, texture_id, diffuse))
        return models[key][0]

    def place(position, yaw, scale, fps, frames):
        items.append(PLACEMENT.pack(*position, yaw, scale, fps, len(frames)) + struct.pack(f"<{len(frames)}I", *frames))

    # The quay is initialized by the scene script, independent of authored objects.
    if "resource/models/wb_port.gm" in project.resources:
        place((0, 0, 0), 0, 1, 0, [frame("wb_port")])
    for item in project.objects:
        diffuse = diffuse_for(project.root, item.material)
        if item.clip:
            relative = f"resource/animations/{item.clip}.clip.json"
            if relative not in project.resources:
                raise ProjectError(f"Клип не найден: {item.clip}")
            _, _, clip = descriptor(project.root / relative, "clip")
            if clip["rig"]:
                if diffuse:
                    raise ProjectError("DDS-пресет не поддерживается скелетным GLB в предпросмотре.")
                rig, animation = clip["rig"]
                if rig not in project.resources:
                    raise ProjectError(f"Модель скелета отсутствует в проекте: {rig}")
                key = (rig, animation)
                if key not in models:
                    models[key] = (len(models), skinned_mesh(project.root / rig, project.root / "resource",
                                                            animation, textures_by_name, texture_id))
                frames, fps = [models[key][0]], 0
            else:
                frames = [frame(name.removeprefix("resource/models/").removesuffix(".gm"), diffuse) for name in clip["frames"]]
                fps = clip["fps"]
        else:
            frames, fps = [frame(item.model, diffuse)], 0
        place((item.x, item.y, item.z), item.yaw, item.scale, fps, frames)

    if not items:
        raise ProjectError("В сцене нет объектов для D3D11")
    if len(models) > 256 or len(textures) > 256 or len(items) > 4096:
        raise ProjectError("Сцена превышает лимит моделей, текстур или объектов D3D11")
    with destination.open("xb") as file:
        file.write(struct.pack("<4sIII", b"WBR3", len(models), len(items), len(textures)))
        for _, payload in textures.values():
            file.write(payload)
        for _, payload in models.values():
            file.write(payload)
        file.writelines(items)
    return len(models), len(items)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        models, objects = export(Project(args.project), args.output)
    except (OSError, ValueError, struct.error) as error:
        print(f"WB_D3D11_EXPORT_ERROR {error}", file=sys.stderr)
        return 1
    print(f"WB_D3D11_EXPORT meshes={models} objects={objects}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
