# SPDX-License-Identifier: GPL-3.0-or-later
"""Decoder for Softimage `.pic` images, which Blender cannot read (no bpy).

Layout (big endian): magic 53 80 F6 34, version (float), comment (80 bytes), "PICT", width, height, pixel
ratio (float), fields, padding; then chained channel packets (chained flag, bits per channel, compression,
channel mask); then every scanline from the top, one packet after the other."""

from __future__ import annotations

from pathlib import Path
import struct

import numpy as np

MAGIC = b"\x53\x80\xf6\x34"
HEADER = struct.Struct(">4sf80s4sHHfHH")
UNCOMPRESSED, PURE_RLE, MIXED_RLE = 0, 1, 2
MAX_PIXELS = 8192 * 8192


class PICError(ValueError):
    """Raised when a Softimage .pic file cannot be decoded."""


def is_pic_file(path: str | Path) -> bool:
    try:
        with open(path, "rb") as stream:
            return stream.read(4) == MAGIC
    except OSError:
        return False


def load_pic_file(path: str | Path) -> tuple[np.ndarray, bool]:
    return decode_pic(Path(path).read_bytes())


def decode_pic(data: bytes) -> tuple[np.ndarray, bool]:
    """(pixels, has alpha): float32 RGBA in 0..1, shape (height, width, 4), bottom row first as in
    Blender."""
    if len(data) < HEADER.size + 4:
        raise PICError("truncated .pic header")
    magic, _version, _comment, kind, width, height, _ratio, _fields, _pad = HEADER.unpack_from(data)
    if magic != MAGIC or kind != b"PICT":
        raise PICError("not a Softimage .pic image")
    packets, has_alpha, position = _packets(data, HEADER.size)
    # Check the declared size against the data before allocating anything for it.
    smallest = height * sum(_smallest_scanline(width, *packet) for packet in packets)
    if width == 0 or height == 0 or width * height > MAX_PIXELS or position + smallest > len(data):
        raise PICError(f"invalid .pic size {width}x{height} for {len(data)} bytes")
    pixels = np.zeros((height, width, 4), dtype=np.float32)
    pixels[:, :, 3] = 1.0
    for y in range(height):
        for compression, dtype, channels in packets:
            row = np.empty((width, len(channels)), dtype=dtype)
            position = _scanline(data, position, compression, row)
            pixels[height - 1 - y][:, channels] = row / np.float32(np.iinfo(dtype).max)
    return pixels, has_alpha


def _packets(data: bytes, position: int):
    packets, has_alpha = [], False
    while True:
        if position + 4 > len(data):
            raise PICError("truncated .pic channel packet")
        chained, bits, compression, mask = data[position:position + 4]
        position += 4
        channels = [index for index in range(4) if mask & (0x80 >> index)]
        if bits not in (8, 16) or compression not in (UNCOMPRESSED, PURE_RLE, MIXED_RLE) or not channels:
            raise PICError(f"unsupported .pic channel packet ({bits} bits, compression {compression})")
        has_alpha |= 3 in channels
        packets.append((compression, np.dtype(np.uint8 if bits == 8 else ">u2"), channels))
        if not chained:
            return packets, has_alpha, position
        if len(packets) > 16:
            raise PICError("too many .pic channel packets")


def _smallest_scanline(width: int, compression: int, dtype: np.dtype, channels: list[int]) -> int:
    sample = dtype.itemsize * len(channels)
    if compression == UNCOMPRESSED:
        return width * sample
    if compression == PURE_RLE:
        return -(-width // 255) * (1 + sample)
    return -(-width // 0xFFFF) * (1 + sample)


def _scanline(data: bytes, position: int, compression: int, row: np.ndarray) -> int:
    """Fill one packet's part of a scanline; returns the position after it."""
    width, channels = row.shape

    def samples(count: int) -> np.ndarray:
        nonlocal position
        size = count * channels * row.dtype.itemsize
        if position + size > len(data):
            raise PICError("truncated .pic pixel data")
        out = np.frombuffer(data, dtype=row.dtype, count=count * channels, offset=position)
        position += size
        return out.reshape(count, channels)

    if compression == UNCOMPRESSED:
        row[:] = samples(width)
        return position
    x = 0
    while x < width:
        if position >= len(data):
            raise PICError("truncated .pic pixel data")
        count = data[position]
        position += 1
        literal = False
        if compression == MIXED_RLE:
            if count < 128:
                count, literal = count + 1, True
            elif count > 128:
                count -= 127
            else:
                if position + 2 > len(data):
                    raise PICError("truncated .pic pixel data")
                count = data[position] << 8 | data[position + 1]
                position += 2
        if count == 0 or x + count > width:
            raise PICError("invalid .pic run length")
        row[x:x + count] = samples(count if literal else 1)
        x += count
    return position
