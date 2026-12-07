"""Transfer opaque glTF base color into WindsBay's native DDS material profiles."""

import importlib.util
import json
from pathlib import Path, PureWindowsPath
import re
import struct
import subprocess
import tempfile

from clip_import import publish_files
from clip_preview import lookup, read_gltf, sequence
from material_profiles import resolution
from project_model import ProjectError, json_bytes, require_plain
from resource_index import descriptor
from scene_bindings import binding_path


TOOLS = Path(__file__).with_name("godot_material_tools")
HIGH = 256
LOW = 64
EFFECT_TEMPLATE = """technique TECHNIQUE_NAME
{
    pass Albedo
    {
        ZEnable = true;
        ZWriteEnable = true;
        CullMode = none;
        Lighting = false;
        FogEnable = false;
        AlphaBlendEnable = false;
        AlphaTestEnable = false;
        ColorOp[0] = SelectArg1;
        ColorArg1[0] = texture;
        ColorOp[1] = disable;
    }
}
"""


def encoder():
    here = Path(__file__).resolve().parent
    for folder in (here / "asset-import", here.parent / "windsbay-asset-import"):
        path = folder / "bake_materials.py"
        if path.is_file():
            spec = importlib.util.spec_from_file_location("windsbay_bc1_encoder", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    raise ProjectError("В этой сборке отсутствует кодировщик DDS.")


def base_color(document, payload, index):
    material = lookup(document.get("materials", []), index)
    if material.get("alphaMode", "OPAQUE") != "OPAQUE":
        raise ProjectError("Импорт поддерживает только непрозрачный материал GLB.")
    pbr = material.get("pbrMetallicRoughness", {})
    factor = sequence(pbr.get("baseColorFactor", [1, 1, 1, 1]), 4)
    if factor[3] != 1 or any(not 0 <= channel <= 1 for channel in factor):
        raise ProjectError("Некорректный базовый цвет материала GLB.")

    color_texture = pbr.get("baseColorTexture")
    if color_texture is None:
        return factor[:3], None
    if color_texture.get("texCoord", 0) != 0 or color_texture.get("extensions"):
        raise ProjectError("Текстура WindsBay требует UV0 без преобразований glTF.")
    texture = lookup(document.get("textures", []), color_texture.get("index"))
    image = lookup(document.get("images", []), texture.get("source"))
    if image.get("mimeType") != "image/png" or "uri" in image:
        raise ProjectError("Для импорта нужен встроенный PNG базового цвета.")
    view = lookup(document.get("bufferViews", []), image.get("bufferView"))
    buffer = lookup(document.get("buffers", []), view.get("buffer"))
    start, size, limit = view.get("byteOffset", 0), view.get("byteLength"), buffer.get("byteLength")
    if ("uri" in buffer or payload is None or any(type(value) is not int for value in (start, size, limit))
            or not 0 <= start < start + size <= limit <= len(payload) or not 24 <= size <= 32 * 1024 * 1024):
        raise ProjectError("Некорректное смещение PNG в GLB.")
    png = payload[start:start + size]
    if png[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR":
        raise ProjectError("Некорректный заголовок PNG в GLB.")
    if not all(1 <= edge <= 2048 for edge in struct.unpack_from(">II", png, 16)):
        raise ProjectError("PNG базового цвета должен быть не больше 2048 × 2048.")
    return factor[:3], png


def decode_png(godot, stage, png):
    require_plain(godot)
    source, output = stage / "base.png", stage / "base.rgb"
    source.write_bytes(png)
    (stage / "project.godot").write_text("config_version=5\n", encoding="ascii")
    try:
        result = subprocess.run(
            [str(godot), "--headless", "--path", str(stage), "--script",
             str(TOOLS / "decode_base_color.gd"), "--", str(source), str(output)],
            capture_output=True, encoding="utf-8", errors="replace", timeout=40,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ProjectError(f"Ошибка запуска декодера Godot: {error}") from error
    if result.returncode:
        raise ProjectError(f"Godot не декодировал базовую текстуру: {result.stderr.strip()}")
    if not output.is_file():
        raise ProjectError("Godot не сохранил декодированную текстуру.")
    pixel_bytes = output.read_bytes()
    if len(pixel_bytes) != HIGH * HIGH * 3:
        raise ProjectError("Неверный размер декодированной текстуры Godot.")
    return pixel_bytes


def import_glb_material(project, source, asset_id, material_index, godot=None):
    """Create one new material and its two DDS files; leave the scene untouched."""
    project.require_editable()
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,40}", asset_id) or PureWindowsPath(asset_id).is_reserved():
        raise ProjectError("Некорректный идентификатор материала WindsBay.")
    source = Path(source).absolute()
    if source.suffix.lower() != ".glb":
        raise ProjectError("Укажи GLB 2.0 с базовым цветом материала.")
    try:
        document, payload = read_gltf(source, binary=True)
        factor, png = base_color(document, payload, material_index)
    except (AttributeError, KeyError, TypeError, json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ProjectError("Некорректное описание материала в GLB.") from error
    if png is not None and godot is None:
        raise ProjectError("Укажи путь к Godot для декодирования PNG.")
    technique = f"WBMat_{asset_id}"
    effect = f"resource/techniques/wbmat_{asset_id}.fx"
    material_path = binding_path("material", asset_id)
    profiles = {quality: f"resource/textures/{asset_id}_{quality}.dds" for quality in ("low", "high")}
    material = dict(schemaVersion=1, id=asset_id, technique=technique, resource=effect, diffuse=profiles)
    bc1 = encoder()
    with tempfile.TemporaryDirectory(prefix=".windsbay-material-", dir=project.root) as temporary:
        stage = Path(temporary)
        if png is None:
            pixels = [factor] * (HIGH * HIGH)
        else:
            raw = decode_png(Path(godot).absolute(), stage, png)
            linear = [bc1.decode_srgb(byte / 255) for byte in range(256)]
            r, g, b = factor
            pixels = [(linear[raw[i]] * r, linear[raw[i + 1]] * g, linear[raw[i + 2]] * b)
                      for i in range(0, len(raw), 3)]
        lower = pixels
        size = HIGH
        while size > LOW:
            lower = bc1.reduce_level(lower, size, normal=False)
            size //= 2
        pending = {}
        for quality, values, edge in (("low", lower, LOW), ("high", pixels, HIGH)):
            relative = profiles[quality]
            output = stage / relative
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(bc1.dds_bytes(values, edge, "basecolor")[0])
            pending[relative] = output
        resolution(stage, profiles)
        output = stage / Path(effect).name
        output.write_text(EFFECT_TEMPLATE.replace("TECHNIQUE_NAME", technique), encoding="ascii")
        pending[effect] = output
        output = stage / Path(material_path).name
        output.write_bytes(json_bytes(material))
        descriptor(output, "material")
        pending[material_path] = output
        publish_files(project, pending)
    project.resources = tuple(sorted(set(project.resources).union(pending)))
    return {"material": asset_id, "descriptor": material_path, "diffuse": profiles, "resource": effect,
            "textured": png is not None, "dimensions": {"low": LOW, "high": HIGH}}
