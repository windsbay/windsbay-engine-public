"""Import a static, opaque glTF 2.0 mesh into the Windows preview runtime."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import struct


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def read_glb(source):
    require(28 <= source.stat().st_size <= 16 * 1024 * 1024, "GLB size is outside the preview limit")
    data = source.read_bytes()
    magic, version, length = struct.unpack_from("<4sII", data)
    require((magic, version, length) == (b"glTF", 2, len(data)), "Invalid GLB header")
    offset = 12
    chunks = []
    for kind in (b"JSON", b"BIN\0"):
        require(offset + 8 <= length, "Missing GLB chunk")
        count, chunk_kind = struct.unpack_from("<I4s", data, offset)
        offset += 8
        require(chunk_kind == kind and count % 4 == 0 and offset + count <= length, "Invalid GLB chunk")
        chunks.append(data[offset:offset + count])
        offset += count
    require(offset == length, "Only JSON and BIN chunks are supported")
    document = json.loads(chunks[0].decode("utf-8"))
    require(document["asset"]["version"] == "2.0" and not document.get("extensionsRequired"),
            "Expected core glTF 2.0")
    buffer, = document["buffers"]
    require("uri" not in buffer and type(buffer["byteLength"]) is int and
            0 <= len(chunks[1]) - buffer["byteLength"] <= 3, "Expected one embedded data buffer")
    return document, chunks[1][:buffer["byteLength"]], hashlib.sha256(data).hexdigest()


def integer(record, key, default=None):
    value = record.get(key, default)
    require(type(value) is int and value >= 0, f"Invalid {key}")
    return value


def lookup(sequence, index):
    require(type(index) is int and 0 <= index < len(sequence), "Invalid glTF array index")
    return sequence[index]


def accessor(document, data, index, shape, formats):
    record = lookup(document["accessors"], index)
    require(record["type"] == shape and not record.get("normalized") and "sparse" not in record,
            f"Unsupported {shape} accessor")
    component = formats.get(record["componentType"])
    require(component is not None, f"Unsupported component type for {shape}")
    count = integer(record, "count")
    require(0 < count <= 65535 * 3, "Accessor element count exceeds the preview limit")
    view = lookup(document["bufferViews"], record["bufferView"])
    require(integer(view, "buffer") == 0, "Invalid mesh buffer reference")
    components = {"SCALAR": 1, "VEC2": 2, "VEC3": 3}[shape]
    decoder = struct.Struct("<" + component * components)
    stride = integer(view, "byteStride", decoder.size)
    start = integer(view, "byteOffset", 0)
    length = integer(view, "byteLength")
    relative = integer(record, "byteOffset", 0)
    require(decoder.size <= stride <= 252 and start + length <= len(data) and
            relative + (count - 1) * stride + decoder.size <= length, "Accessor goes outside its buffer view")
    return [decoder.unpack_from(data, start + relative + item * stride) for item in range(count)]


def linear_to_srgb(value):
    return value * 12.92 if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055


def material_color(document, primitive):
    material = lookup(document["materials"], primitive["material"]) if "material" in primitive else {}
    properties = material.get("pbrMetallicRoughness", {})
    require(material.get("alphaMode", "OPAQUE") == "OPAQUE" and
            not any(key.endswith("Texture") for key in (*properties, *material)),
            "Preview accepts an opaque base color factor")
    color = properties.get("baseColorFactor", [1, 1, 1, 1])
    require(len(color) == 4 and all(type(value) in (int, float) and 0 <= value <= 1 for value in color)
            and color[3] == 1, "Invalid opaque color factor")
    red, green, blue = (round(linear_to_srgb(value) * 255) for value in color[:3])
    return 0xFF000000 | red << 16 | green << 8 | blue


def static_primitives(document):
    require(not any(document.get(key) for key in ("animations", "skins")),
            "Skinned meshes and animations belong to a later format revision")
    scene = lookup(document["scenes"], document.get("scene", 0))
    node_index, = scene["nodes"]
    node = lookup(document["nodes"], node_index)
    identities = {"translation": [0, 0, 0], "rotation": [0, 0, 0, 1], "scale": [1, 1, 1]}
    require(not any(key in node for key in ("matrix", "children", "skin", "weights")) and
            all(node.get(key, identity) == identity for key, identity in identities.items()),
            "Apply transforms in the authoring tool and export a single mesh")
    mesh = lookup(document["meshes"], node["mesh"])
    return mesh["primitives"]


def triangle_has_area(a, b, c):
    ux, uy, uz = (q - p for p, q in zip(a, b))
    vx, vy, vz = (q - p for p, q in zip(a, c))
    return any((uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx))


def decode_primitive(document, data, primitive, color):
    require(primitive.get("mode", 4) == 4 and not primitive.get("targets"), "Expected static triangles")
    attributes = primitive["attributes"]
    require(set(attributes) == {"POSITION", "NORMAL", "TEXCOORD_0"}, "Expected position, normal, and UV0")
    positions = accessor(document, data, attributes["POSITION"], "VEC3", {5126: "f"})
    normals = accessor(document, data, attributes["NORMAL"], "VEC3", {5126: "f"})
    uvs = accessor(document, data, attributes["TEXCOORD_0"], "VEC2", {5126: "f"})
    count = len(positions)
    require(len(normals) == len(uvs) == count <= 65535, "Invalid vertex attribute count")
    require(all(math.isfinite(value) for rows in (positions, normals, uvs) for row in rows for value in row),
            "Vertex attribute contains a nonfinite value")
    require(all(abs(value) <= 10000 for point in positions for value in point), "Coordinates exceed 10 km")
    require(all(math.isclose(math.hypot(*row), 1.0, abs_tol=0.001) for row in normals), "Invalid unit normal")
    indices = ([row[0] for row in accessor(document, data, primitive["indices"], "SCALAR",
                                         {5121: "B", 5123: "H", 5125: "I"})]
               if "indices" in primitive else list(range(count)))
    require(len(indices) % 3 == 0 and all(index < count for index in indices), "Invalid triangle indices")
    triangle_indices = list(zip(indices[::3], indices[1::3], indices[2::3], strict=True))
    # Do not silently publish an entirely invisible model. Preserve mixed
    # meshes exactly (including harmless zero-area faces), with no size cutoff.
    require(any(triangle_has_area(positions[a], positions[b], positions[c])
                for a, b, c in triangle_indices), "No non-degenerate triangles; check collapsed faces in the source mesh")
    vertices = [(-x, y, z, -nx, ny, nz, color, *uv)
                for (x, y, z), (nx, ny, nz), uv in zip(positions, normals, uvs, strict=True)]
    triangles = [(a, c, b) for a, b, c in triangle_indices]
    return vertices, triangles


def preview_mesh(document, data):
    primitive, = static_primitives(document)
    return decode_primitive(document, data, primitive, material_color(document, primitive))


def encode_gm(name, vertices, triangles):
    group, model, material = (b"windsbay", name.encode("ascii"), b"diffuse")
    strings = b"\0".join((group, model, material)) + b"\0"
    offsets = (0, len(group) + 1, len(group) + len(model) + 2)
    axes = tuple(zip(*(vertex[:3] for vertex in vertices)))
    lower, upper = [min(axis) for axis in axes], [max(axis) for axis in axes]
    size = [maximum - minimum for minimum, maximum in zip(lower, upper, strict=True)]
    center = [(minimum + maximum) / 2 for minimum, maximum in zip(lower, upper, strict=True)]
    bounds = (*size, *center, math.hypot(*size) / 2)
    header = struct.pack("<11i7f", 825110581, 0, len(strings), len(offsets), 0, 1, 0, 0, 1,
                         len(triangles), 1, *bounds)
    slot = struct.pack("<2i4f8i", offsets[0], offsets[2], 1.0, 0.0, 1.0, 0.0, *([0] * 4), *([-1] * 4))
    obj = struct.pack("<3i4f19i", offsets[0], offsets[1], 1, *bounds[3:], 0, len(triangles), 0,
                      len(vertices), 0, 0, *([0] * 13))
    faces = b"".join(struct.pack("<3H", *triangle) for triangle in triangles)
    payload = b"".join(struct.pack("<6fI2f", *vertex) for vertex in vertices)
    gm = header + strings + struct.pack("<3i", *offsets) + slot + obj + faces
    return gm + struct.pack("<2i", 0, len(payload)) + payload, [lower, upper]


def import_mesh(source, out, asset_id):
    require(re.fullmatch(r"[a-z][a-z0-9_]{0,47}", asset_id) is not None, "Invalid stable asset identifier")
    require(not out.exists(), "Choose a new output directory")
    document, data, source_hash = read_glb(source)
    vertices, triangles = preview_mesh(document, data)
    gm, bounds = encode_gm(asset_id, vertices, triangles)
    manifest = {
        "schemaVersion": 1,
        "assetId": asset_id,
        "sourceSHA256": source_hash,
        "meshSHA256": hashlib.sha256(gm).hexdigest(),
        "vertexCount": len(vertices),
        "triangleCount": len(triangles),
        "boundsMeters": bounds,
    }
    out.mkdir()
    (out / f"{asset_id}.gm").write_bytes(gm)
    (out / "import-manifest.json").write_bytes((json.dumps(manifest, indent=2) + "\n").encode("utf-8"))
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--asset-id", required=True)
    args = parser.parse_args()
    try:
        result = import_mesh(args.source, args.output, args.asset_id)
    except (OSError, ValueError, KeyError, TypeError, struct.error) as error:
        parser.exit(2, f"GLB import failed: {error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
