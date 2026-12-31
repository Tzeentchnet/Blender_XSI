# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

from pathlib import Path
import struct
import tempfile
import unittest
import zlib

from io_scene_softimage import dotxsi


FIXTURES = Path(__file__).parent / "fixtures"


class DotXSITests(unittest.TestCase):
    def test_parses_mesh_hierarchy_materials_envelopes_and_animation(self):
        scene = dotxsi.load(FIXTURES / "basic.xsi")

        self.assertEqual(scene.format_version, "0360")
        self.assertEqual(scene.name, "Example")
        self.assertEqual((scene.frame_start, scene.frame_end, scene.frame_rate), (1, 10, 24))
        self.assertEqual(scene.coordinate_system, (1, 0, 1, 0, 2, 5))
        self.assertEqual(scene.images["checker_image"], "checker.png")

        material = scene.materials["DefaultLib.Red"]
        self.assertEqual(material.diffuse, (0.8, 0.1, 0.05, 1.0))
        self.assertEqual(material.image, "checker_image")

        quad = scene.objects[0]
        self.assertEqual(quad.name, "Quad")
        self.assertEqual(quad.transform.position, (1.0, 2.0, 3.0))
        self.assertEqual(quad.children[0].kind, "BONE")
        self.assertEqual(len(quad.animation), 1)
        self.assertEqual(quad.animation[0].keys, [(1.0, 1.0), (10.0, 5.0)])

        mesh = quad.mesh
        self.assertIsNotNone(mesh)
        assert mesh is not None
        self.assertEqual(mesh.polygons, [[0, 1, 2, 3]])
        self.assertEqual(len(mesh.corner_normals), 4)
        self.assertEqual(mesh.uv_layers["UV0"], [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)])
        self.assertEqual(len(mesh.color_layers["COLOR"]), 4)
        self.assertEqual(mesh.face_materials, ["DefaultLib.Red"])
        self.assertEqual(mesh.envelope_weights["Bone"], [(0, 1.0), (1, 0.5)])

        self.assertEqual(scene.objects[1].kind, "CAMERA")
        self.assertEqual(scene.objects[2].kind, "LIGHT")
        self.assertEqual(scene.objects[2].light.intensity, 2.0)
        self.assertEqual(scene.warnings, [])

    def test_accepts_bom_comments_and_semicolons(self):
        scene = dotxsi.loads(
            "\ufeffxsi 0300txt 0064\n"
            "# comment\n"
            "SI_Scene Test { \"FRAMES\"; 0; 1; 30; }\n"
        )
        self.assertEqual(scene.float_bits, 64)
        self.assertEqual(scene.frame_rate, 30)

    def test_binary_dotxsi_zlib_variants_and_corrupt_rejection(self):
        payload = (FIXTURES / "basic.xsi").read_bytes().split(b"\n", 1)[1]
        compressed = zlib.compress(payload)

        # 1. Whole-stream raw zlib after newline
        scene_raw = dotxsi.load_bytes(b"xsi 0300bin 0032\n" + compressed)
        self.assertEqual(scene_raw.format_version, "0300")
        self.assertEqual(scene_raw.encoding, "bin")
        self.assertEqual(scene_raw.objects[0].name, "Quad")

        # 2. 4-byte uncompressed length prefix without newline
        scene_prefixed = dotxsi.load_bytes(
            b"xsi 0300bin 0032" + struct.pack("<I", len(payload)) + compressed
        )
        self.assertEqual(len(scene_prefixed.objects[0].mesh.polygons), 1)

        # 3. Multi-chunk (uncomp_len, comp_len) as in CBINFilter
        mid = len(payload) // 2
        chunks = [payload[:mid], payload[mid:]]
        body_uncomp_first = b"".join(
            struct.pack("<II", len(ch), len(zlib.compress(ch))) + zlib.compress(ch)
            for ch in chunks
        )
        scene_cbin = dotxsi.load_bytes(b"xsi 0360bin 0032\n" + body_uncomp_first)
        self.assertEqual(scene_cbin.materials["DefaultLib.Red"].image, "checker_image")

        # 4. Multi-chunk (comp_len, uncomp_len)
        body_comp_first = b"".join(
            struct.pack("<II", len(zlib.compress(ch)), len(ch)) + zlib.compress(ch)
            for ch in chunks
        )
        scene_comp_first = dotxsi.load_bytes(b"xsi 0500bin 0032\r\n" + body_comp_first)
        self.assertEqual(scene_comp_first.objects[0].mesh.polygons, [[0, 1, 2, 3]])

        # 5. Multi-chunk (comp_len,) and dotxsi.load from disk
        body_4b = b"".join(
            struct.pack("<I", len(zlib.compress(ch))) + zlib.compress(ch)
            for ch in chunks
        )
        with tempfile.NamedTemporaryFile(suffix=".xsi") as stream:
            stream.write(b"xsi 0600bin 0032\n" + body_4b)
            stream.flush()
            hdr = dotxsi.read_header(stream.name)
            self.assertEqual((hdr.version, hdr.encoding), ("0600", "bin"))
            scene_disk = dotxsi.load(stream.name)
            self.assertEqual(scene_disk.objects[2].kind, "LIGHT")

        # 6. Empty / corrupt binary payload still raises an actionable DotXSIError
        with self.assertRaisesRegex(dotxsi.DotXSIError, "Re-export.*ASCII"):
            dotxsi.loads("xsi 0360bin 0032\n")
        with self.assertRaisesRegex(dotxsi.DotXSIError, "Could not decompress binary"):
            dotxsi.load_bytes(b"xsi 0360bin 0032\nnot-compressed-data")

    def test_rejects_truncated_polygon_data(self):
        text = (
            "xsi 0360txt 0032\n"
            "SI_Model MDL-Bad {\n"
            " SI_Mesh MSH-Bad {\n"
            "  SI_Shape SHP-Bad { 1; \"ORDERED\"; 3; \"POSITION\";"
            " 0;0;0; 1;0;0; 0;1;0; }\n"
            "  SI_PolygonList Bad { 1; \"\"; \"\"; 3; 3; 0; 1; }\n"
            " }\n"
            "}\n"
        )
        with self.assertRaisesRegex(dotxsi.DotXSIError, "truncated"):
            dotxsi.loads(text)

    def test_reads_crosswalk_transform_and_camera_templates(self):
        transform_values = [
            1, 2, 3,
            10, 20, 30,
            5,
            2, 3, 4,
            1,
        ] + [0] * 21 + [0, 0, 0, 0, 0, 0, 1, 1, 1, 0, 0, 0]
        self.assertEqual(len(transform_values), 44)
        body = ";".join(str(value) for value in transform_values)
        scene = dotxsi.loads(
            "xsi 0500txt 0032\n"
            f"XSI_Model Model {{ XSI_Transform Transform {{ {body}; }} }}\n"
            "XSI_Camera Camera { 0; 1.777777; 45; 1; 1; 10; 5; 0.25; 500; "
            "0; 1.4; 0.8; 0; 0; }\n"
        )
        model, camera = scene.objects
        self.assertEqual(model.transform.position, (1.0, 2.0, 3.0))
        self.assertEqual(model.transform.rotation, (10.0, 20.0, 30.0))
        self.assertEqual(model.transform.rotation_order, "ZYX")
        self.assertEqual(model.transform.scale, (2.0, 3.0, 4.0))
        self.assertEqual(camera.camera.projection, "PERSP")
        self.assertEqual(camera.camera.field_of_view, 45.0)
        self.assertEqual(camera.camera.near, 0.25)
        self.assertEqual(camera.camera.far, 500.0)

    def test_read_header_identifies_native_scene(self):
        with tempfile.NamedTemporaryFile(suffix=".xsi") as stream:
            stream.write(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
            stream.flush()
            with self.assertRaisesRegex(dotxsi.DotXSIError, "native Softimage"):
                dotxsi.read_header(stream.name)

    def test_nested_model_fcurves_not_duplicated_or_stolen(self):
        scene = dotxsi.loads(
            "xsi 0360txt 0032\n"
            "SI_Model MDL-Parent {\n"
            " SI_Model MDL-Child {\n"
            '  SI_FCurve { ""; "POS-X"; "LINEAR"; 1; 2; 1; 1; 5; }\n'
            '  SI_FCurve { "MDL-Child"; "POS-Y"; "LINEAR"; 1; 2; 1; 1; 7; }\n'
            " }\n"
            "}\n"
        )
        parent = scene.objects[0]
        child = parent.children[0]
        self.assertEqual(parent.animation, [])
        self.assertEqual(len(child.animation), 2)
        self.assertEqual([c.channel for c in child.animation], ["POS-X", "POS-Y"])

    def test_material_transparency_rgb_refract_inuse_and_shader_params(self):
        scene = dotxsi.loads(
            "xsi 0360txt 0032\n"
            "SI_MaterialLibrary MATLIB {\n"
            " 3;\n"
            " XSI_Material OpaqueMat {\n"
            "  XSI_Shader Phong {\n"
            '   "Softimage.material-phong.1.0";\n'
            '   "diffuse.red"; "FLOAT"; 0.5;\n'
            '   "transparency.red"; "FLOAT"; 0.0;\n'
            '   "transparency.green"; "FLOAT"; 0.0;\n'
            '   "transparency.blue"; "FLOAT"; 0.0;\n'
            '   "transparency.alpha"; "FLOAT"; 1.0;\n'
            "  }\n"
            " }\n"
            " XSI_Material DisabledTransMat {\n"
            "  XSI_Shader Phong {\n"
            '   "Softimage.material-phong.1.0";\n'
            '   "refract_inuse"; "BOOLEAN"; 0;\n'
            '   "transparency.red"; "FLOAT"; 0.8;\n'
            '   "transparency.green"; "FLOAT"; 0.8;\n'
            '   "transparency.blue"; "FLOAT"; 0.8;\n'
            "  }\n"
            " }\n"
            " XSI_Material ActiveTransMat {\n"
            "  XSI_Shader Phong {\n"
            '   "Softimage.material-phong.1.0";\n'
            '   "refract_inuse"; "BOOLEAN"; 1;\n'
            '   "transparency.red"; "FLOAT"; 0.75;\n'
            "  }\n"
            " }\n"
            "}\n"
        )
        opaque = scene.materials["OpaqueMat"]
        self.assertEqual(opaque.alpha, 1.0)
        self.assertNotIn("Softimage.material-phong.1.0", opaque.parameters)
        self.assertEqual(scene.materials["DisabledTransMat"].alpha, 1.0)
        self.assertAlmostEqual(scene.materials["ActiveTransMat"].alpha, 0.25)

    def test_si_material_and_texture2d(self):
        scene = dotxsi.loads(
            "xsi 0300txt 0032\n"
            "SI_MaterialLibrary MATLIB {\n"
            " 1;\n"
            " SI_Material LegacyMat {\n"
            "  0.2; 0.4; 0.6; 0.9;\n"
            "  14.0;\n"
            "  0.1; 0.2; 0.3;\n"
            "  0.5; 0.0; 0.0;\n"
            '  SI_Texture2D Tex { "brick.png"; 3; 1; 1; }\n'
            " }\n"
            "}\n"
        )
        mat = scene.materials["LegacyMat"]
        self.assertEqual(mat.shader, "SI_Material")
        self.assertEqual(mat.diffuse, (0.2, 0.4, 0.6, 0.9))
        self.assertAlmostEqual(mat.alpha, 0.9)
        self.assertAlmostEqual(mat.roughness, (2.0 / 16.0) ** 0.5)
        self.assertEqual(mat.specular, (0.1, 0.2, 0.3))
        self.assertEqual(mat.emission, (0.5, 0.0, 0.0))
        self.assertEqual(mat.emission_strength, 1.0)
        self.assertEqual(mat.image, "brick.png")

    def test_partial_uv_color_normal_alignment_and_triangle_lists(self):
        scene = dotxsi.loads(
            "xsi 0360txt 0032\n"
            "SI_Model MDL-Mixed {\n"
            " SI_Mesh MSH-Mixed {\n"
            "  SI_Shape SHP {\n"
            '   4; "ORDERED";\n'
            '   4; "POSITION"; 0;0;0; 1;0;0; 1;1;0; 0;1;0;\n'
            '   1; "NORMAL"; 0; 1; 0;\n'
            '   1; "COLOR"; 1; 0; 0; 1;\n'
            '   2; "TEX_COORD_UV0"; "Proj"; 0.25;0.25; 0.75;0.75;\n'
            "  }\n"
            '  SI_TriangleList First { 1; ""; "MatA"; 0; 1; 2; }\n'
            '  XSI_TriangleList Second { "NORMAL|COLOR|TEX_COORD_UV0"; "MatB"; 1; 0; 2; 3; 0;0;0; 0;0;0; 0;1;1; }\n'
            '  SI_PolygonList Third { 1; ""; "MatA"; 3; 3; 0; 1; 3; }\n'
            " }\n"
            "}\n"
        )
        mesh = scene.objects[0].mesh
        assert mesh is not None
        self.assertEqual(len(mesh.polygons), 3)
        self.assertEqual(mesh.face_materials, ["MatA", "MatB", "MatA"])
        self.assertEqual(len(mesh.corner_normals), 9)
        self.assertEqual(len(mesh.color_layers["COLOR"]), 9)
        self.assertEqual(len(mesh.uv_layers["UV0"]), 9)
        self.assertEqual(mesh.uv_layers["UV0"][:3], [(0.0, 0.0)] * 3)
        self.assertEqual(mesh.uv_layers["UV0"][3:6], [(0.25, 0.25), (0.75, 0.75), (0.75, 0.75)])
        self.assertEqual(mesh.uv_layers["UV0"][6:9], [(0.0, 0.0)] * 3)

    def test_envelope_percentage_normalization_scales_all_weights(self):
        scene = dotxsi.loads(
            "xsi 0360txt 0032\n"
            "SI_Model MDL-Mesh {\n"
            " SI_Mesh MSH {\n"
            '  SI_Shape SHP { 1; "ORDERED"; 2; "POSITION"; 0;0;0; 1;0;0; }\n'
            '  SI_PolygonList P { 0; ""; ""; 0; }\n'
            " }\n"
            "}\n"
            "SI_EnvelopeList {\n"
            " 2;\n"
            ' SI_Envelope E1 { "MDL-Mesh"; "BoneA"; 2; 0; 100; 1; 0.5; }\n'
            ' SI_Envelope E2 { "MDL-Mesh"; "BoneB"; 1; 1; 0.25; }\n'
            "}\n"
        )
        weights = scene.objects[0].mesh.envelope_weights
        self.assertEqual(weights["BoneA"], [(0, 1.0), (1, 0.005)])
        self.assertEqual(weights["BoneB"], [(1, 0.0025)])

    def test_fcurve_nbkeyvalues_excluding_frame(self):
        scene = dotxsi.loads(
            "xsi 0360txt 0032\n"
            "SI_Model MDL-Anim {\n"
            ' SI_FCurve { "MDL-Anim"; "POS-X"; "LINEAR"; 1; 1; 2; 1; 2.5; 10; 7.5; }\n'
            ' SI_FCurve { "MDL-Anim"; "POS-Y"; "CUBIC"; 1; 5; 2; 1; 3.0; 0;0;0;0; 10; 9.0; 0;0;0;0; }\n'
            "}\n"
        )
        anim = scene.objects[0].animation
        self.assertEqual(anim[0].keys, [(1.0, 2.5), (10.0, 7.5)])
        self.assertEqual(anim[1].keys, [(1.0, 3.0, 0.0, 0.0, 0.0, 0.0), (10.0, 9.0, 0.0, 0.0, 0.0, 0.0)])

    def test_preserves_model_name_and_reads_camera_fov_type(self):
        scene = dotxsi.loads(
            "xsi 0500txt 0032\n"
            "SI_Model MDL-MainCam {\n"
            " XSI_Camera Camera { 0; 1.77; 40; 0; 1; 10; 5; 0.1; 100; 0; 1; 1; 0; 0; }\n"
            "}\n"
            "SI_Model MDL-MainLight {\n"
            " SI_Light Light { 0; 1;1;1; 2;3;4; }\n"
            "}\n"
            "SI_Model MDL-MainNull {\n"
            " SI_Null Null { 1; 1; }\n"
            "}\n"
        )
        cam, light, null = scene.objects
        self.assertEqual(cam.name, "MainCam")
        self.assertEqual(cam.camera.fov_type, "VERTICAL")
        self.assertEqual(light.name, "MainLight")
        self.assertEqual(null.name, "MainNull")

    def test_load_cr_only_and_cp1252_undefined_bytes(self):
        with tempfile.NamedTemporaryFile(suffix=".xsi") as stream:
            stream.write(
                b"xsi 0360txt 0032\r"
                b'SI_Scene "Bad\x81Name" { "FRAMES"; 1; 10; 24; }\r'
            )
            stream.flush()
            scene = dotxsi.load(stream.name)
            self.assertEqual(scene.frame_rate, 24.0)
            self.assertIn("Bad\ufffdName", scene.name)
            self.assertTrue(any("Windows-1252" in w for w in scene.warnings))

    def test_dotxsi_60_interleaved_mesh_attributes_and_camera_radians(self):
        scene = dotxsi.loads(
            "xsi 0600txt 0032\n"
            "SI_Model MDL-Persp {\n"
            ' XSI_Camera { 0; 1.3333; 0.660595; 1; 1; 7.5; 29.25; 0.1; 1000; 1; 1.4; 1.06; 0; 0; XSI_CameraFocalLength { 35; } }\n'
            "}\n"
            "SI_Model MDL-Cube {\n"
            " XSI_Mesh MSH-Cube {\n"
            "  XSI_Shape SHP-Cube {\n"
            '   "ORDERED";\n'
            '   XSI_SubComponentAttributeList { "POSITION"; "FLOAT3"; 4; 0;0;0; 1;0;0; 1;1;0; 0;1;0; }\n'
            '   XSI_SubComponentAttributeList Norm { "NORMAL"; "FLOAT3"; 1; 0;0;1; }\n'
            '   XSI_SubComponentAttributeList UVSet { "TEXCOORD"; "FLOAT2"; 4; 0;0; 1;0; 1;1; 0;1; }\n'
            '   XSI_SubComponentAttributeList VCol { "COLOR"; "FLOAT4"; 1; 0.2;0.4;0.6;1.0; }\n'
            "  }\n"
            '  XSI_VertexList { 1; "position"; 4; 0; 1; 2; 3; }\n'
            '  XSI_PolygonList Poly {\n'
            '   3; "UVSet"; "Norm"; "VCol"; "lambert1"; 4; 1;\n'
            "   4; 0;0;0;0; 1;1;0;0; 2;2;0;0; 3;3;0;0;\n"
            "  }\n"
            " }\n"
            "}\n"
        )
        cam, cube = scene.objects
        self.assertAlmostEqual(cam.camera.field_of_view, 37.849, places=2)
        mesh = cube.mesh
        assert mesh is not None
        self.assertEqual(mesh.polygons, [[0, 1, 2, 3]])
        self.assertEqual(mesh.corner_normals, [(0.0, 0.0, 1.0)] * 4)
        self.assertEqual(mesh.uv_layers["UVSet"], [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)])
        self.assertEqual(mesh.color_layers["VCol"], [(0.2, 0.4, 0.6, 1.0)] * 4)
        self.assertEqual(mesh.face_materials, ["lambert1"])

    def test_anonymous_material_block_ogl_shader_and_image_param(self):
        scene = dotxsi.loads(
            "xsi 0350txt 0032\n"
            "SI_MaterialLibrary MATLIB {\n"
            " 1;\n"
            " XSI_Material OGLMat {\n"
            '  { 2; "surface"; ""; "RealTime"; "Draw"; }\n'
            '  XSI_Shader Draw { "Softimage.OGLDraw.1"; 0; 1; 1; "previous"; "Tex"; "SHADER"; }\n'
            '  XSI_Shader Tex { "Softimage.OGLT2D.1"; 0; 2; 1; "Texture_1"; "albedo.tga"; "IMAGE"; "previous"; "Shade"; "SHADER"; }\n'
            '  XSI_Shader Shade { "Softimage.OGLShade.1"; 0; 4; 0; "Diffuse.red"; "FLOAT"; 0.6; "Diffuse.green"; "FLOAT"; 0.3; "Diffuse.blue"; "FLOAT"; 0.1; "Shininess"; "FLOAT"; 14.0; }\n'
            " }\n"
            "}\n"
        )
        mat = scene.materials["OGLMat"]
        self.assertEqual(mat.shader, "Shade")
        self.assertEqual(mat.diffuse[:3], (0.6, 0.3, 0.1))
        self.assertAlmostEqual(mat.roughness, (2.0 / 16.0) ** 0.5)
        self.assertEqual(mat.image, "albedo.tga")

    def test_mixer_action_fcurve_and_polymatricks_rotate(self):
        scene = dotxsi.loads(
            "xsi 0360txt 0032\n"
            "SI_Model MDL-Root {\n"
            " SI_Model MDL-Arm {\n"
            "  XSI_Transform { 0;0;0; 0;0;0; 0; 1;1;1; 1;\n"
            "   XSI_Polymatricks {\n"
            '    XSI_Rotate rotZ { 0; 0; 1; 0; SI_FCurve { "Arm"; "angle"; "LINEAR"; 1; 1; 1; 1; 45; } }\n'
            "   }\n"
            "  }\n"
            " }\n"
            " XSI_Mixer {\n"
            '  XSI_Action Walk { 0; 1; 0; SI_FCurve { "1"; "Arm.kine.local.rotx"; "LINEAR"; 1; 1; 1; 1; 30; } }\n'
            '  XSI_Action Idle { 0; 1; 0; SI_FCurve { "1"; "Arm.kine.local.rotx"; "LINEAR"; 1; 1; 1; 1; 90; } }\n'
            " }\n"
            "}\n"
        )
        arm = scene.objects[0].children[0]
        self.assertEqual([(c.action, c.channel, c.keys) for c in arm.animation], [
            ("", "ROTATION-Z", [(1.0, 45.0)]),
            ("Walk", "kine.local.rotx", [(1.0, 30.0)]),
            ("Idle", "kine.local.rotx", [(1.0, 90.0)]),
        ])
        self.assertEqual(scene.warnings, [])

    def test_material_extracts_uv_map_normal_and_specular_images(self):
        scene = dotxsi.loads(
            "xsi 0360txt 0032\n"
            "SI_MaterialLibrary MATLIB {\n"
            " 1;\n"
            " XSI_Material PBRMat {\n"
            '  XSI_Shader Phong { "Softimage.material-phong.1.0"; "diffuse.red"; "FLOAT"; 0.8; }\n'
            '  XSI_Shader Norm { "Softimage.OGL13Texture.1"; 0; 1; 1; "Texture"; "norm_img"; "IMAGE"; }\n'
            '  XSI_Shader Diff { "Softimage.OGL13Texture.1"; 0; 2; 1; "tspace_id"; "STRING"; "UV0"; "Texture"; "diff_img"; "IMAGE"; }\n'
            '  XSI_Shader Spec { "Softimage.OGL13Texture.1"; 0; 1; 1; "Texture"; "spec_img"; "IMAGE"; }\n'
            " }\n"
            "}\n"
        )
        mat = scene.materials["PBRMat"]
        self.assertEqual(mat.image, "diff_img")
        self.assertEqual(mat.uv_map, "UV0")
        self.assertEqual(mat.normal_image, "norm_img")
        self.assertEqual(mat.specular_image, "spec_img")

    def test_parses_visibility_fcurve(self):
        scene = dotxsi.loads(
            "xsi 0600txt 0032\n"
            "SI_Model MDL-Vis {\n"
            ' SI_FCurve { "MDL-Vis"; "NODEVIS"; "CONSTANT"; 1; 1; 2; 1; 1; 10; 0; }\n'
            "}\n"
        )
        vis = scene.objects[0]
        self.assertEqual(len(vis.animation), 1)
        self.assertEqual(vis.animation[0].channel, "NODEVIS")
        self.assertEqual(vis.animation[0].keys, [(1.0, 1.0), (10.0, 0.0)])

    def test_legacy_dotxsi_101_frame_and_mesh_and_windows_path_preservation(self):
        scene = dotxsi.loads(
            "xsi 0101txt 0032\n"
            "Frame frm-Prop {\n"
            " FrameTransformMatrix { 1;0;0;0; 0;1;0;0; 0;0;1;0; 2;3;4;1; }\n"
            " Mesh PropMesh {\n"
            "  3; 0;0;0; 1;0;0; 0;1;0;\n"
            "  1; 3; 0;1;2;\n"
            "  MeshMaterialList {\n"
            "   1; 1; 0;\n"
            '   SI_Material { 0.5;0.4;0.3;1.0; 10; 0;0;0; 0;0;0; SI_Texture2D { "C:\\Art\\normal.pic"; } }\n'
            "  }\n"
            "  SI_MeshNormals { 1; 0;0;1; 1; 0;3; 0;0;0; }\n"
            "  SI_MeshTextureCoords { 3; 0;0; 1;0; 0;1; 1; 0;3; 0;1;2; }\n"
            " }\n"
            "}\n"
        )
        prop = scene.objects[0]
        self.assertEqual(prop.name, "Prop")
        self.assertEqual(prop.transform.matrix[-4:], (2.0, 3.0, 4.0, 1.0))
        assert prop.mesh is not None
        self.assertEqual(prop.mesh.polygons, [[0, 1, 2]])
        self.assertEqual(prop.mesh.corner_normals, [(0.0, 0.0, 1.0)] * 3)
        self.assertEqual(prop.mesh.uv_layers["UVMap"], [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)])
        self.assertEqual(prop.mesh.face_materials, ["Prop_Mat0"])
        self.assertEqual(scene.materials["Prop_Mat0"].image, "C:\\Art\\normal.pic")

    def test_polymatricks_and_extrapolation_parsing(self):
        scene = dotxsi.loads(
            "xsi 0600txt 0032\n"
            "SI_Model MDL-Pivot {\n"
            " XSI_Transform SRT {\n"
            "  0;0;0; 0;0;0; 0; 1;1;1; 1;\n"
            "  XSI_Polymatricks {\n"
            "   XSI_Translate translate { 1; 2; 3; }\n"
            "   XSI_Translate rotatePivot { -2; 0; 0; }\n"
            '   XSI_Rotate rotationZ { 0; 0; 1; 45; SI_FCurve { "Pivot"; "angle"; "LINEAR"; 1; 1; 2; 1; 0; 10; 90; XSI_Extrapolation { "CYCLE"; } } }\n'
            "   XSI_Translate rotatePivotInverse { 2; 0; 0; }\n"
            "  }\n"
            " }\n"
            "}\n"
            "SI_Model MDL-Ext {\n"
            ' SI_FCurve { "MDL-Ext"; "POS-X"; "LINEAR"; 1; 1; 1; 1; 0; XSI_Extrapolation { "OSCILLATE"; } }\n'
            ' SI_FCurve { "MDL-Ext"; "POS-Y"; "LINEAR"; 1; 1; 1; 1; 0; XSI_Extrapolation { 4; } }\n'
            ' SI_FCurve { "MDL-Ext"; "POS-Z"; "LINEAR"; 1; 1; 1; 1; 0; XSI_Extrapolation { "HOLD"; } }\n'
            "}\n"
        )
        pivot, ext = scene.objects
        self.assertEqual(len(pivot.transform.polymatricks), 4)
        self.assertEqual(pivot.transform.polymatricks[1].kind, "TRANSLATE")
        self.assertEqual(pivot.transform.polymatricks[2].values, (0.0, 0.0, 1.0, 45.0))
        self.assertEqual(pivot.animation[0].channel, "ROTATION-Z")
        self.assertEqual(pivot.animation[0].extrapolation, "CYCLE")
        self.assertEqual([c.extrapolation for c in ext.animation], ["OSCILLATE", "CYCLE_OFFSET", "HOLD"])


if __name__ == "__main__":
    unittest.main()
