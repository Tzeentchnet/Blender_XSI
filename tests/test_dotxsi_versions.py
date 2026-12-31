# SPDX-License-Identifier: GPL-3.0-or-later
"""Syntax of the other dotXSI generations: 1.x frames, 3.5 unnamed blocks, 3.6 game exports, 6.0 Crosswalk."""

from __future__ import annotations

from pathlib import Path
import struct
import tempfile
import unittest
import zlib

import numpy as np

from io_scene_softimage import convert, dotxsi, dotxsi_parser, skeleton


def srt(name: str, position: str = "0,0,0", scale: str = "1,1,1", kind: str = "SRT") -> str:
    return f"SI_Transform {kind}-{name} {{ {scale}, 0,0,0, {position}, }}\n"


def curve(target: str, channel: str, start: float, end: float) -> str:
    return f'SI_FCurve {{ "{target}", "{channel}", "LINEAR", 1, 1, 2, 1, {start}, 20, {end}, }}\n'


QUAD = ('SI_Mesh MSH-Q { SI_Shape SHP-Q { 1, "ORDERED", 4, "POSITION", 0,0,0, 1,0,0, 1,1,0, 0,1,0, }\n'
        'SI_PolygonList { 1, "", "", 4, 4, 0,1,2,3, } }\n')


class ContainerTests(unittest.TestCase):
    BODY = 'SI_Scene S { "FRAMES", 1, 20, 30, }\nSI_Model MDL-Box { ' + srt("Box") + "}\n"

    def _load(self, data: bytes):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "file.xsi"
            path.write_bytes(data)
            return dotxsi.load(path)

    def test_any_line_ending(self):
        text = "xsi 0350txt 0032\n" + self.BODY
        for ending in ("\n", "\r\n", "\r"):
            scene = self._load(text.replace("\n", ending).encode())
            self.assertEqual([node.name for node in scene.walk()], ["Box"], repr(ending))
            self.assertEqual(scene.frame_end, 20)

    def test_compressed_bodies(self):
        body = self.BODY.encode()
        packed = zlib.compress(body)
        sized = struct.pack("<II", len(body), len(packed)) + packed
        for data in (packed, sized):
            scene = self._load(b"xsi 0350bin 0032" + data)
            self.assertEqual([node.name for node in scene.walk()], ["Box"])
        with self.assertRaises(dotxsi_parser.DotXSIError):
            self._load(b"xsi 0350bin 0032" + b"\x01\x02\x03\x04" * 20)

    def test_unnamed_block(self):
        elements = dotxsi_parser.parse('XSI_Material M { { 1, "surface","S", } XSI_Shader S { "Phong", } }')
        self.assertEqual([child.template for child in elements[0].children], ["", "XSI_Shader"])
        self.assertEqual(elements[0].children[0].values, [1, "surface", "S"])


class FrameTests(unittest.TestCase):
    def test_dotxsi_1_frames_and_meshes(self):
        scene = dotxsi.loads(
            "xsi 0101txt 0032\n"
            "Frame frm-Body { FrameTransformMatrix { 1,0,0,0, 0,1,0,0, 0,0,1,0, 5,6,7,1;; }\n"
            "Mesh Body { 3; 0;0;0;, 1;0;0;, 0;1;0;; 1; 3;0,1,2;; } }\n"
        )
        node = next(node for node in scene.walk() if node.mesh is not None)
        self.assertEqual(node.name, "Body")
        self.assertEqual(node.mesh.polygons, [[0, 1, 2]])
        np.testing.assert_allclose(convert.local_matrix(node.transform)[:3, 3], [5, 6, 7])


