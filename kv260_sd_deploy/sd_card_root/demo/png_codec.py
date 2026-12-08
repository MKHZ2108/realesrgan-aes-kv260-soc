"""Zero-dependency PNG codec, 2x Catmull-Rom Bicubic reference upscaler, and side-by-side composer.

Works purely with Python 3 standard library (`zlib`, `struct`, `os`) so it runs
out-of-the-box on PetaLinux `kria-image-full-cmdline` without Pillow/OpenCV/NumPy.
If `PIL` is installed (and `KV260_FORCE_STDLIB` is not `"1"`), Pillow may be
used transparently, while keeping identical RGB uint8 HWC byte layout.
"""

from __future__ import annotations

import os
import struct
import zlib
from typing import Tuple

try:
    if os.environ.get("KV260_FORCE_STDLIB") == "1":
        raise ImportError("forced stdlib")
    from PIL import Image as _PILImage  # type: ignore
    _HAS_PIL = True
except Exception:
    _PILImage = None
    _HAS_PIL = False

_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _unfilter_scanlines(
    raw: bytes, width: int, height: int, bpp: int, stride: int
) -> bytearray:
    out = bytearray(height * stride)
    prev = bytearray(stride)
    pos = 0
    for y in range(height):
        ftype = raw[pos]
        pos += 1
        row_in = raw[pos : pos + stride]
        pos += stride
        cur = bytearray(stride)
        if ftype == 0:
            cur[:] = row_in
        elif ftype == 1:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (row_in[i] + left) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                cur[i] = (row_in[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (row_in[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                left = cur[i - bpp] if i >= bpp else 0
                up = prev[i]
                up_left = prev[i - bpp] if i >= bpp else 0
                cur[i] = (row_in[i] + _paeth(left, up, up_left)) & 0xFF
        else:
            raise ValueError(f"Unsupported PNG filter type {ftype}")
        out[y * stride : (y + 1) * stride] = cur
        prev = cur
    return out


def _decode_png_stdlib(data: bytes) -> Tuple[bytes, int, int]:
    if data[:8] != _PNG_SIG:
        raise ValueError("Not a valid PNG signature")
    pos = 8
    width = height = bit_depth = color_type = interlace = 0
    palette = b""
    idat_parts = []
    while pos + 8 <= len(data):
        length = struct.unpack_from(">I", data, pos)[0]
        ctype = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, comp, filt, interlace = struct.unpack(
                ">IIBBBBB", chunk
            )
            if comp != 0 or filt != 0:
                raise ValueError("Unsupported PNG compression/filter method")
        elif ctype == b"PLTE":
            palette = chunk
        elif ctype == b"IDAT":
            idat_parts.append(chunk)
        elif ctype == b"IEND":
            break

    if width <= 0 or height <= 0:
        raise ValueError("Missing IHDR in PNG")
    if interlace != 0:
        raise ValueError("Interlaced PNG is not supported in pure-stdlib decoder")

    channels_map = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    if color_type not in channels_map:
        raise ValueError(f"Unsupported PNG color_type={color_type}")
    ch = channels_map[color_type]
    bits_per_pixel = ch * bit_depth
    bpp_bytes = max(1, (bits_per_pixel + 7) >> 3)
    stride = (width * bits_per_pixel + 7) >> 3

    raw = zlib.decompress(b"".join(idat_parts))
    pixels = _unfilter_scanlines(raw, width, height, bpp_bytes, stride)

    rgb = bytearray(width * height * 3)
    if color_type == 2 and bit_depth == 8:
        return bytes(pixels), width, height
    elif color_type == 6 and bit_depth == 8:
        di = 0
        for si in range(0, len(pixels), 4):
            rgb[di] = pixels[si]
            rgb[di + 1] = pixels[si + 1]
            rgb[di + 2] = pixels[si + 2]
            di += 3
        return bytes(rgb), width, height
    elif color_type == 0 and bit_depth == 8:
        di = 0
        for v in pixels:
            rgb[di] = rgb[di + 1] = rgb[di + 2] = v
            di += 3
        return bytes(rgb), width, height
    elif color_type == 4 and bit_depth == 8:
        di = 0
        for si in range(0, len(pixels), 2):
            v = pixels[si]
            rgb[di] = rgb[di + 1] = rgb[di + 2] = v
            di += 3
        return bytes(rgb), width, height
    elif color_type == 3 and bit_depth in (1, 2, 4, 8):
        if not palette:
            raise ValueError("Indexed PNG missing PLTE")
        mask = (1 << bit_depth) - 1
        di = 0
        for y in range(height):
            row_off = y * stride
            for x in range(width):
                bit_pos = x * bit_depth
                byte_val = pixels[row_off + (bit_pos >> 3)]
                shift = 8 - bit_depth - (bit_pos & 7)
                idx = (byte_val >> shift) & mask
                p_off = idx * 3
                rgb[di] = palette[p_off]
                rgb[di + 1] = palette[p_off + 1]
                rgb[di + 2] = palette[p_off + 2]
                di += 3
        return bytes(rgb), width, height
    elif bit_depth == 16 and color_type in (0, 2, 4, 6):
        di = 0
        step = ch * 2
        for si in range(0, len(pixels), step):
            if color_type in (0, 4):
                v = pixels[si]
                rgb[di] = rgb[di + 1] = rgb[di + 2] = v
            else:
                rgb[di] = pixels[si]
                rgb[di + 1] = pixels[si + 2]
                rgb[di + 2] = pixels[si + 4]
            di += 3
        return bytes(rgb), width, height
    raise ValueError(f"Unsupported PNG format color_type={color_type}, bit_depth={bit_depth}")


def _png_chunk(ctype: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(ctype)
    crc = zlib.crc32(payload, crc) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)


def encode_png_bytes(rgb_bytes: bytes, width: int, height: int) -> bytes:
    """Encode tight HWC uint8 RGB bytes into a standard PNG byte string."""
    expected = width * height * 3
    if len(rgb_bytes) != expected:
        raise ValueError(f"RGB buffer size {len(rgb_bytes)} != {expected} ({width}x{height}x3)")
    stride = width * 3
    # Pure stdlib encoder is always lossless and deterministic
    raw = bytearray(height * (stride + 1))
    dst = 0
    for y in range(height):
        raw[dst] = 0  # Filter None (fast & clean)
        src = y * stride
        raw[dst + 1 : dst + 1 + stride] = rgb_bytes[src : src + stride]
        dst += stride + 1
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=6)
    return _PNG_SIG + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")


def load_png_rgb(path: str) -> Tuple[bytes, int, int]:
    """Load an image file (PNG in pure stdlib, or any PIL-supported format) as tight RGB uint8 bytes."""
    if _HAS_PIL:
        with _PILImage.open(path) as im:
            im = im.convert("RGB")
            w, h = im.size
            return im.tobytes(), w, h
    with open(path, "rb") as f:
        data = f.read()
    return _decode_png_stdlib(data)


def save_png_rgb(path: str, rgb_bytes: bytes, width: int, height: int) -> None:
    """Save tight HWC uint8 RGB bytes as a PNG file."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    png_bytes = encode_png_bytes(rgb_bytes, width, height)
    with open(path, "wb") as f:
        f.write(png_bytes)


def upscale_bicubic_2x(rgb_bytes: bytes, width: int, height: int) -> Tuple[bytes, int, int]:
    """Fast 2x Catmull-Rom bicubic reference upscaler (pure-stdlib fixed-point fallback)."""
    out_w, out_h = width * 2, height * 2
    if _HAS_PIL:
        im = _PILImage.frombytes("RGB", (width, height), rgb_bytes)
        up = im.resize((out_w, out_h), _PILImage.Resampling.BICUBIC)
        return up.tobytes(), out_w, out_h

    # Fixed-point Catmull-Rom (a=-0.5) at phases t=0.25 and t=0.75:
    # W(0.25) = [-9, 111, 29, -3] / 128; W(0.75) = [-3, 29, 111, -9] / 128
    def _clamp_u8(v: int) -> int:
        return 0 if v < 0 else (255 if v > 255 else v)

    # Pass 1: Horizontal 2x (width x height -> out_w x height) stored as flat int list for fast vertical pass
    h_buf = [0] * (out_w * height * 3)
    in_stride = width * 3
    h_stride = out_w * 3
    w_max = width - 1

    for y in range(height):
        row_in = y * in_stride
        row_h = y * h_stride
        for x in range(width):
            xm1 = 0 if x == 0 else x - 1
            xp1 = w_max if x >= w_max else x + 1
            xp2 = w_max if x + 2 >= w_max else x + 2
            im1 = row_in + xm1 * 3
            i0 = row_in + x * 3
            ip1 = row_in + xp1 * 3
            ip2 = row_in + xp2 * 3
            o0 = row_h + (x * 2) * 3
            o1 = o0 + 3
            for c in range(3):
                p_m1 = rgb_bytes[im1 + c]
                p_0 = rgb_bytes[i0 + c]
                p_p1 = rgb_bytes[ip1 + c]
                p_p2 = rgb_bytes[ip2 + c]
                v0 = (-9 * p_m1 + 111 * p_0 + 29 * p_p1 - 3 * p_p2 + 64) >> 7
                v1 = (-3 * p_m1 + 29 * p_0 + 111 * p_p1 - 9 * p_p2 + 64) >> 7
                h_buf[o0 + c] = _clamp_u8(v0)
                h_buf[o1 + c] = _clamp_u8(v1)

    # Pass 2: Vertical 2x (out_w x height -> out_w x out_h)
    out = bytearray(out_w * out_h * 3)
    h_max = height - 1
    for y in range(height):
        ym1 = 0 if y == 0 else y - 1
        yp1 = h_max if y >= h_max else y + 1
        yp2 = h_max if y + 2 >= h_max else y + 2
        rm1 = ym1 * h_stride
        r0 = y * h_stride
        rp1 = yp1 * h_stride
        rp2 = yp2 * h_stride
        d0 = (y * 2) * h_stride
        d1 = d0 + h_stride
        for col in range(h_stride):
            p_m1 = h_buf[rm1 + col]
            p_0 = h_buf[r0 + col]
            p_p1 = h_buf[rp1 + col]
            p_p2 = h_buf[rp2 + col]
            v0 = (-9 * p_m1 + 111 * p_0 + 29 * p_p1 - 3 * p_p2 + 64) >> 7
            v1 = (-3 * p_m1 + 29 * p_0 + 111 * p_p1 - 9 * p_p2 + 64) >> 7
            out[d0 + col] = _clamp_u8(v0)
            out[d1 + col] = _clamp_u8(v1)
    return bytes(out), out_w, out_h


def make_side_by_side_rgb(
    left_rgb: bytes,
    right_rgb: bytes,
    width: int,
    height: int,
    divider_w: int = 4,
    divider_rgb: Tuple[int, int, int] = (245, 185, 45),
) -> Tuple[bytes, int, int]:
    """Concatenate two same-size RGB images side by side with a vertical divider."""
    out_w = width * 2 + divider_w
    row_l = width * 3
    row_out = out_w * 3
    div_bytes = bytes(divider_rgb) * divider_w
    out = bytearray(out_w * height * 3)
    for y in range(height):
        src = y * row_l
        dst = y * row_out
        out[dst : dst + row_l] = left_rgb[src : src + row_l]
        out[dst + row_l : dst + row_l + divider_w * 3] = div_bytes
        out[dst + row_l + divider_w * 3 : dst + row_out] = right_rgb[src : src + row_l]
    return bytes(out), out_w, height


def make_triple_panel_rgb(
    left_rgb: bytes,
    mid_rgb: bytes,
    right_rgb: bytes,
    width: int,
    height: int,
    divider_w: int = 4,
    divider_rgb: Tuple[int, int, int] = (245, 185, 45),
) -> Tuple[bytes, int, int]:
    """Concatenate three same-size RGB panels horizontally with vertical dividers."""
    out_w = width * 3 + divider_w * 2
    row_l = width * 3
    div_len = divider_w * 3
    row_out = out_w * 3
    div_bytes = bytes(divider_rgb) * divider_w
    out = bytearray(out_w * height * 3)
    for y in range(height):
        src = y * row_l
        dst = y * row_out
        out[dst : dst + row_l] = left_rgb[src : src + row_l]
        p1 = dst + row_l
        out[p1 : p1 + div_len] = div_bytes
        p2 = p1 + div_len
        out[p2 : p2 + row_l] = mid_rgb[src : src + row_l]
        p3 = p2 + row_l
        out[p3 : p3 + div_len] = div_bytes
        p4 = p3 + div_len
        out[p4 : p4 + row_l] = right_rgb[src : src + row_l]
    return bytes(out), out_w, height
