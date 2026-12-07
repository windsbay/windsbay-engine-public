"""Bake procedural texture recipes into linear/sRGB PNG masters and DX9 DDS copies."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import zlib


MAPS = {"basecolor": ("sRGB", b"DXT1"), "normal": ("linear", b"DXT5"),
        "orm": ("linear", b"DXT1")}


def decode_srgb(value):
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def encode_srgb(value):
    return 12.92 * value if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055


def clamp(value):
    return max(0.0, min(1.0, value))


def unit(x, y, z):
    length = math.hypot(x, y, z)
    return (x / length, y / length, z / length)


def height_signal(u, v, pattern, seed):
    a = math.tau * u
    b = math.tau * v
    if pattern == "woven":
        return (0.32 * math.sin(13 * a + seed) * math.cos(13 * b)
                + 0.26 * math.cos(29 * a) + 0.18 * math.cos(31 * b + seed)
                + 0.17 * math.sin(3 * a + 2 * b))
    if pattern == "strand":
        return (0.44 * math.sin(18 * a + 0.45 * math.sin(3 * b + seed))
                + 0.18 * math.sin(34 * a + 3 * b) + 0.15 * math.cos(3 * b + seed))
    if pattern == "grain":
        return (0.37 * math.cos(16 * a + 19 * b + seed) * math.sin(13 * a - 11 * b)
                + 0.23 * math.cos(8 * a + 2 * b) + 0.17 * math.sin(5 * b - a + seed))
    return (0.20 * math.cos(6 * a + 4 * b + seed) + 0.24 * math.sin(11 * a - 7 * b)
            + 0.11 * math.sin(23 * a + 17 * b + seed))


def bake(recipe, size):
    albedo = tuple(decode_srgb(int(recipe["color"][i:i + 2], 16) / 255) for i in (0, 2, 4))
    height = [height_signal((x + 0.5) / size, (y + 0.5) / size, recipe["pattern"], recipe["seed"])
              for y in range(size) for x in range(size)]
    maps = {name: [] for name in MAPS}
    for y in range(size):
        for x in range(size):
            point = y * size + x
            signal = height[point]
            xn = height[y * size + (x + 1) % size] - height[y * size + (x - 1) % size]
            yn = height[((y + 1) % size) * size + x] - height[((y - 1) % size) * size + x]
            relief = recipe["relief"] * size / 128
            # Rows increase downwards. A positive row derivative gives positive tangent Y.
            maps["normal"].append(unit(-xn * relief, yn * relief, 1.0))
            maps["basecolor"].append(tuple(clamp(channel * (1 + signal * recipe["variation"]))
                                           for channel in albedo))
            maps["orm"].append((clamp(recipe["occlusion"] + 0.06 * signal),
                                clamp(recipe["roughness"] + 0.08 * signal), recipe["metallic"]))
    return maps


def reduce_level(values, size, normal):
    smaller = []
    for y in range(0, size, 2):
        for x in range(0, size, 2):
            start = y * size + x
            pixels = (values[start], values[start + 1], values[start + size], values[start + size + 1])
            rgb = tuple(sum(channel) / 4 for channel in zip(*pixels))
            smaller.append(unit(*rgb) if normal else rgb)
    return smaller


def byte_level(values, name):
    if name == "basecolor":
        return [tuple(round(255 * clamp(encode_srgb(channel))) for channel in pixel) for pixel in values]
    if name == "normal":
        return [tuple(round(255 * (channel * 0.5 + 0.5)) for channel in pixel) for pixel in values]
    return [tuple(round(255 * clamp(channel)) for channel in pixel) for pixel in values]


def png_chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def png_bytes(values, size, name):
    flat = bytes(channel for pixel in values for channel in pixel)
    rows = b"".join(b"\0" + flat[y * size * 3:(y + 1) * size * 3] for y in range(size))
    colorspace = (png_chunk(b"sRGB", b"\0") if name == "basecolor"
                  else png_chunk(b"gAMA", struct.pack(">I", 100000)))
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + colorspace + png_chunk(b"IDAT", zlib.compress(rows, 9)) + png_chunk(b"IEND", b""))


def rgb565(pixel):
    r, g, b = pixel
    return (round(r * 31 / 255) << 11) | (round(g * 63 / 255) << 5) | round(b * 31 / 255)


def rgb888(code):
    r, g, b = (code >> 11) & 31, (code >> 5) & 63, code & 31
    return ((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2))


def encode_block(pixels):
    keys = [rgb565(pixel) for pixel in pixels]
    lo, hi = min(keys), max(keys)
    if lo == hi:
        # Use the opaque four-color mode even for a constant RGB565 block.
        return struct.pack("<HHI", hi or 1, max(0, hi - 1), 0 if hi else 0x55555555)
    c0, c1 = rgb888(hi), rgb888(lo)
    palette = (c0, c1, tuple((2 * a + b) // 3 for a, b in zip(c0, c1)),
               tuple((a + 2 * b) // 3 for a, b in zip(c0, c1)))
    indices = 0
    for index, (r, g, b) in enumerate(pixels):
        distances = [(r - pr) ** 2 + (g - pg) ** 2 + (b - pb) ** 2 for pr, pg, pb in palette]
        indices |= distances.index(min(distances)) << (2 * index)
    return struct.pack("<HHI", hi, lo, indices)


def dds_bytes(values, size, name):
    _, tag = MAPS[name]
    opaque_alpha = b"\xff\x00\x00\x00\x00\x00\x00\x00" if tag == b"DXT5" else b""
    levels, mip_sizes = [], []
    edge = size
    while True:
        pixels = byte_level(values, name)
        blocks = bytearray()
        for y in range(0, edge, 4):
            for x in range(0, edge, 4):
                block = [pixels[min(y + dy, edge - 1) * edge + min(x + dx, edge - 1)]
                         for dy in range(4) for dx in range(4)]
                blocks.extend(opaque_alpha)
                blocks.extend(encode_block(block))
        levels.append(bytes(blocks))
        mip_sizes.append(len(blocks))
        if edge == 1:
            break
        values = reduce_level(values, edge, name == "normal")
        edge //= 2
    flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x20000 | 0x80000
    pixel_format = (32, 4, int.from_bytes(tag, "little"), 0, 0, 0, 0, 0)
    caps = 0x1000 | 0x8 | 0x400000
    header = struct.pack("<31I", 124, flags, size, size, mip_sizes[0], 0, len(levels),
                         *([0] * 11), *pixel_format, caps, 0, 0, 0, 0)
    return b"DDS " + header + b"".join(levels), mip_sizes


def load_recipes(path):
    document = json.loads(path.read_text(encoding="utf-8-sig"))
    if document["schemaVersion"] != 1:
        raise ValueError("Unsupported material recipe schema.")
    materials = document["materials"]
    for name, recipe in materials.items():
        if (not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,48}", name)
                or not re.fullmatch(r"[0-9A-Fa-f]{6}", recipe["color"])
                or recipe["pattern"] not in {"woven", "strand", "grain", "smooth"}
                or not all(isinstance(recipe[key], (int, float)) and 0 <= recipe[key] <= 1
                           for key in ("roughness", "metallic", "occlusion", "relief", "variation"))
                or not isinstance(recipe["seed"], int)):
            raise ValueError(f"Invalid material recipe: {name}")
    return materials


def write_map(output, relative, data):
    path = output / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {"path": relative.as_posix(), "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recipe", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--size", type=int, default=128, choices=(32, 64, 128, 256, 512))
    parser.add_argument("--material", action="append", help="Limit bake to one of the recipe IDs. Repeat as needed.")
    options = parser.parse_args()
    materials = load_recipes(options.recipe)
    names = sorted(set(options.material or materials))
    if any(name not in materials for name in names):
        parser.error("--material must be a material ID from the recipe")
    manifest = {"schemaVersion": 1, "size": options.size,
                "recipeSHA256": hashlib.sha256(options.recipe.read_bytes()).hexdigest(),
                "uv": {"set": 0, "origin": "upper-left", "transform": "identity"},
                "ormChannels": ["occlusion", "roughness", "metallic"], "materials": {}}
    for name in names:
        maps = {}
        for purpose, values in bake(materials[name], options.size).items():
            stem = f"{name}_{purpose}"
            png = png_bytes(byte_level(values, purpose), options.size, purpose)
            dds, mips = dds_bytes(values, options.size, purpose)
            color_space, tag = MAPS[purpose]
            maps[purpose] = {"png": write_map(options.output, Path("png") / f"{stem}.png", png),
                             "dds": write_map(options.output, Path("dds") / f"{stem}.dds", dds),
                             "colorSpace": color_space, "fourCC": tag.decode("ascii"), "mipBytes": mips}
        manifest["materials"][name] = maps
    (options.output / "material-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n",
                                                           encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