class CrosswalkTests(unittest.TestCase):
    """dotXSI 6.0 as written by the Maya exporter."""

    HEAD = "xsi 0600txt 0032\n"

    def test_named_attribute_lists_and_interleaved_polygons(self):
        scene = dotxsi.loads(
            self.HEAD + "SI_Model MDL-P { XSI_Mesh MSH-P { XSI_Shape SHP-P { \"ORDERED\",\n"
            'XSI_SubComponentAttributeList pos { "POSITION","FLOAT3",3, 0,0,0, 1,0,0, 1,1,0, }\n'
            'XSI_SubComponentAttributeList MAYANormal { "NORMAL","FLOAT3",1, 0,0,1, }\n'
            'XSI_SubComponentAttributeList map1 { "TEXCOORD","FLOAT2",3, 0,0, 1,0, 1,1, } }\n'
            'XSI_VertexList { 1, "position", 3, 2,1,0, }\n'
            'XSI_PolygonList list { 2, "map1","MAYANormal", "red", 3, 1, 3, 0,2,0, 1,1,0, 2,0,0, } } }\n'
        )
        mesh = next(node.mesh for node in scene.walk() if node.mesh is not None)
        corners = mesh.points[mesh.corner_vertices]
        np.testing.assert_allclose(corners, [[1, 1, 0], [1, 0, 0], [0, 0, 0]])      # through XSI_VertexList
        np.testing.assert_allclose(next(iter(mesh.uv_layers.values())), [[1, 1], [1, 0], [0, 0]])
        np.testing.assert_allclose(mesh.corner_normals, [[0, 0, 1]] * 3)
        self.assertEqual(mesh.face_materials, ["red"])

    def test_transform_stack_with_nested_curve(self):
        # The leading values are the composed transform; the steps under them are what really applies.
        step = "XSI_Translate %s { %s, }\n"
        scene = dotxsi.loads(
            self.HEAD + 'SI_Scene S { "FRAMES", 1, 20, 24, }\n'
            'SI_Model MDL-J { XSI_Transform { 0,0,0, 0,0,0, "XYZ", 1,1,1, ' + "0," * 9 + " XSI_Polymatricks {\n"
            + step % ("translate", "3,0,0") + step % ("rotatePivot", "1,0,0")
            + "XSI_Rotate rotationZ { 0,0,1, 90, " + curve("J", "angle", 0, 90) + "}\n"
            + step % ("rotatePivotInverse", "-1,0,0") + "} } }\n"
        )
        node = scene.objects[0]
        # Turning by 90 degrees about (1, 0, 0) moves the origin to (1, -1, 0).
        np.testing.assert_allclose(convert.local_matrix(node.transform)[:3, 3], [4, -1, 0], atol=1e-9)
        self.assertEqual([(c.prop, c.index, c.op) for c in node.animation], [("stack", 3, 2)])
        self.assertEqual(node.transform.stack[2].kind, "ROTATE")

    def test_camera_field_of_view_in_radians(self):
        values = "0, 1.33333, 0.660595, 1, 1, 7.5, 26.768402, 0.1, 32768, 1, 1.41732, 1.062993, 0, 0,"
        for focal_length, expected in (("XSI_CameraFocalLength { 35, }", np.degrees(0.660595)), ("", 0.660595)):
            scene = dotxsi.loads(self.HEAD + "SI_Model MDL-C { XSI_Camera { " + values + focal_length + " } }\n")
            camera = next(node.camera for node in scene.walk() if node.camera is not None)
            self.assertAlmostEqual(camera.field_of_view, expected, places=5)
            self.assertEqual((camera.near, camera.far), (0.1, 32768))


