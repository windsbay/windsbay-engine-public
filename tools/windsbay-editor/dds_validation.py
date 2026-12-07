"""Validate the DDS payload used by the WindsBay D3D11 renderer before import."""

import struct
from project_model import ProjectError, require_plain

MAX_DDS_BYTES = 64 * 1024 * 1024


def dds_info(data):
    # WB-RM-1802: mirror GameGeometry::LoadTexture, including the authored BC mip chain.
    if len(data) < 128 or len(data) > MAX_DDS_BYTES:
        raise ProjectError("Размер файла DDS вне допустимого диапазона.")
    h = struct.unpack_from("<32I", data)
    if h[0] != 0x20534444 or h[1] != 124 or h[19] != 32:
        raise ProjectError("Некорректный заголовок DDS.")
    width, height = h[4], h[3]
    if not (1 <= width <= 8192 and 1 <= height <= 8192) or h[28] & 0x200200:
        raise ProjectError("DDS должен содержать одну двухмерную текстуру до 8192×8192.")
    block = 0
    if h[20] & 4:
        cc = data[84:88]
        if cc not in (b"DXT1", b"DXT3", b"DXT5") or width % 4 or height % 4:
            raise ProjectError("Неподдерживаемый тип или размер сжатой DDS.")
        block = 8 if cc == b"DXT1" else 16
        format_name = {b"DXT1": "BC1", b"DXT3": "BC2", b"DXT5": "BC3"}[cc]
    elif h[20] & 64 and h[22:26] == (32, 0xFF0000, 0x00FF00, 0x0000FF) and h[26] in (0, 0xFF000000):
        format_name = "BGRA8" if h[26] else "BGRX8"
    else:
        raise ProjectError("Неподдерживаемый пиксельный формат DDS.")
    count = max(1, h[7]) if block and h[2] & 0x20000 else 1
    if count > max(width, height).bit_length():
        raise ProjectError("Некорректное количество mip-уровней DDS.")
    expected = 0
    for level in range(count):
        w, rows = max(1, width >> level), max(1, height >> level)
        expected += ((w + 3) // 4) * ((rows + 3) // 4) * block if block else w * rows * 4
    if len(data) < 128 + expected:
        raise ProjectError("Файл DDS усечён: не хватает пикселей или mip-уровней.")
    return {"width": width, "height": height, "format": format_name, "mips": count}


def dds_file_info(path):
    require_plain(path)
    with path.open("rb") as stream:
        return dds_info(stream.read(MAX_DDS_BYTES + 1))
