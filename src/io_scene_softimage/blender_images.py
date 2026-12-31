# SPDX-License-Identifier: GPL-3.0-or-later
"""Loading image files into Blender, including Softimage `.pic` files."""

from __future__ import annotations

from pathlib import Path

import bpy

from . import pic_image

SOURCE_KEY = "softimage_source_file"


def load(path: str | Path) -> bpy.types.Image:
    """The image datablock for a file; files loaded before are reused. Raises RuntimeError or ValueError
    when the file cannot be read."""
    if not pic_image.is_pic_file(path):
        return bpy.data.images.load(str(path), check_existing=True)
    source = str(Path(path).resolve())
    for image in bpy.data.images:
        if image.get(SOURCE_KEY) == source:
            return image
    pixels, has_alpha = pic_image.load_pic_file(path)
    height, width = pixels.shape[:2]
    image = bpy.data.images.new(Path(path).name, width, height, alpha=has_alpha)
    image.pixels.foreach_set(pixels.ravel())
    image.pack()              # the pixels only exist in Blender: store them in the .blend file
    image[SOURCE_KEY] = source
    return image


def placeholder(stored: str, name: str = "") -> bpy.types.Image:
    """An image that points at a file that was not found."""
    name = name or stored.replace("\\", "/").rsplit("/", 1)[-1] or "missing"
    image = bpy.data.images.get(name)
    if image is None or image.filepath != stored:
        image = bpy.data.images.new(name, 8, 8)
        image.source = "FILE"
        image.filepath = stored
    return image
