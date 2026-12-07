"""Build textured GM pose meshes from static Blender GLB exports and DDS maps."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import struct

from import_glb import decode_primitive, lookup, read_glb, require, static_primitives, material_color


def inspect_dds(path, fourcc):
    data = path.read_bytes()
    require(len(data) >= 128 and data[:4] == b"DDS ", f"Invalid DDS header: {path.name}")
    header_size, _, height, width, _, depth, mip_count = struct.unpack_from("<7I", data, 4)
    require(header_size == 124 and struct.unpack_from("<I", data, 76)[0] == 32 and
            data[84:88] == fourcc and depth <= 1, f"Unexpected DDS format: {path.name}")
    require(4 <= width <= 2048 and 4 <= height <= 2048 and
            (width & (width - 1)) == 0 and (height & (height - 1)) == 0, "Invalid texture dimensions")
    require(mip_count == max(width, height).bit_length(), "DDS is missing mip levels")
    block_size = 8 if fourcc == b"DXT1" else 16
    expected_size = sum(
        math.ceil(max(1, width >> mip) / 4) * math.ceil(max(1, height >> mip) / 4) * block_size
        for mip in range(mip_count)
    )
    require(len(data) == 128 + expected_size, "DDS byte count does not match the mip chain")
    return {"size": [width, height], "mips": mip_count, "sha256": hashlib.sha256(data).hexdigest()}


def bounds(vertices):
    axes = tuple(zip(*(vertex[:3] for vertex in vertices)))
    lower, upper = [min(axis) for axis in axes], [max(axis) for axis in axes]
    sizes = [high - low for low, high in zip(lower, upper, strict=True)]
    centers = [(low + high) / 2 for low, high in zip(lower, upper, strict=True)]
    return (*sizes, *centers, math.hypot(*sizes) / 2)


def encode_pose(pose_name, parts):
    group = "windsbay"
    names = [group, pose_name]
    textures, slots, objects, faces, vertices = [], [], [], [], []
    for slot, (material, part_vertices, part_faces) in enumerate(parts):
        names.extend((material, f"{material}_basecolor.dds"))
        start = sum(len(name) + 1 for name in names[:-2])
        textures.append(start + len(material) + 1)
        slots.append(struct.pack("<2i4f8i", 0, start, 1.0, 0.0, 1.0, 0.0,
                                 1, 0, 0, 0, slot, -1, -1, -1))
        objects.append(struct.pack("<3i4f19i", 0, start, 1, *bounds(part_vertices)[3:],
                                   0, len(part_faces), len(faces), len(part_vertices), len(vertices),
                                   slot, *([0] * 13)))
        faces.extend(part_faces)
        vertices.extend(part_vertices)
    strings = b"\0".join(name.encode("ascii") for name in names) + b"\0"
    offsets = []
    offset = 0
    for name in names:
        offsets.append(offset)
        offset += len(name) + 1
    header = struct.pack("<11i7f", 825110581, 0, len(strings), len(names), len(parts), len(parts), 0, 0,
                         len(parts), len(faces), 1, *bounds(vertices))
    payload = b"".join(struct.pack("<6fI2f", *vertex) for vertex in vertices)
    gm = (header + strings + struct.pack(f"<{len(offsets)}i", *offsets) +
          struct.pack(f"<{len(textures)}i", *textures) + b"".join(slots) + b"".join(objects))
    gm += b"".join(struct.pack("<3H", *face) for face in faces)
    return gm + struct.pack("<2i", 0, len(payload)) + payload, len(vertices), len(faces)


def build_character(inputs, textures, output):
    require(not output.exists(), "Choose a new output directory")
    poses, material_info, material_paths = {}, {}, {}
    for path in inputs:
        name = path.stem
        require(re.fullmatch(r"[a-z][a-z0-9_]{0,40}", name) is not None and name not in poses, "Invalid pose name")
        document, data, source_hash = read_glb(path)
        parts = []
        for primitive in static_primitives(document):
            material = lookup(document["materials"], primitive["material"])["name"]
            require(re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,40}", material) is not None, "Invalid material name")
            if material not in material_info:
                maps = {}
                for kind, fourcc in (("basecolor", b"DXT1"), ("normal", b"DXT5"), ("orm", b"DXT1")):
                    dds = textures / f"{material}_{kind}.dds"
                    maps[kind] = inspect_dds(dds, fourcc)
                    material_paths[dds.name] = dds
                material_info[material] = maps
            material_color(document, primitive)
            vertices, faces = decode_primitive(document, data, primitive, 0xFFFFFFFF)
            parts.append((material, vertices, faces))
        require(0 < len(parts) <= 16, "Character requires 1–16 material primitives")
        require(len({material for material, _, _ in parts}) == len(parts), "Merge duplicate material primitives")
        gm, vertex_count, triangle_count = encode_pose(name, parts)
        poses[name] = (gm, {"sourceSHA256": source_hash, "meshSHA256": hashlib.sha256(gm).hexdigest(),
                            "vertexCount": vertex_count, "triangleCount": triangle_count,
                            "materialCount": len(parts)})
    output.mkdir()
    mesh_dir = output / "models"
    map_dir = output / "textures"
    mesh_dir.mkdir()
    map_dir.mkdir()
    for name, (gm, _) in poses.items():
        (mesh_dir / f"wb_charles_{name}.gm").write_bytes(gm)
    for filename, path in material_paths.items():
        shutil.copyfile(path, map_dir / filename)
    manifest = {"schemaVersion": 1, "poses": {name: info for name, (_, info) in poses.items()},
                "materials": material_info}
    (output / "character-manifest.json").write_bytes((json.dumps(manifest, indent=2) + "\n").encode())
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--textures", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("poses", nargs="+", type=Path)
    args = parser.parse_args()
    try:
        result = build_character(args.poses, args.textures, args.output)
    except (OSError, ValueError, KeyError, TypeError, struct.error) as error:
        parser.exit(2, f"Character import failed: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
