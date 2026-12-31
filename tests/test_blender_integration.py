# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless Blender 5.2+ integration tests (auto-skipped outside Blender)."""

from __future__ import annotations

from pathlib import Path
import struct
import sys
import tempfile
import unittest
import warnings
import zlib

try:
    import bpy
except ImportError:  # pragma: no cover - plain Python test runner
    bpy = None


ROOT = Path(__file__).parents[1]
SRC = ROOT / "src"
FIXTURES = ROOT / "tests" / "fixtures"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


@unittest.skipIf(bpy is None, "requires Blender bpy module")
class BlenderIntegrationTests(unittest.TestCase):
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

    def test_file_handler_and_basic_fixture_no_deprecation_warnings(self):
        self.assertTrue(hasattr(bpy.types, "SOFTIMAGE_FH_import"))
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            result = bpy.ops.import_scene.softimage(filepath=str(FIXTURES / "basic.xsi"))
        self.assertEqual(result, {"FINISHED"})
        quad = bpy.data.objects["Quad"]
        arm = bpy.data.objects["Quad_Armature"]
        self.assertEqual(arm.type, "ARMATURE")
        self.assertIn("Bone", arm.data.bones)
        self.assertTrue(any(m.type == "ARMATURE" and m.object is arm for m in quad.modifiers))
        self.assertEqual(len(quad.vertex_groups), 1)
        self.assertTrue(quad.data.has_custom_normals)
        self.assertEqual(len(quad.data.uv_layers), 1)
        self.assertEqual(len(quad.data.color_attributes), 1)
        self.assertIsNotNone(quad.animation_data.action)

    def test_import_armatures_false_keeps_bone_empties(self):
        result = bpy.ops.import_scene.softimage(
            filepath=str(FIXTURES / "basic.xsi"),
            import_armatures=False,
        )
        self.assertEqual(result, {"FINISHED"})
        quad = bpy.data.objects["Quad"]
        bone = bpy.data.objects["Bone"]
        self.assertEqual(bone.type, "EMPTY")
        self.assertEqual(bone.empty_display_type, "ARROWS")
        self.assertIs(bone.parent, quad)
        self.assertEqual(len(quad.modifiers), 0)

    def test_import_materials_false(self):
        result = bpy.ops.import_scene.softimage(
            filepath=str(FIXTURES / "basic.xsi"),
            import_materials=False,
        )
        self.assertEqual(result, {"FINISHED"})
        self.assertEqual(len(bpy.data.materials), 0)

    def test_pic_textures_normal_specular_uvmap_multi_action_and_visibility(self):
        from io_scene_softimage import pic_image

        with tempfile.TemporaryDirectory() as tmp:
            pics = Path(tmp) / "Pictures"
            pics.mkdir()
            for name, rgb in (
                ("diff.pic", (255, 0, 0)),
                ("norm.pic", (128, 128, 255)),
                ("spec.pic", (200, 200, 200)),
            ):
                hdr = struct.pack(
                    ">If80s4sHHfHH",
                    pic_image.PIC_MAGIC,
                    3.5,
                    b"".ljust(80, b"\x00"),
                    b"PICT",
                    2,
                    2,
                    1.0,
                    3,
                    0,
                ) + struct.pack(">BBBB", 0, 8, 0, 0xE0)
                (pics / name).write_bytes(hdr + bytes(rgb) * 4)

            xsi = Path(tmp) / "scene.xsi"
            xsi.write_text(
                'xsi 0600txt 0032\n'
                'SI_MaterialLibrary MAT {\n'
                ' 1;\n'
                ' XSI_Material PBR {\n'
                '  XSI_Shader Phong { "Softimage.material-phong.1.0"; "diffuse.red"; "FLOAT"; 1.0; }\n'
                '  XSI_Shader Diff { "Softimage.OGL13Texture.1"; 0; 2; 1; "tspace_id"; "STRING"; "UV0"; "Texture"; "diff_img"; "IMAGE"; }\n'
                '  XSI_Shader Norm { "Softimage.OGL13Texture.1"; 0; 1; 1; "Texture"; "norm_img"; "IMAGE"; }\n'
                '  XSI_Shader Spec { "Softimage.OGL13Texture.1"; 0; 1; 1; "Texture"; "spec_img"; "IMAGE"; }\n'
                ' }\n'
                '}\n'
                'XSI_ImageLibrary {\n'
                ' 3;\n'
                ' XSI_Image diff_img { "Pictures\\\\diff.pic"; 2; 2; 3; 24; }\n'
                ' XSI_Image norm_img { "Pictures\\\\norm.pic"; 2; 2; 3; 24; }\n'
                ' XSI_Image spec_img { "Pictures\\\\spec.pic"; 2; 2; 3; 24; }\n'
                '}\n'
                'SI_Model MDL-Rig {\n'
                ' SI_Model MDL-Bone {\n'
                '  SI_Transform SRT { 1;1;1; 0;0;0; 0;0;0; }\n'
                ' }\n'
                ' SI_Model MDL-Box {\n'
                '  SI_Mesh MSH {\n'
                '   SI_Shape SHP { 2; "ORDERED"; 3; "POSITION"; 0;0;0; 1;0;0; 0;1;0; 3; "TEX_COORD_UV0"; 0;0; 1;0; 0;1; }\n'
                '   SI_PolygonList P { 1; "TEX_COORD_UV0"; "PBR"; 3; 3; 0; 1; 2; 0; 1; 2; }\n'
                '  }\n'
                '  SI_FCurve { "MDL-Box"; "POS-X"; "CUBIC"; 1; 5; 2; 1; 0; 0;0; 1;1; 10; 5; 1;1; 0;0; }\n'
                '  SI_FCurve { "MDL-Box"; "NODEVIS"; "CONSTANT"; 1; 1; 2; 1; 1; 10; 0; }\n'
                ' }\n'
                ' XSI_Mixer {\n'
                '  XSI_Action Walk { 0; 1; 0; SI_FCurve { "1"; "Bone.kine.local.rotx"; "LINEAR"; 1; 1; 1; 1; 30; } }\n'
                '  XSI_Action Idle { 0; 1; 0; SI_FCurve { "1"; "Bone.kine.local.rotx"; "LINEAR"; 1; 1; 1; 1; 90; } }\n'
                ' }\n'
                '}\n'
            )

            result = bpy.ops.import_scene.softimage(filepath=str(xsi))
            self.assertEqual(result, {"FINISHED"})

            mat = bpy.data.materials["PBR"]
            self.assertNotIn("softimage_missing_image", mat)
            node_types = {n.bl_idname for n in mat.node_tree.nodes}
            self.assertIn("ShaderNodeUVMap", node_types)
            self.assertIn("ShaderNodeNormalMap", node_types)
            tex_nodes = [n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeTexImage"]
            self.assertEqual(len(tex_nodes), 3)
            self.assertTrue(all(n.image.packed_file is not None for n in tex_nodes))

            # Both Walk and Idle clips exist on Box (Bone is not enveloped here so it remains an Empty)
            action_names = {a.name for a in bpy.data.actions}
            self.assertIn("Bone - Walk", action_names)
            self.assertIn("Bone - Idle", action_names)
            self.assertTrue(bpy.data.actions["Bone - Idle"].use_fake_user)

            # Cubic Bezier & visibility F-curves on Box
            box = bpy.data.objects["Box"]
            box_act = box.animation_data.action
            bag = box_act.layers[0].strips[0].channelbag(box.animation_data.action_slot)
            paths = {fc.data_path for fc in bag.fcurves}
            self.assertIn("hide_viewport", paths)
            self.assertIn("hide_render", paths)
            loc_fc = next(fc for fc in bag.fcurves if fc.data_path == "location" and fc.array_index == 0)
            self.assertEqual(loc_fc.keyframe_points[0].interpolation, "BEZIER")

    def test_armature_skinning_multi_clip_polymatricks_and_extrapolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            xsi = Path(tmp) / "rig_pivot.xsi"
            xsi.write_text(
                'xsi 0600txt 0032\n'
                'SI_Model MDL-Rig {\n'
                ' SI_Model MDL-RootBone {\n'
                '  XSI_Transform { 0;0;0; 0;0;0; 0; 1;1;1; 1; }\n'
                '  XSI_BasePose { 0;0;0; 0;0;0; 1;1;1; }\n'
                '  SI_IK_Root { 0; }\n'
                '  SI_Model MDL-ChildBone {\n'
                '   XSI_Transform { 0;2;0; 0;0;0; 0; 1;1;1; 1; }\n'
                '   XSI_BasePose { 0;2;0; 0;0;0; 1;1;1; }\n'
                '   SI_IK_Joint { 0; 2; }\n'
                '  }\n'
                ' }\n'
                ' SI_Model MDL-Skin {\n'
                '  SI_Mesh MSH {\n'
                '   SI_Shape SHP { 1; "ORDERED"; 3; "POSITION"; 0;0;0; 1;0;0; 0;2;0; }\n'
                '   SI_PolygonList P { 1; ""; ""; 3; 3; 0;1;2; }\n'
                '  }\n'
                ' }\n'
                ' SI_Model MDL-PivotBox {\n'
                '  XSI_Transform {\n'
                '   0;0;0; 0;0;0; 0; 1;1;1; 1;\n'
                '   XSI_Polymatricks {\n'
                '    XSI_Translate translate { 0; 0; 0; }\n'
                '    XSI_Translate rotatePivot { -2; 0; 0; }\n'
                '    XSI_Rotate rotationZ { 0; 0; 1; 0; SI_FCurve { "PivotBox"; "angle"; "LINEAR"; 1; 1; 2; 1; 0; 10; 90; XSI_Extrapolation { "CYCLE"; } } }\n'
                '    XSI_Translate rotatePivotInverse { 2; 0; 0; }\n'
                '   }\n'
                '  }\n'
                ' }\n'
                ' XSI_Mixer {\n'
                '  XSI_Action Walk { 0; 1; 0; SI_FCurve { "1"; "ChildBone.kine.local.rotz"; "LINEAR"; 1; 1; 2; 1; 0; 10; 45; } }\n'
                '  XSI_Action Idle { 0; 1; 0; SI_FCurve { "1"; "ChildBone.kine.local.rotz"; "LINEAR"; 1; 1; 2; 1; 0; 10; -30; } }\n'
                ' }\n'
                '}\n'
                'SI_EnvelopeList {\n'
                ' 2;\n'
                ' SI_Envelope E1 { "MDL-Skin"; "MDL-RootBone"; 2; 0; 100; 1; 100; }\n'
                ' SI_Envelope E2 { "MDL-Skin"; "MDL-ChildBone"; 1; 2; 100; }\n'
                '}\n'
            )
            result = bpy.ops.import_scene.softimage(filepath=str(xsi))
            self.assertEqual(result, {"FINISHED"})

            arm = bpy.data.objects["Rig_Armature"]
            self.assertEqual(arm.type, "ARMATURE")
            self.assertIn("RootBone", arm.data.bones)
            self.assertIn("ChildBone", arm.data.bones)
            self.assertEqual(arm.data.bones["ChildBone"].parent, arm.data.bones["RootBone"])

            skin = bpy.data.objects["Skin"]
            arm_mods = [m for m in skin.modifiers if m.type == "ARMATURE"]
            self.assertEqual(len(arm_mods), 1)
            self.assertEqual(arm_mods[0].object, arm)

            action_names = {a.name for a in bpy.data.actions}
            self.assertIn("Rig_Armature - Walk", action_names)
            self.assertIn("Rig_Armature - Idle", action_names)
            self.assertTrue(bpy.data.actions["Rig_Armature - Idle"].use_fake_user)

            # PivotBox rotated 90 deg around (-2, 0, 0) in Softimage XY plane -> non-zero translation
            pbox = bpy.data.objects["PivotBox"]
            p_act = pbox.animation_data.action
            bag = p_act.layers[0].strips[0].channelbag(pbox.animation_data.action_slot)
            loc_x = next(fc for fc in bag.fcurves if fc.data_path == "location" and fc.array_index == 0)
            self.assertEqual(len(loc_x.modifiers), 1)
            self.assertEqual(loc_x.modifiers[0].type, "CYCLES")
            self.assertEqual(loc_x.modifiers[0].mode_after, "REPEAT")
            self.assertAlmostEqual(loc_x.keyframe_points[0].co[1], 0.0, places=4)
            self.assertAlmostEqual(loc_x.keyframe_points[1].co[1], -2.0, places=4)

    def test_native_fallback_torus_and_platonics(self):
        from types import SimpleNamespace
        from io_scene_softimage import native_import
        from io_scene_softimage.native_scn import scene as scn_mod

        specs = [
            ("torus", {"radius": 6.0, "sectionradius": 1.5, "subdivu": 12, "subdivv": 6}, 72),
            ("tetrahedron", {"radius": 4.0}, 4),
            ("octahedron", {"radius": 4.0}, 8),
            ("dodecahedron", {"radius": 4.0}, 12),
        ]
        for kind, params, expected_faces in specs:
            so = scn_mod.SceneObject(f"Test_{kind}")
            so.kind = "polymsh"
            so.generator = {"type": kind, "params": params, "ops": []}
            obj = native_import._fallback_primitive(so)
            self.assertIsNotNone(obj, kind)
            self.assertEqual(len(obj.data.polygons), expected_faces, kind)
            bpy.data.objects.remove(obj, do_unlink=True)

    def test_binary_dotxsi_operator_import(self):
        payload = (FIXTURES / "basic.xsi").read_bytes().split(b"\n", 1)[1]
        compressed = zlib.compress(payload)
        chunk = struct.pack("<II", len(payload), len(compressed)) + compressed
        with tempfile.NamedTemporaryFile(suffix=".xsi") as stream:
            stream.write(b"xsi 0360bin 0032\n" + chunk)
            stream.flush()
            result = bpy.ops.import_scene.softimage(filepath=stream.name)
            self.assertEqual(result, {"FINISHED"})
            self.assertIn("Quad", bpy.data.objects)
            self.assertIn("Quad_Armature", bpy.data.objects)

    def test_native_armature_and_fcurve_import(self):
        from io_scene_softimage import native_import
        from io_scene_softimage.native_scn import fcurve as scn_fcurve, scene as scn_mod

        class FakeScene:
            path = "/tmp/fake_rig.scn"
            materials = {}
            shaders = {}
            warnings = []

            def __init__(self, roots):
                self.roots = roots
                self.objects = [n for r in roots for n in r.walk()]

        def make_native_rig():
            root_so = scn_mod.SceneObject("SkelRoot")
            root_so.kind = "root"
            bone_so = scn_mod.SceneObject("UpperBone")
            bone_so.kind = "bone"
            bone_so.bone_length = 2.0
            eff_so = scn_mod.SceneObject("ChainEff")
            eff_so.kind = "eff"
            eff_so.local.pos = [2.0, 0.0, 0.0]

            root_so.children = [bone_so, eff_so]
            bone_so.parent = root_so
            eff_so.parent = root_so

            prop_so = scn_mod.SceneObject("PropNull")
            prop_so.kind = "null"
            prop_so.local.pos = [1.0, 0.0, 0.0]
            prop_so.fcurves = [
                scn_fcurve.FCurve(
                    "pos",
                    0,
                    scn_fcurve.INTERP_LINEAR,
                    [
                        scn_fcurve.FCurveKey(0.0, 1.0, 0.0, 1.0, 0.0, 1.0, scn_fcurve.INTERP_LINEAR),
                        scn_fcurve.FCurveKey(1.0, 4.0, 1.0, 4.0, 1.0, 4.0, scn_fcurve.INTERP_LINEAR),
                    ],
                )
            ]
            bone_so.fcurves = [
                scn_fcurve.FCurve(
                    "rot",
                    2,
                    scn_fcurve.INTERP_CUBIC,
                    [
                        scn_fcurve.FCurveKey(0.0, 0.0, -0.1, 0.0, 0.1, 0.0, scn_fcurve.INTERP_CUBIC),
                        scn_fcurve.FCurveKey(0.5, 45.0, 0.4, 45.0, 0.6, 45.0, scn_fcurve.INTERP_CUBIC),
                    ],
                )
            ]
            return FakeScene([root_so, prop_so])

        sc1 = make_native_rig()
        native_import.build(
            bpy.context,
            sc1,
            lambda *_a, **_kw: None,
            use_collection=False,
            import_materials=False,
            import_animation=True,
            import_armatures=True,
        )
        arm = bpy.data.objects["SkelRoot"]
        self.assertEqual(arm.type, "ARMATURE")
        self.assertEqual(set(arm.data.bones.keys()), {"SkelRoot", "UpperBone", "ChainEff"})
        self.assertEqual(arm.data.bones["UpperBone"].parent, arm.data.bones["SkelRoot"])
        arm_bag = arm.animation_data.action.layers[0].strips[0].channelbag(arm.animation_data.action_slot)
        self.assertTrue(any(fc.data_path == 'pose.bones["UpperBone"].rotation_euler' for fc in arm_bag.fcurves))
        prop = bpy.data.objects["PropNull"]
        prop_bag = prop.animation_data.action.layers[0].strips[0].channelbag(prop.animation_data.action_slot)
        loc_x = next(fc for fc in prop_bag.fcurves if fc.data_path == "location" and fc.array_index == 0)
        self.assertAlmostEqual(loc_x.keyframe_points[-1].co[1], 4.0, places=4)

        # Now import with import_armatures=False: skeleton stays empties, object animation still runs
        bpy.ops.wm.read_factory_settings(use_empty=True)
        sc2 = make_native_rig()
        native_import.build(
            bpy.context,
            sc2,
            lambda *_a, **_kw: None,
            use_collection=False,
            import_materials=False,
            import_animation=True,
            import_armatures=False,
        )
        self.assertEqual(bpy.data.objects["SkelRoot"].type, "EMPTY")
        self.assertEqual(bpy.data.objects["UpperBone"].type, "EMPTY")
        self.assertIsNotNone(bpy.data.objects["UpperBone"].animation_data.action)

    def test_native_neutral_pose_and_visual_bone_axis_alignment(self):
        from mathutils import Vector
        from io_scene_softimage import native_import
        from io_scene_softimage.native_scn import fcurve as scn_fcurve, scene as scn_mod

        class FakeScene:
            path = "/tmp/fake_neutral.scn"
            materials = {}
            shaders = {}
            warnings = []

            def __init__(self, roots):
                self.roots = roots
                self.objects = [n for r in roots for n in r.walk()]

        root_so = scn_mod.SceneObject("SkelRoot")
        root_so.kind = "root"
        root_so.neutral.pos = [0.0, 2.0, 0.0]
        root_so.neutral.quat = [0.0, 0.0, 0.0, 0.0]

        bone_so = scn_mod.SceneObject("UpperBone")
        bone_so.kind = "bone"
        bone_so.bone_length = 2.0
        eff_so = scn_mod.SceneObject("ChainEff")
        eff_so.kind = "eff"
        eff_so.local.pos = [2.0, 0.0, 0.0]

        root_so.children = [bone_so, eff_so]
        bone_so.parent = root_so
        eff_so.parent = root_so
        bone_so.fcurves = [
            scn_fcurve.FCurve(
                "rot",
                2,
                scn_fcurve.INTERP_LINEAR,
                [
                    scn_fcurve.FCurveKey(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, scn_fcurve.INTERP_LINEAR),
                    scn_fcurve.FCurveKey(1.0, 45.0, 1.0, 45.0, 1.0, 45.0, scn_fcurve.INTERP_LINEAR),
                ],
            )
        ]

        native_import.build(
            bpy.context,
            FakeScene([root_so]),
            lambda *_a, **_kw: None,
            use_collection=False,
            import_materials=False,
            import_animation=True,
            import_armatures=True,
        )
        arm = bpy.data.objects["SkelRoot"]
        bpy.context.scene.frame_set(0)
        bpy.context.view_layer.update()
        upper_pb = arm.pose.bones["UpperBone"]
        # Neutral Y=2.0 in Softimage maps to Z=2.0 in Blender; bone extends along Softimage +X -> Blender +X
        self.assertAlmostEqual(upper_pb.head.z, 2.0, places=4)
        bone_dir = (upper_pb.tail - upper_pb.head).normalized()
        self.assertGreater(bone_dir.dot(Vector((1.0, 0.0, 0.0))), 0.999)

    def test_missing_texture_black_fallback_and_vertex_color_wiring(self):
        with tempfile.TemporaryDirectory() as tmp:
            xsi = Path(tmp) / "vcol_and_missing.xsi"
            xsi.write_text(
                'xsi 0600txt 0032\n'
                'SI_MaterialLibrary MAT {\n'
                ' 2;\n'
                ' XSI_Material BlackMissing {\n'
                '  XSI_Shader Phong { "Softimage.material-phong.1.0"; "diffuse.red"; "FLOAT"; 0.0; "diffuse.green"; "FLOAT"; 0.0; "diffuse.blue"; "FLOAT"; 0.0; }\n'
                '  XSI_Shader Diff { "Softimage.OGL13Texture.1"; 0; 1; 1; "Texture"; "missing_tex"; "IMAGE"; }\n'
                ' }\n'
                ' XSI_Material VColMat {\n'
                '  XSI_Shader Phong { "Softimage.material-phong.1.0"; "diffuse.red"; "FLOAT"; 0.0; "diffuse.green"; "FLOAT"; 0.0; "diffuse.blue"; "FLOAT"; 0.0; }\n'
                '  XSI_Shader Diff { "Softimage.OGL13Texture.1"; 0; 1; 1; "Texture"; "missing_vcol_tex"; "IMAGE"; }\n'
                ' }\n'
                '}\n'
                'XSI_ImageLibrary {\n'
                ' 2;\n'
                ' XSI_Image missing_tex { "nonexistent_a.jpg"; 8; 8; 3; 24; }\n'
                ' XSI_Image missing_vcol_tex { "nonexistent_b.bmp"; 8; 8; 3; 24; }\n'
                '}\n'
                'SI_Model MDL-Plain {\n'
                ' SI_Mesh M1 {\n'
                '  SI_Shape S1 { 1; "ORDERED"; 3; "POSITION"; 0;0;0; 1;0;0; 0;1;0; }\n'
                '  SI_PolygonList P1 { 1; ""; "BlackMissing"; 3; 3; 0;1;2; }\n'
                ' }\n'
                '}\n'
                'SI_Model MDL-Painted {\n'
                ' XSI_Mesh M2 {\n'
                '  XSI_Shape S2 {\n'
                '   "ORDERED";\n'
                '   XSI_SubComponentAttributeList { "POSITION"; "FLOAT3"; 3; 0;0;0; 1;0;0; 0;1;0; }\n'
                '   XSI_SubComponentAttributeList Vertex_Color { "COLOR"; "FLOAT4"; 3; 1;0;0;1; 0;1;0;1; 0;0;1;1; }\n'
                '  }\n'
                '  XSI_VertexList { 1; "position"; 3; 0; 1; 2; }\n'
                '  XSI_PolygonList P2 { 1; "Vertex_Color"; "VColMat"; 3; 1; 3; 0;0; 1;1; 2;2; }\n'
                ' }\n'
                '}\n'
            )
            res = bpy.ops.import_scene.softimage(filepath=str(xsi))
            self.assertEqual(res, {"FINISHED"})

            plain_mat = bpy.data.materials["BlackMissing"]
            plain_bsdf = next(n for n in plain_mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
            self.assertGreater(plain_bsdf.inputs["Base Color"].default_value[0], 0.7)

            vcol_mat = bpy.data.materials["VColMat"]
            vcol_nodes = [n for n in vcol_mat.node_tree.nodes if n.bl_idname == "ShaderNodeVertexColor"]
            self.assertEqual(len(vcol_nodes), 1)
            self.assertEqual(vcol_nodes[0].layer_name, "Vertex_Color")
            vcol_bsdf = next(n for n in vcol_mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled")
            self.assertTrue(vcol_bsdf.inputs["Base Color"].is_linked)

    def test_native_envelope_skinning_and_pose_constraint(self):
        from io_scene_softimage import native_import
        from io_scene_softimage.native_scn import envelope as scn_env, fcurve as scn_fcurve, mesh as scn_mesh, scene as scn_mod

        class FakeScene:
            path = "/tmp/fake_env.scn"
            materials = {}
            shaders = {}

            def __init__(self, roots):
                self.roots = roots
                self.objects = [n for r in roots for n in r.walk()]

        root_so = scn_mod.SceneObject("RigRoot")
        root_so.kind = "root"
        bone_so = scn_mod.SceneObject("RigBone")
        bone_so.kind = "bone"
        bone_so.bone_length = 2.0
        eff_so = scn_mod.SceneObject("RigEff")
        eff_so.kind = "eff"
        eff_so.local.pos = [2.0, 0.0, 0.0]
        root_so.children = [bone_so, eff_so]
        bone_so.parent = root_so
        eff_so.parent = root_so
        bone_so.fcurves = [
            scn_fcurve.FCurve(
                "rot",
                2,
                scn_fcurve.INTERP_LINEAR,
                [
                    scn_fcurve.FCurveKey(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, scn_fcurve.INTERP_LINEAR),
                    scn_fcurve.FCurveKey(1.0, 90.0, 1.0, 90.0, 1.0, 90.0, scn_fcurve.INTERP_LINEAR),
                ],
            )
        ]

        def_so = scn_mod.SceneObject("DefNull")
        def_so.kind = "null"
        def_so.glob.pos = [0.0, 0.5, 0.0]
        def_so.glob.rot = [0.0, 0.0, 15.0]
        cns_off = scn_mod.Transform()
        cns_off.pos = [0.0, 0.5, 0.0]
        cns_off.rot = [0.0, 0.0, 15.0]
        def_so.pose_constraint = scn_env.PoseConstraint(bone_so, cns_off, active=True, blend=1.0)

        bind_tr = scn_mod.Transform()
        bind_tr.pos = [0.0, 0.0, 0.0]
        bind_tr.rot = [0.0, 0.0, 0.0]
        bind_tr.scl = [1.0, 1.0, 1.0]

        mesh_so = scn_mod.SceneObject("SkinQuad")
        mesh_so.kind = "polymsh"
        mesh_so.ops = ["envelopop"]
        mesh_so.mesh = scn_mesh.Mesh(
            points=[(-0.5, 0.0, -0.5), (0.5, 0.0, -0.5), (0.5, 1.0, 0.5), (-0.5, 1.0, 0.5)],
            counts=[4],
            polygons=[[0, 1, 2, 3]],
            edges_ok=True,
        )
        mesh_so.envelope = scn_env.Envelope(
            [scn_env.Deformer(def_so, bind_tr, [(0, 1.0), (1, 1.0), (2, 1.0), (3, 1.0)])]
        )

        native_import.build(
            bpy.context,
            FakeScene([root_so, def_so, mesh_so]),
            lambda *_a, **_kw: None,
            use_collection=False,
            import_materials=False,
            import_animation=True,
            import_armatures=True,
        )

        skin_obj = bpy.data.objects["SkinQuad"]
        self.assertNotIn("softimage_unapplied_operators", skin_obj)
        self.assertEqual(len(skin_obj.vertex_groups), 1)
        arm_mods = [m for m in skin_obj.modifiers if m.type == "ARMATURE"]
        self.assertEqual(len(arm_mods), 1)
        def_arm = bpy.data.objects["DefNull"]
        self.assertIs(arm_mods[0].object, def_arm)
        self.assertEqual(skin_obj.vertex_groups[0].name, next(iter(def_arm.pose.bones.keys())))
        def_pb = def_arm.pose.bones[skin_obj.vertex_groups[0].name]
        self.assertTrue(any(c.type == "COPY_TRANSFORMS" for c in def_pb.constraints))

        bpy.context.scene.frame_set(0)
        bpy.context.view_layer.update()
        deps = bpy.context.evaluated_depsgraph_get()
        eval0 = skin_obj.evaluated_get(deps)
        v0 = eval0.to_mesh().vertices[2].co.copy()
        eval0.to_mesh_clear()

        bpy.context.scene.frame_set(int(round(scn_fcurve.DEFAULT_FPS)))
        bpy.context.view_layer.update()
        deps = bpy.context.evaluated_depsgraph_get()
        eval1 = skin_obj.evaluated_get(deps)
        v1 = eval1.to_mesh().vertices[2].co.copy()
        eval1.to_mesh_clear()
        self.assertGreater((v1 - v0).length, 0.5)


if __name__ == "__main__":
    result = unittest.main(
        argv=[__file__],
        exit=False,
        verbosity=2,
    ).result
    sys.exit(0 if result.wasSuccessful() else 1)
