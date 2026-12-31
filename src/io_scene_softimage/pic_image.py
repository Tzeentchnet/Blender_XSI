# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure-Python decoder for Autodesk Softimage .pic image files."""

from __future__ import annotations

from pathlib import Path
import struct


PIC_MAGIC = 0x5380F634
PIC_MAGIC_BYTES = b"\x53\x80\xf6\x34"
_HEADER_FORMAT = ">If80s4sHHfHH"
_HEADER_SIZE = struct.calcsize(_HEADER_FORMAT)  # 104 bytes

_UNCOMPRESSED = 0
_PURE_RLE = 1
_MIXED_RLE = 2

_CHANNEL_BITS = ((0x80, 0), (0x40, 1), (0x20, 2), (0x10, 3))


class PICError(ValueError):
    """Raised when a Softimage .pic file cannot be decoded."""


def is_pic_file(path: str | Path) -> bool:
    """Return True if the file begins with the Softimage .pic magic bytes."""
    try:
        with open(path, "rb") as stream:
            return stream.read(4) == PIC_MAGIC_BYTES
    except OSError:
        return False


def load_pic_file(path: str | Path) -> tuple[int, int, bool, list[float]]:
    """Load and decode a Softimage .pic file into (width, height, has_alpha, rgba_floats)."""
    return decode_pic(Path(path).read_bytes())


def decode_pic(data: bytes) -> tuple[int, int, bool, list[float]]:
    """Decode Softimage .pic bytes into Blender-oriented (bottom-to-top) RGBA floats."""
    if len(data) < _HEADER_SIZE + 4:
        raise PICError("Truncated Softimage .pic header.")
    magic, _version, _comment, pid, width, height, _ratio, _fields, _pad = struct.unpack_from(
        _HEADER_FORMAT, data, 0
    )
    if magic != PIC_MAGIC or pid != b"PICT":
        raise PICError("Not a recognized Softimage .pic image.")
    if width <= 0 or height <= 0:
        raise PICError(f"Invalid Softimage .pic dimensions: {width}x{height}.")

    pos = _HEADER_SIZE
    packets: list[tuple[int, int, list[int]]] = []
    has_alpha = False
    while True:
        if pos + 4 > len(data):
            raise PICError("Truncated Softimage .pic channel packet header.")
        chained, size, ptype, ch_mask = struct.unpack_from(">BBBB", data, pos)
        pos += 4
        if size not in {8, 16}:
            raise PICError(f"Unsupported Softimage .pic channel bit depth: {size}.")
        if ptype not in {_UNCOMPRESSED, _PURE_RLE, _MIXED_RLE}:
            raise PICError(f"Unsupported Softimage .pic compression type: {ptype}.")
        ch_indices = [idx for bit, idx in _CHANNEL_BITS if ch_mask & bit]
        if not ch_indices:
            raise PICError("Softimage .pic packet declares no channels.")
        if ch_mask & 0x10:
            has_alpha = True
        packets.append((size, ptype, ch_indices))
        if not chained:
            break
        if len(packets) > 16:
            raise PICError("Too many chained Softimage .pic channel packets.")

    pixels = [0.0] * (width * height * 4)
    # Default alpha to 1.0 before decoding packets.
    pixels[3::4] = [1.0] * (width * height)

    total_len = len(data)
    for y in range(height):
        row_base = (height - 1 - y) * width * 4
        for size, ptype, ch_indices in packets:
            nch = len(ch_indices)
            sample_bytes = nch * (size // 8)
            scale = 1.0 / 255.0 if size == 8 else 1.0 / 65535.0
            x = 0
            if ptype == _UNCOMPRESSED:
                needed = width * sample_bytes
                if pos + needed > total_len:
                    raise PICError("Truncated uncompressed Softimage .pic scanline.")
                for _ in range(width):
                    pos = _write_pixel(
                        data, pos, size, scale, ch_indices, pixels, row_base + x * 4
                    )
                    x += 1
            elif ptype == _PURE_RLE:
                while x < width:
                    if pos >= total_len:
                        raise PICError("Truncated RLE Softimage .pic scanline.")
                    run = data[pos]
                    pos += 1
                    if run == 0 or x + run > width:
                        raise PICError("Invalid RLE run length in Softimage .pic.")
                    if pos + sample_bytes > total_len:
                        raise PICError("Truncated RLE pixel data in Softimage .pic.")
                    sample, pos = _read_sample(data, pos, size, scale, nch)
                    _fill_run(pixels, row_base, x, run, ch_indices, sample)
                    x += run
            else:
                while x < width:
                    if pos >= total_len:
                        raise PICError("Truncated mixed-RLE Softimage .pic scanline.")
                    count = data[pos]
                    pos += 1
                    if count >= 128:
                        if count == 128:
                            if pos + 2 > total_len:
                                raise PICError("Truncated extended RLE count in Softimage .pic.")
                            run = (data[pos] << 8) | data[pos + 1]
                            pos += 2
                        else:
                            run = count - 127
                        if run == 0 or x + run > width:
                            raise PICError("Invalid mixed-RLE run length in Softimage .pic.")
                        if pos + sample_bytes > total_len:
                            raise PICError("Truncated mixed-RLE pixel data in Softimage .pic.")
                        sample, pos = _read_sample(data, pos, size, scale, nch)
                        _fill_run(pixels, row_base, x, run, ch_indices, sample)
                        x += run
                    else:
                        raw = count + 1
                        if x + raw > width:
                            raise PICError("Invalid mixed-RLE raw run length in Softimage .pic.")
                        if pos + raw * sample_bytes > total_len:
                            raise PICError("Truncated mixed-RLE literal pixels in Softimage .pic.")
                        for _ in range(raw):
                            pos = _write_pixel(
                                data, pos, size, scale, ch_indices, pixels, row_base + x * 4
                            )
                            x += 1

    return width, height, has_alpha, pixels


def _read_sample(
    data: bytes, pos: int, size: int, scale: float, nch: int
) -> tuple[list[float], int]:
    if size == 8:
        sample = [data[pos + i] * scale for i in range(nch)]
        return sample, pos + nch
    sample = [
        struct.unpack_from(">H", data, pos + i * 2)[0] * scale for i in range(nch)
    ]
    return sample, pos + nch * 2


def _write_pixel(
    data: bytes,
    pos: int,
    size: int,
    scale: float,
    ch_indices: list[int],
    pixels: list[float],
    pixel_offset: int,
) -> int:
    if size == 8:
        for i, ch in enumerate(ch_indices):
            pixels[pixel_offset + ch] = data[pos + i] * scale
        return pos + len(ch_indices)
    for i, ch in enumerate(ch_indices):
        pixels[pixel_offset + ch] = (
            struct.unpack_from(">H", data, pos + i * 2)[0] * scale
        )
    return pos + len(ch_indices) * 2


def _fill_run(
    pixels: list[float],
    row_base: int,
    start_x: int,
    run: int,
    ch_indices: list[int],
    sample: list[float],
) -> None:
    for offset_x in range(start_x, start_x + run):
        pixel_offset = row_base + offset_x * 4
        for idx, val in zip(ch_indices, sample):
            pixels[pixel_offset + idx] = val
