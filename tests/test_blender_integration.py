# SPDX-License-Identifier: GPL-3.0-or-later
"""Imports through the operator, checked in Blender. Skipped where `bpy` is missing; to run them:

    blender --background --factory-startup --python-exit-code 1 --python tests/test_blender_integration.py
"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
import warnings

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import numpy as np

try:
    import bpy
except ImportError:
    bpy = None

import native_files
import test_pic_image

FIXTURE = ROOT / "tests" / "fixtures" / "basic.xsi"
HEAD = 'xsi 0360txt 0032\nSI_Scene S { "FRAMES", 1, 20, 30, }\nSI_CoordinateSystem { 1, 0, 1, 0, 2, 5, }\n'
PLANK = ('SI_Mesh MSH-Q { SI_Shape SHP-Q { 1, "ORDERED", 6, "POSITION", '
         "0,0,0, 4,0,0, 4,1,0, 0,1,0, 8,0,0, 8,1,0, }\n"
         'SI_PolygonList { 2, "", "", 8, 4, 4, 0,1,2,3, 1,4,5,2, } }\n')


def srt(name: str, position: str = "0,0,0", rotation: str = "0,0,0", kind: str = "SRT") -> str:
    return f"SI_Transform {kind}-{name} {{ 1,1,1, {rotation}, {position}, }}\n"


def model(name: str, content: str) -> str:
    return f"SI_Model MDL-{name} {{ {content} }}\n"


def bones(prefix: str = "", bend: str = "0,0,0") -> str:
    """Two bones, 4 apart along X, with base poses in world space; `bend` is the second one's present rotation."""
    upper, lower = prefix + "Upper", prefix + "Lower"
    return model(upper, srt(upper) + srt(upper, kind="BASEPOSE") + f'SI_IK_Root {upper} {{ 1, "{lower}", }}\n'
                 + model(lower, srt(lower, "4,0,0", bend) + srt(lower, "4,0,0", kind="BASEPOSE")
                         + f'SI_IK_Joint {lower} {{ "2D", 4, }}\n'))


def envelopes(*prefixes: str) -> str:
    out = ""
    for p in prefixes:
        out += (f'SI_Envelope {{ "{p}Plank", "{p}Upper", 4, 0,100, 1,100, 2,100, 3,100, }}\n'
                f'SI_Envelope {{ "{p}Plank", "{p}Lower", 2, 4,100, 5,100, }}\n')
    return f"SI_EnvelopeList {{ {2 * len(prefixes)}, {out} }}\n"


