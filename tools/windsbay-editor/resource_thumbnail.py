"""Small decoded previews of the BC1/BC3 color channels used by WindsBay."""

import struct

from project_model import ProjectError, require_plain


def rgb565(value):
    return ((value >> 11) * 255 // 31, ((value >> 5) & 63) * 255 // 63, (value & 31) * 255 // 31)


def mix(first, second, n, denominator):
    return tuple((n * a + (denominator - n) * b) // denominator for a, b in zip(first, second))


def dds_ppm(path, size=120):
    require_plain(path)
    if path.stat().st_size > 32 * 1024 * 1024:
        raise ProjectError('DDS слишком велик для панели предпросмотра')
    data = path.read_bytes()
    if len(data) < 128 or data[:4] != b'DDS ' or struct.unpack_from('<I', data, 4)[0] != 124:
        raise ProjectError('Некорректный заголовок DDS')
    height, width = struct.unpack_from('<II', data, 12)
    fourcc = data[84:88]
    if not width or not height or fourcc not in (b'DXT1', b'DXT5'):
        raise ProjectError('Предпросмотр DDS поддерживает BC1 и BC3')
    blocks_x = (width + 3) // 4
    stride = 8 if fourcc == b'DXT1' else 16
    if len(data) < 128 + blocks_x * ((height + 3) // 4) * stride:
        raise ProjectError('Усечённый уровень DDS')
    out_width = max(1, round(width * min(1.0, size / max(width, height))))
    out_height = max(1, round(height * min(1.0, size / max(width, height))))
    pixels = bytearray()
    for row in range(out_height):
        y = row * height // out_height
        for column in range(out_width):
            x = column * width // out_width
            offset = 128 + (y // 4 * blocks_x + x // 4) * stride
            position = (y % 4) * 4 + x % 4
            a, b, indices = struct.unpack_from('<HHI', data, offset + stride - 8)
            first, second = rgb565(a), rgb565(b)
            if a > b or stride == 16:
                colors = first, second, mix(first, second, 2, 3), mix(first, second, 1, 3)
            else:
                colors = first, second, mix(first, second, 1, 2), (36, 44, 54)
            pixels.extend(colors[(indices >> (2 * position)) & 3])
    return f'P6\n{out_width} {out_height}\n255\n'.encode() + pixels


def display_color(color):
    def srgb(value):
        value = min(1.0, max(0.0, value))
        return value * 12.92 if value < .0031308 else 1.055 * value ** (1 / 2.4) - .055

    return '#' + ''.join(f'{round(srgb(channel) * 255):02x}' for channel in color[:3])
