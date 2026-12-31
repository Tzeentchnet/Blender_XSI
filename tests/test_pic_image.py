# SPDX-License-Identifier: GPL-3.0-or-later
"""Softimage .pic decoding."""

from __future__ import annotations

from pathlib import Path
import struct
import tempfile
import unittest

import numpy as np

from io_scene_softimage import pic_image

RED, GREEN, BLUE = bytes([255, 0, 0]), bytes([0, 255, 0]), bytes([0, 0, 255])


def pic(width: int, height: int, packets: list[tuple[int, int, int]], body: bytes) -> bytes:
    data = pic_image.HEADER.pack(pic_image.MAGIC, 3.5, b"test".ljust(80, b"\0"), b"PICT", width, height, 1.0, 3, 0)
    for index, (bits, compression, mask) in enumerate(packets):
        data += struct.pack(">4B", index < len(packets) - 1, bits, compression, mask)
    return data + body


class PicTests(unittest.TestCase):
    def test_uncompressed_rows_are_flipped(self):
        pixels, alpha = pic_image.decode_pic(pic(2, 2, [(8, 0, 0xE0)], RED + GREEN + BLUE + RED))
        self.assertFalse(alpha)
        np.testing.assert_allclose(pixels[0], [[0, 0, 1, 1], [1, 0, 0, 1]])       # Blender's bottom row
        np.testing.assert_allclose(pixels[1], [[1, 0, 0, 1], [0, 1, 0, 1]])

    def test_mixed_runs_and_alpha_packet(self):
        row = bytes([129]) + RED + bytes([1]) + GREEN + BLUE + bytes([4, 128])
        pixels, alpha = pic_image.decode_pic(pic(4, 1, [(8, 2, 0xE0), (8, 1, 0x10)], row))
        self.assertTrue(alpha)
        a = 128 / 255
        np.testing.assert_allclose(pixels[0], [[1, 0, 0, a], [1, 0, 0, a], [0, 1, 0, a], [0, 0, 1, a]], atol=1e-6)

    def test_long_run(self):
        pixels, _alpha = pic_image.decode_pic(pic(200, 1, [(8, 2, 0xE0)], bytes([128, 0, 200]) + GREEN))
        np.testing.assert_allclose(pixels[0], [[0, 1, 0, 1]] * 200)

    def test_damaged_files(self):
        good = pic(4, 1, [(8, 2, 0xE0)], bytes([131]) + RED)
        pic_image.decode_pic(good)
        for bad in (b"short", b"BAD!" + good[4:], good[:-2], pic(4, 1, [(8, 9, 0xE0)], RED), pic(0, 4, [(8, 0, 0xE0)], b""),
                    pic(60000, 60000, [(8, 2, 0xE0)], RED * 30)):       # a size no such file can hold
            with self.assertRaises(pic_image.PICError):
                pic_image.decode_pic(bad)

    def test_recognised_by_content(self):
        with tempfile.TemporaryDirectory() as folder:
            real, other = Path(folder) / "a.tga", Path(folder) / "b.pic"
            real.write_bytes(pic(1, 1, [(8, 0, 0xE0)], RED))
            other.write_bytes(b"not a picture")
            self.assertTrue(pic_image.is_pic_file(real))
            self.assertFalse(pic_image.is_pic_file(other))
            self.assertFalse(pic_image.is_pic_file(Path(folder) / "missing.pic"))


if __name__ == "__main__":
    unittest.main()