class GameExportTests(unittest.TestCase):
    HEAD = 'xsi 0360txt 0032\nSI_Scene S { "FRAMES", 1, 20, 30, }\n'

    def test_numbered_curve_targets_are_resolved_from_the_channel(self):
        scene = dotxsi.loads(
            self.HEAD + "SI_Model MDL-Hip { " + srt("Hip") + "SI_Null Hip { } }\n"
            "XSI_Mixer M { XSI_Action Walk { 0, 1, 0, " + curve("1", "Hip.kine.local.rotx", 0, 45) + "}\n"
            "XSI_Action Idle { 0, 2, 0, " + curve("1", "Hip.kine.local.rotx", 0, 5) + "} }\n"
        )
        curves = scene.objects[0].animation
        self.assertEqual([(c.prop, c.index, c.action) for c in curves],
                         [("rotation", 0, "Walk"), ("rotation", 0, "Idle")])
        self.assertEqual([action.name for action in scene.actions], ["Walk", "Idle"])
        self.assertFalse([w for w in scene.warnings if "was not found" in w])

    def test_full_names_win_over_short_ones(self):
        def character(prefix):
            return (f"SI_Model MDL-{prefix}.Body {{ " + srt(prefix + ".Body") + QUAD + "}\n"
                    f"SI_Model MDL-{prefix}.Arm {{ " + srt(prefix + ".Arm") + f"SI_Null {prefix}.Arm {{ }} }}\n")

        scene = dotxsi.loads(
            self.HEAD + character("A") + character("B") + "SI_EnvelopeList { 2, "
            + "".join(f'SI_Envelope {{ "{p}.Body", "{p}.Arm", 1, 0,100, }}\n' for p in "AB") + "}\n"
        )
        nodes = {node.name: node for node in scene.walk()}
        for prefix in "AB":
            mesh = nodes[prefix + ".Body"].mesh
            self.assertEqual(list(mesh.envelope_weights), [prefix + ".Arm"])
            self.assertIs(mesh.envelope_nodes[prefix + ".Arm"], nodes[prefix + ".Arm"])

    def test_missing_deformer_is_reported(self):
        scene = dotxsi.loads(
            self.HEAD + "SI_Model MDL-Body { " + srt("Body") + QUAD + "}\n"
            'SI_EnvelopeList { 1, SI_Envelope { "Body", "Gone", 1, 0,100, } }\n'
        )
        self.assertTrue([w for w in scene.warnings if "'Gone'" in w])

    def test_several_lights_in_one_model_are_kept(self):
        light = "SI_Light LGT-%s { 1, 1,1,1, 0,%d,0, }\n"
        scene = dotxsi.loads(self.HEAD + "SI_Model MDL-Rig { " + srt("Rig") + light % ("a", 1) + light % ("b", 2)
                             + light % ("c", 3) + "}\n")
        self.assertEqual(sum(node.light is not None for node in scene.walk()), 3)

    def test_base_poses_are_world_space(self):
        # The parent stands at x = 10 and the child 5 further on; both base poses are given in the world.
        scene = dotxsi.loads(
            self.HEAD + "SI_Model MDL-Up { " + srt("Up", "10,0,0") + srt("Up", "10,0,0", kind="BASEPOSE")
            + "SI_IK_Root Up { 1, \"Low\", }\nSI_Model MDL-Low { " + srt("Low", "5,0,0")
            + srt("Low", "15,0,0", kind="BASEPOSE") + 'SI_IK_Joint Low { "2D", 3, } } }\n'
        )
        conv = convert.AxisConversion.from_up_axis("Z")
        plan = skeleton.plan(scene, "AUTO", conv)
        low = next(node for node in scene.walk() if node.name == "Low")
        np.testing.assert_allclose(plan.rest_arm[id(low)][:3, 3], [15, 0, 0])
        self.assertEqual(plan.static_basis, {})      # the base pose is the present pose

    def test_mirrored_bones_keep_a_right_handed_rest(self):
        scene = dotxsi.loads(
            self.HEAD + "SI_Model MDL-Arm { " + srt("Arm", "1,2,3", "-1,1,1") + "SI_IK_Root Arm { 1, \"Hand\", }\n"
            "SI_Model MDL-Hand { " + srt("Hand", "4,0,0") + 'SI_IK_Joint Hand { "2D", 3, } } }\n'
        )
        conv = convert.AxisConversion.from_up_axis("Y")
        plan = skeleton.plan(scene, "AUTO", conv)
        for node in plan.all_nodes:
            self.assertAlmostEqual(np.linalg.det(plan.bone_rest[id(node)][:3, :3]), 1.0)
            # Bone rest @ basis @ pose_right^-1 gives back the node's own (mirrored) matrix.
            local = conv.transform(convert.local_matrix(node.transform))
            np.testing.assert_allclose(plan.pose_basis(node, local), np.eye(4), atol=1e-9)
            back = plan.bone_rest[id(node)] @ np.linalg.inv(plan.pose_right[id(node)])
            np.testing.assert_allclose(back, skeleton.world_matrix(node, conv), atol=1e-9)

    def _uv_scene(self, wanted: str, *names: str):
        """A mesh for each comma-separated list of UV sets, all with a material that asks for the set `wanted`."""
        text = (self.HEAD + 'SI_MaterialLibrary Lib { 1, XSI_Material Skin { 1, "surface","Phong", '
                'XSI_Shader Phong { "Softimage.material-phong.1", 1, 1, 1, "diffuse","Image","SHADER", }\n'
                'XSI_Shader Image { "Softimage.txt2d-image-explicit.1", 1, 2, 0, "tex","skin_pic","IMAGE", '
                f'"tspace_id","STRING","{wanted}", }} }} }}\n')
        for number, sets in enumerate(names):
            arrays = "".join(f'3, "TEX_COORD_UV{n}", "{name}", {n},0, {n},1, {n},2,\n'
                             for n, name in enumerate(sets.split(",")))
            attributes = "|".join(f"TEX_COORD_UV{n}" for n in range(len(sets.split(","))))
            text += (f"SI_Model MDL-M{number} {{ SI_Mesh MSH-M{number} {{ SI_Shape SHP-M{number} {{ "
                     f'{1 + len(sets.split(","))}, "ORDERED", 3, "POSITION", 0,0,0, 1,0,0, 0,1,0,\n{arrays} }}\n'
                     f'SI_TriangleList {{ 1, "{attributes}", "Skin", 0,1,2, {"0,1,2," * len(sets.split(","))} }} }} }}\n')
        return dotxsi.loads(text)

    def test_materials_find_their_uv_set(self):
        scene = self._uv_scene("Decals", "Skin,Decals", "Decals")
        self.assertEqual([list(obj.mesh.uv_layers) for obj in scene.objects], [["Skin", "Decals"], ["Decals"]])
        self.assertEqual(scene.objects[0].mesh.uv_layers["Decals"][:, 0].tolist(), [1, 1, 1])
        self.assertEqual(scene.materials["Skin"].textures[0].uv_set, "Decals")
        self.assertEqual(scene.warnings, [])

    def test_uv_set_that_a_mesh_does_not_have(self):
        # The first set of every mesh is right for both, so the material must not ask for one by name.
        scene = self._uv_scene("Decals", "Skin", "Decals")
        self.assertIsNone(scene.materials["Skin"].textures[0].uv_set)
        self.assertEqual(scene.warnings, [])
        scene = self._uv_scene("Decals", "Skin", "Skin,Decals")
        self.assertEqual(scene.materials["Skin"].textures[0].uv_set, "Decals")
        self.assertIn("no UV set 'Decals'", scene.warnings[0])

    @staticmethod
    def _roles(shaders: str, port: str) -> dict[str, str]:
        scene = dotxsi.loads(GameExportTests.HEAD + "SI_MaterialLibrary Lib { 1, XSI_Material Skin { 1, "
                             + port + shaders + "} }\n")
        return {layer.image: layer.role for layer in scene.materials["Skin"].textures}

    def test_texture_roles_from_the_surface_inputs(self):
        texture = 'XSI_Shader %s { "Softimage.txt2d-image-explicit.1", 1, 1, 0, "tex","%s","IMAGE", }\n'
        self.assertEqual(
            self._roles('XSI_Shader Phong { "Softimage.material-phong.1", 1, 1, 3, "diffuse","A","SHADER", '
                        '"specular","B","SHADER", "bump","C","SHADER", "reflectivity","D","SHADER", }\n'
                        + "".join(texture % (name, f"image_{name}") for name in "DCBA"), '"surface","Phong", '),
            {"image_A": "DIFFUSE", "image_B": "SPECULAR", "image_C": "BUMP", "image_D": "OTHER"})

    def test_texture_roles_in_a_real_time_shader_chain(self):
        # Each shader names only the one before it, so just the names tell what an image is for.
        texture = ('XSI_Shader %s { "Softimage.OGL13Texture.1", 16, 2, 2, "target","INTEGER",0, '
                   '"previous","%s","SHADER", "Texture","%s","IMAGE", }\n')
        self.assertEqual(
            self._roles('XSI_Shader OGL13Draw { "Softimage.OGL13Draw.1", 16, 1, 1, "blending","BOOLEAN",0, '
                        '"previous","BumpMap","SHADER", }\n' + texture % ("BumpMap", "TextureMap", "normal_pic")
                        + texture % ("TextureMap", "OGL13Texture", "surface_pic")
                        + texture % ("OGL13Texture", "", "specular_pic"), '"RealTime","OGL13Draw", '),
            {"normal_pic": "NORMAL", "surface_pic": "DIFFUSE", "specular_pic": "SPECULAR"})


if __name__ == "__main__":
    unittest.main()