@unittest.skipIf(bpy is None, "needs Blender")
class ImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import io_scene_softimage
        cls.addon = io_scene_softimage
        cls.addon.register()

    @classmethod
    def tearDownClass(cls):
        cls.addon.unregister()

    def setUp(self):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def load(self, content: str | bytes, name: str = "scene.xsi", **options) -> None:
        path = self.folder / name
        path.write_bytes(content.encode() if isinstance(content, str) else content)
        self.assertEqual(bpy.ops.import_scene.softimage(filepath=str(path), **options), {"FINISHED"})

    def points(self, name: str, frame: int = 1) -> np.ndarray:
        """World-space vertices as rendered, with all modifiers and animation."""
        bpy.context.scene.frame_set(frame)
        obj = bpy.data.objects[name].evaluated_get(bpy.context.evaluated_depsgraph_get())
        return np.array([obj.matrix_world @ vertex.co for vertex in obj.data.vertices])

    def assertPoints(self, actual, expected):
        np.testing.assert_allclose(actual, expected, atol=1e-5)

    # .................................................................. files and options
    def test_fixture(self):
        self.assertTrue(hasattr(bpy.types, "SOFTIMAGE_FH_import"))
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            self.assertEqual(bpy.ops.import_scene.softimage(filepath=str(FIXTURE)), {"FINISHED"})
        quad = bpy.data.objects["Quad"]
        armature = next(m.object for m in quad.modifiers if m.type == "ARMATURE")
        self.assertIn("Bone", armature.data.bones)
        self.assertEqual([len(quad.vertex_groups), len(quad.data.uv_layers), len(quad.data.color_attributes)], [1, 1, 1])
        self.assertTrue(quad.data.has_custom_normals)
        self.assertEqual({obj.type for obj in bpy.data.objects}, {"MESH", "ARMATURE", "CAMERA", "LIGHT"})

    def test_without_armatures_and_materials(self):
        bpy.ops.import_scene.softimage(filepath=str(FIXTURE), skeleton_mode="NONE", import_materials=False)
        self.assertEqual(bpy.data.objects["Bone"].type, "EMPTY")
        self.assertEqual(len(bpy.data.objects["Quad"].modifiers), 0)
        self.assertEqual(len(bpy.data.materials), 0)

    def test_several_files_and_a_damaged_one(self):
        good = HEAD + model("Box", srt("Box") + PLANK)
        for name, data in (("a.xsi", good.encode()), ("b.scn", native_files.skinned_scene()), ("c.scn", b"no scene")):
            (self.folder / name).write_bytes(data)
        with self.assertRaisesRegex(RuntimeError, "Cannot import c.scn: not a compound file"):
            bpy.ops.import_scene.softimage(directory=str(self.folder), files=[{"name": n} for n in ("a.xsi", "b.scn", "c.scn")])
        self.assertEqual({"a", "b"}, {collection.name for collection in bpy.data.collections})

    # .................................................................. skinning
    def test_native_skeleton_in_another_model(self):
        self.load(native_files.skinned_scene(), "plank.scn")
        # Softimage (x, y, z) is Blender (x, -z, y). The mesh stands where it was skinned, 10 above its own place.
        self.assertPoints(self.points("Plank", 0), [(x, 0, y + 10) for x, y, _z in native_files.PLANK])
        # After one second Lower has turned the far edge a quarter turn about (4, 0, 0).
        self.assertPoints(self.points("Plank", 30)[4:], [(-6, 0, 4), (-7, 0, 4)])
        self.assertEqual(sorted(obj.type for obj in bpy.data.objects if obj.name.startswith("Lower")), ["EMPTY"])

    def test_present_pose_differs_from_the_base_pose(self):
        self.load(HEAD + bones(bend="0,0,90") + model("Plank", srt("Plank") + PLANK) + envelopes(""))
        self.assertPoints(self.points("Plank")[4:], [(4, 0, 4), (3, 0, 4)])

    def test_two_characters_with_the_same_bone_names(self):
        def character(name, height):
            return model(name, srt(name, f"0,{height},0")
                         + bones(name + ".", "0,0,90" if name == "B" else "0,0,0").replace(
                             "BASEPOSE-B.Upper { 1,1,1, 0,0,0, 0,0,0,", f"BASEPOSE-B.Upper {{ 1,1,1, 0,0,0, 0,{height},0,"
                         ).replace("BASEPOSE-B.Lower { 1,1,1, 0,0,0, 4,0,0,", f"BASEPOSE-B.Lower {{ 1,1,1, 0,0,0, 4,{height},0,")
                         + model(name + ".Plank", srt(name + ".Plank")
                                 + srt(name + ".Plank", f"0,{height},0", kind="BASEPOSE") + PLANK))

        self.load(HEAD + character("A", 0) + character("B", 20) + envelopes("A.", "B."))
        self.assertEqual(len([obj for obj in bpy.data.objects if obj.type == "ARMATURE"]), 2)
        planks = sorted((obj.name for obj in bpy.data.objects if obj.type == "MESH"),
                        key=lambda name: self.points(name)[0][2])
        self.assertPoints(self.points(planks[0])[4:], [(8, 0, 0), (8, 0, 1)])
        self.assertPoints(self.points(planks[1])[4:], [(4, 0, 24), (3, 0, 24)])

    # .................................................................. animation
    def test_one_action_for_each_clip(self):
        def clip(name, value):
            return (f"XSI_Action {name} {{ 0, 2, 0, "
                    f'SI_FCurve {{ "1", "Box.kine.local.posx", "LINEAR", 1, 1, 2, 1, 0, 11, {value}, }} }}\n')

        self.load(HEAD + model("Box", srt("Box") + PLANK) + "XSI_Mixer M { " + clip("Walk", 5) + clip("Idle", 1) + "}\n")
        box = bpy.data.objects["Box"]
        clips = {action["softimage_clips"]: action for action in bpy.data.actions}
        self.assertEqual(set(clips), {"Walk", "Idle"})
        self.assertIs(box.animation_data.action, clips["Walk"])
        self.assertTrue(clips["Idle"].use_fake_user)
        self.assertPoints(self.points("Box", 11)[0], (5, 0, 0))
        box.animation_data.action = clips["Idle"]
        box.animation_data.action_slot = clips["Idle"].slots[0]
        self.assertPoints(self.points("Box", 11)[0], (1, 0, 0))

    def test_shape_animation(self):
        def shape(height):
            return f'1, "ORDERED", 3, "POSITION", 0,{height},0, 1,{height},0, 1,{height},1,'

        text = HEAD + model("Tri", srt("Tri") + "SI_Mesh MSH-Tri { SI_Shape SHP-Tri { " + shape(0) + " }\n"
                            'SI_TriangleList { 1, "", "", 0,1,2, }\nSI_ShapeAnimation SHPANIM-Tri { "LINEAR", 3, '
                            + "".join(f"SI_Shape SHP-Tri-{n} {{ {shape(n + 1)} }}\n" for n in range(3)) + "} }\n"
                            'SI_FCurve { "Tri", "SHPANIM-1", "LINEAR", 1, 1, 2, 1, 0, 3, 2, }\n')
        self.load(text)
        self.assertEqual([round(float(self.points("Tri", frame)[0][2]), 5) for frame in (1, 2, 3)], [1, 2, 3])
        bpy.ops.wm.read_factory_settings(use_empty=True)
        self.load(text, import_shape_animation=False)
        self.assertEqual(self.points("Tri", 3)[0][2], 0)      # unused shape keys must not add up

    # .................................................................. materials and scene content
    def test_real_time_textures(self):
        (self.folder / "Pictures").mkdir()
        colors = {"normal": (128, 128, 255), "surface": (255, 0, 0), "specular": (90, 90, 90)}
        library = "XSI_ImageLibrary { 3, "
        for name, color in colors.items():
            (self.folder / "Pictures" / f"{name}.pic").write_bytes(
                test_pic_image.pic(2, 2, [(8, 0, 0xE0)], bytes(color) * 4))
            library += f'XSI_Image {name}_pic {{ "V:\\Elsewhere\\Pictures\\{name}.pic", 2, 2, 3, 24, }}\n'
        texture = ('XSI_Shader %s { "Softimage.OGL13Texture.1", 16, 2, 2, "previous","%s","SHADER", '
                   '"Texture","%s_pic","IMAGE", }\n')
        self.load(
            HEAD + 'SI_MaterialLibrary Lib { 1, XSI_Material Skin { 1, "RealTime","Draw",\n'
            'XSI_Shader Draw { "Softimage.OGL13Draw.1", 16, 1, 1, "previous","BumpMap","SHADER", }\n'
            + texture % ("BumpMap", "ColorMap", "normal") + texture % ("ColorMap", "Gloss", "surface")
            + texture % ("Gloss", "", "specular") + "} }\n" + library + "}\n"
            + model("Box", srt("Box") + PLANK.replace('"", "", 8', '"", "Skin", 8')))
        material = bpy.data.objects["Box"].active_material
        surface = next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")

        def image(socket):
            node = surface.inputs[socket].links[0].from_node
            node = node if node.type == "TEX_IMAGE" else node.inputs["Color"].links[0].from_node
            return node.image

        for socket, name in (("Base Color", "surface"), ("Normal", "normal"), ("Specular IOR Level", "specular")):
            self.assertPoints(image(socket).pixels[:3], np.array(colors[name]) / 255)
            self.assertIsNotNone(image(socket).packed_file)      # Blender cannot read .pic files again
            self.assertEqual(image(socket).colorspace_settings.name, "sRGB" if name == "surface" else "Non-Color")

    def test_colors_where_the_alpha_channel_is_zero(self):
        # Games keep masks in the alpha channel. It must not turn the colours black.
        (self.folder / "skin.pic").write_bytes(
            test_pic_image.pic(2, 2, [(8, 0, 0xE0), (8, 0, 0x10)], (bytes((255, 0, 0)) * 2 + bytes(2)) * 2))
        (self.folder / "skin.tga").write_bytes(
            bytes((0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 2, 0, 2, 0, 32, 8)) + bytes((0, 0, 255, 0)) * 4)
        for name in ("skin.pic", "skin.tga"):
            with self.subTest(name):
                bpy.ops.wm.read_factory_settings(use_empty=True)
                self.load(HEAD + 'SI_MaterialLibrary Lib { 1, SI_Material Skin { 1,1,1,1, 50, 0,0,0, 0,0,0, 2, 0,0,0, '
                          f'SI_Texture2D T {{ "{name}", 3, 2,2, 0,1, 0,1, 0, 1,1, 0,0, 1,1, 0,0, '
                          "1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1, 1, 1, 0.75, 1, 0,0,0, 0, 0,0, } } }\n"
                          + model("Box", srt("Box") + PLANK.replace('"", "", 8', '"", "Skin", 8')))
                bpy.ops.wm.save_as_mainfile(filepath=str(self.folder / "saved.blend"))
                bpy.ops.wm.open_mainfile(filepath=str(self.folder / "saved.blend"))
                image = next(image for image in bpy.data.images if image.name.startswith("skin"))
                self.assertEqual(image.alpha_mode, "CHANNEL_PACKED")
                self.assertPoints(image.pixels[:4], (1, 0, 0, 0))

    def test_several_lights_in_one_model(self):
        light = "SI_Light LGT-%s { 0, 1,1,1, 0,%d,0, }\n"
        self.load(HEAD + model("Rig", srt("Rig") + light % ("a", 1) + light % ("b", 2) + light % ("c", 3)))
        bpy.context.view_layer.update()
        heights = sorted(obj.matrix_world.translation.z for obj in bpy.data.objects if obj.type == "LIGHT")
        self.assertPoints(heights, [1, 2, 3])


if __name__ == "__main__":
    program = unittest.main(argv=[__file__], exit=False, verbosity=2)
    sys.exit(not program.result.wasSuccessful())
