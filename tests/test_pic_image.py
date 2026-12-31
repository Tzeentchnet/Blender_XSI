# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import struct
import tempfile
import unittest

from io_scene_softimage import pic_image


def _pic_header(width: int, height: int, packets: list[tuple[int, int, int]]) -> bytes:
    header = struct.pack(
        ">If80s4sHHfHH",
        pic_image.PIC_MAGIC,
        3.50,
        b"Test PIC".ljust(80, b"\x00"),
        b"PICT",
        width,
        height,
        1.0,
        3,
        0,
    )
    pkt_bytes = bytearray()
    for idx, (size, ptype, ch_mask) in enumerate(packets):
        chained = 1 if idx < len(packets) - 1 else 0
        pkt_bytes.extend(struct.pack(">BBBB", chained, size, ptype, ch_mask))
    return header + bytes(pkt_bytes)


class PICImageTests(unittest.TestCase):
    def test_is_pic_file_and_rejects_invalid_headers(self):
        with tempfile.NamedTemporaryFile(suffix=".pic") as stream:
            stream.write(b"NOT_PIC")
            stream.flush()
            self.assertFalse(pic_image.is_pic_file(stream.name))
            stream.seek(0)
            stream.truncate()
            stream.write(pic_image.PIC_MAGIC_BYTES + b"\x00" * 100)
            stream.flush()
            self.assertTrue(pic_image.is_pic_file(stream.name))

        with self.assertRaises(pic_image.PICError):
            pic_image.decode_pic(b"short")
        with self.assertRaises(pic_image.PICError):
            pic_image.decode_pic(b"BAD!" + b"\x00" * 120)

    def test_decodes_uncompressed_rgb_with_bottom_up_y_flip(self):
        # 2x2 RGB: top row = red, green; bottom row = blue, white
        header = _pic_header(2, 2, [(8, 0, 0xE0)])
        body = bytes(
            [
                255, 0, 0, 0, 255, 0,      # top scanline (y=0 -> Blender row 1)
                0, 0, 255, 255, 255, 255,  # bottom scanline (y=1 -> Blender row 0)
            ]
        )
        w, h, has_alpha, pixels = pic_image.decode_pic(header + body)
        self.assertEqual((w, h, has_alpha), (2, 2, False))
        self.assertEqual(len(pixels), 16)
        # Blender bottom row (row 0): blue, white
        self.assertEqual(pixels[0:4], [0.0, 0.0, 1.0, 1.0])
        self.assertEqual(pixels[4:8], [1.0, 1.0, 1.0, 1.0])
        # Blender top row (row 1): red, green
        self.assertEqual(pixels[8:12], [1.0, 0.0, 0.0, 1.0])
        self.assertEqual(pixels[12:16], [0.0, 1.0, 0.0, 1.0])

    def test_decodes_mixed_rle_and_pure_rle_with_alpha_packet(self):
        # 4x1: RGB mixed RLE (short run of 2 + 2 literals), Alpha pure RLE (run of 4)
        header = _pic_header(4, 1, [(8, 2, 0xE0), (8, 1, 0x10)])
        rgb_row = bytes(
            [
                129, 255, 0, 0,        # count=129 -> run of 2 red pixels
                1, 0, 255, 0, 0, 0, 255,  # count=1 -> 2 literal pixels (green, blue)
            ]
        )
        alpha_row = bytes([4, 128])  # pure RLE: 4 pixels of alpha=128
        w, h, has_alpha, pixels = pic_image.decode_pic(header + rgb_row + alpha_row)
        self.assertEqual((w, h, has_alpha), (4, 1, True))
        self.assertAlmostEqual(pixels[0], 1.0)
        self.assertAlmostEqual(pixels[3], 128.0 / 255.0)
        self.assertAlmostEqual(pixels[4], 1.0)
        self.assertAlmostEqual(pixels[8 + 1], 1.0)
        self.assertAlmostEqual(pixels[12 + 2], 1.0)

    def test_decodes_extended_u16_mixed_rle_run(self):
        # 200x1 RGB mixed RLE using extended count=128 + u16be(200)
        header = _pic_header(200, 1, [(8, 2, 0xE0)])
        body = bytes([128, 0, 200, 0, 255, 0])
        w, h, has_alpha, pixels = pic_image.decode_pic(header + body)
        self.assertEqual((w, h, has_alpha, len(pixels)), (200, 1, False, 800))
        self.assertEqual(pixels[0:4], [0.0, 1.0, 0.0, 1.0])
        self.assertEqual(pixels[-4:], [0.0, 1.0, 0.0, 1.0])


if __name__ == "__main__":
    unittest.main()
