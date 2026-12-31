# SPDX-License-Identifier: GPL-3.0-or-later
"""Coordinate conversion, batched transform math, skeleton planning, image lookup and primitives."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np

from io_scene_softimage import convert, images, primitives, skeleton
from io_scene_softimage.model import NameIndex, Scene, SceneObject, Transform, TransformOp, nearest


class ConvertTests(unittest.TestCase):
    def test_euler_matrices_match_rotation_order(self):
        angles = np.array([[30.0, 45.0, 60.0]])
        rx, ry, rz = (convert.euler_matrices(np.array([[a if i == j else 0 for j in range(3)]]))[0]
                      for i, a in enumerate(angles[0]))
        np.testing.assert_allclose(convert.euler_matrices(angles, "XYZ")[0], rz @ ry @ rx, atol=1e-12)
        np.testing.assert_allclose(convert.euler_matrices(angles, "ZYX")[0], rx @ ry @ rz, atol=1e-12)

    def test_decompose_round_trip_and_quaternion_continuity(self):
        rng = np.random.default_rng(3)
        angles = rng.uniform(-180, 180, size=(50, 3))
        rotations = convert.euler_matrices(angles)
        matrices = convert.compose(rng.normal(size=(50, 3)), rotations, rng.uniform(0.5, 2, size=(50, 3)))
        locations, quaternions, scales = convert.decompose(matrices)
        rebuilt = convert.compose(locations, convert.quaternion_matrices(quaternions), scales)
        np.testing.assert_allclose(rebuilt, matrices, atol=1e-9)
        smooth = convert.make_continuous(np.array([[1, 0, 0, 0], [-1, 0, 0, 0.01]], dtype=float))
        self.assertGreater(float(np.dot(smooth[0], smooth[1])), 0)

    def test_matrix_eulers_inverts_euler_matrices(self):
        angles = np.radians(np.array([[10.0, -20.0, 30.0], [80.0, 5.0, -170.0]]))
        for order in ("XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX"):
            back = convert.matrix_eulers(convert.euler_matrices(np.degrees(angles), order), order)
            np.testing.assert_allclose(
                convert.euler_matrices(np.degrees(back), order),
                convert.euler_matrices(np.degrees(angles), order), atol=1e-9, err_msg=order,
            )

    def test_component_remap_equals_matrix_conjugation(self):
        conv = convert.AxisConversion.from_up_axis("Y", 2.0)
        position, rotation, scale = (1.0, 2.0, 3.0), (10.0, 20.0, 30.0), (1.0, 2.0, 3.0)
        expected = conv.transform(convert.transform_matrix(position, rotation, scale))
        loc = [0.0] * 3
        rot = [0.0] * 3
        scl = [0.0] * 3
        for axis in range(3):
            k, f = conv.channel("location", axis)
            loc[k] = position[axis] * f
            k, f = conv.channel("rotation", axis)
            rot[k] = rotation[axis] * f
            k, _f = conv.channel("scale", axis)
            scl[k] = scale[axis]
        order = conv.euler_order("XYZ")
        self.assertEqual(order, "XZY")
        actual = convert.transform_matrix(loc, rot, scl, order)
        np.testing.assert_allclose(actual, expected, atol=1e-9)
        np.testing.assert_allclose(conv.points(np.array([[1.0, 2.0, 3.0]])), [[2.0, -6.0, 4.0]])

    def test_transform_steps_apply_from_the_last_to_the_first(self):
        steps = [TransformOp("TRANSLATE", "move", (3.0, 0.0, 0.0)), TransformOp("ROTATE", "turn", (0.0, 0.0, 1.0, 90.0)),
                 TransformOp("SCALE", "size", (2.0, 1.0, 1.0))]
        matrix = convert.local_matrix(Transform(stack=steps))
        np.testing.assert_allclose(matrix @ [1, 0, 0, 1], [3, 2, 0, 1], atol=1e-12)


class NameTests(unittest.TestCase):
    def test_full_names_first_then_short_names(self):
        index = NameIndex([("A.Arm", 1), ("B.Arm", 2), ("Leg", 3)])
        self.assertEqual(index.find_all("b.arm"), [2])
        self.assertEqual(index.find_all("Arm"), [1, 2])
        self.assertEqual(index.find("Other.Leg"), 3)
        self.assertIsNone(index.find("Foot"))

    def test_nearest_shares_the_most_ancestors(self):
        scene = Scene("x.xsi", "0300", "txt", 32)
        scene.objects = [SceneObject(model, children=[SceneObject("Arm"), SceneObject("Body")]) for model in "AB"]
        scene.link_parents()
        arms = [model.children[0] for model in scene.objects]
        self.assertIs(nearest(arms, scene.objects[1].children[1]), arms[1])
        self.assertIsNone(nearest([], arms[0]))


class SkeletonTests(unittest.TestCase):
    def _biped(self):
        scene = Scene("x.xsi", "0300", "txt", 32)
        root = SceneObject("MAXSceneRoot")
        pelvis = SceneObject("Bip01_Pelvis", transform=Transform(position=(0.0, 10.0, 0.0)))
        thigh = SceneObject("Bip01_L_Thigh", transform=Transform(position=(1.0, 0.0, 0.0)))
        helper = SceneObject("Knee_Helper", transform=Transform(position=(4.0, 0.0, 0.0)))
        foot = SceneObject("Bip01_L_Foot", transform=Transform(position=(3.0, 0.0, 0.0)))
        weapon = SceneObject("Weapon", kind="MESH")
        root.children = [pelvis]
        pelvis.children = [thigh]
        thigh.children = [helper, weapon]
        helper.children = [foot]
        scene.objects = [root]
        return scene, (root, pelvis, thigh, helper, foot, weapon)

    def test_biped_names_seed_one_armature_and_promote_intermediate_nodes(self):
        scene, (root, pelvis, thigh, helper, foot, weapon) = self._biped()
        plan = skeleton.plan(scene, "AUTO", convert.AxisConversion.from_up_axis("Y"))
        self.assertEqual(len(plan.groups), 1)
        group = plan.groups[0]
        self.assertIs(group.parent, root)
        self.assertEqual([n.name for n in group.nodes], ["Bip01_Pelvis", "Bip01_L_Thigh", "Knee_Helper",
                                                        "Bip01_L_Foot"])
        self.assertNotIn(id(weapon), plan.group_of)
        self.assertAlmostEqual(plan.length[id(thigh)], 4.0)      # child along local X
        self.assertGreater(plan.length[id(foot)], 0.0)           # leaf: inherited fallback
        self.assertEqual(skeleton.plan(scene, "NONE", convert.AxisConversion.from_up_axis("Y")).groups, [])

    def test_model_containers_are_not_bones(self):
        scene, (root, *_rest) = self._biped()
        root.name = "ValveBiped"
        root.properties["softimage_model"] = True
        plan = skeleton.plan(scene, "AUTO", convert.AxisConversion.from_up_axis("Y"))
        self.assertNotIn(id(root), plan.group_of)

    def _lengths(self, *nodes: SceneObject) -> dict[str, float]:
        scene = Scene("x.xsi", "0360", "txt", 32)
        scene.objects = list(nodes)
        plan = skeleton.plan(scene, "AUTO", convert.AxisConversion.from_up_axis("Y"))
        return {node.name: round(plan.length[id(node)], 6) for node in plan.all_nodes}

    def test_lengths_of_deformers_listed_without_a_hierarchy(self):
        def joint(name, position, turn=0.0):
            return SceneObject(name, bone_role="DEFORMER",
                               transform=Transform(position=position, rotation=(0.0, 0.0, turn)))

        # The arm lies along X. The end of the finger is bent so far that it points at the shoulder.
        self.assertEqual(
            self._lengths(joint("Finger", (5.5, 0.0, 0.0), 90.0), joint("Hand", (5.0, 0.0, 0.0)),
                          joint("Shoulder", (0.0, 0.0, 0.0)), joint("Elbow", (3.0, 0.0, 0.0)),
                          joint("Tip", (5.5, 0.4, 0.0), 180.0 + float(np.degrees(np.arctan2(0.4, 5.5))))),
            {"Shoulder": 3.0, "Elbow": 2.0, "Hand": 0.5, "Finger": 0.4, "Tip": 0.2})

    def test_lengths_in_an_ik_chain(self):
        def part(name, role, x, *children):
            node = SceneObject(name, kind="BONE", bone_role=role, transform=Transform(position=(x, 0.0, 0.0)))
            node.children = list(children)
            return node

        # The last joint reaches the effector; the root and the effector are points.
        self.assertEqual(
            self._lengths(part("Root", "IK_ROOT", 0.0,
                               part("Upper", "IK_JOINT", 0.0, part("Lower", "IK_JOINT", 4.0)),
                               part("Effector", "IK_EFFECTOR", 7.0))),
            {"Root": 0.7, "Upper": 4.0, "Lower": 3.0, "Effector": 0.7})

    def test_lengths_do_not_shrink_along_a_chain(self):
        # Each spine node points sideways, so no length can be measured.
        nodes = [SceneObject(f"Spine{n}", bone_role="DEFORMER", transform=Transform(position=(0.0, 1.0, 0.0)))
                 for n in range(12)]
        for upper, lower in zip(nodes[1:], nodes):
            lower.children = [upper]
        self.assertEqual(set(self._lengths(nodes[0]).values()), {1.0})

    def test_lengths_of_joints_far_apart(self):
        # No bone may fill the space between unrelated joints.
        nodes = [SceneObject(name, bone_role="DEFORMER", transform=Transform(position=(x, 0.0, z)))
                 for name, x, z in (("Door", 0.0, 0.0), ("Lamp", 60.0, 80.0))]
        self.assertEqual(self._lengths(*nodes), {"Door": 10.0, "Lamp": 10.0})

    def test_tiny_bones_keep_a_direction_far_from_the_origin(self):
        # Blender stores bone ends as 32-bit floats: 0.0001 long at 4000 units is no length at all.
        scene = Scene("x.xsi", "0300", "txt", 32)
        root = SceneObject("Root", bone_role="IK_ROOT", transform=Transform(position=(4000.0, 0.0, 0.0)))
        joint = SceneObject("Joint", bone_role="IK_JOINT", transform=Transform(position=(1e-4, 0.0, 0.0)))
        root.children = [joint]
        scene.objects = [root]
        plan = skeleton.plan(scene, "AUTO", convert.AxisConversion.from_up_axis("Y"))
        for node in plan.all_nodes:
            head = plan.bone_rest[id(node)][:3, 3].astype(np.float32)
            tail = (plan.bone_rest[id(node)] @ [0, plan.length[id(node)], 0, 1])[:3].astype(np.float32)
            direction = (tail - head) / np.linalg.norm(tail - head)
            np.testing.assert_allclose(direction, plan.bone_rest[id(node)][:3, 1], atol=1e-3)


class ImageResolverTests(unittest.TestCase):
    def test_reroots_stored_windows_paths_and_searches_by_name(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "materialsrc" / "Models" / "Alyx").mkdir(parents=True)
            (root / "materialsrc" / "Models" / "Alyx" / "thigh.tga").write_bytes(b"x")
            (root / "materialsrc" / "Other").mkdir(parents=True)
            (root / "materialsrc" / "Other" / "leg.png").write_bytes(b"x")
            scene_dir = root / "models" / "Humans" / "dotXSI"
            scene_dir.mkdir(parents=True)
            resolver = images.ImageResolver(scene_dir / "female.xsi", search=True)
            found = resolver.resolve("U:\\hl2\\hl2\\materialsrc\\Models\\Alyx\\thigh.tga")
            self.assertEqual(found, (root / "materialsrc" / "Models" / "Alyx" / "thigh.tga").resolve())
            self.assertEqual(resolver.resolve("U:\\elsewhere\\leg.tga").name, "leg.png")
            self.assertIsNone(images.ImageResolver(scene_dir / "f.xsi", search=False).resolve("U:\\x\\y.tga"))

    def test_reroots_to_nearby_source_asset_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "Alyx_XSI"
            source = project / "Source"
            source.mkdir(parents=True)
            (source / "alyxboot.bmp").write_bytes(b"x")
            scene_dir = project / "dotXSI" / "MaxAnims"
            scene_dir.mkdir(parents=True)
            resolver = images.ImageResolver(scene_dir / "Walk.xsi", search=False)
            found = resolver.resolve("U:\\hl2\\hl2\\materialsrc\\Models\\Alyx\\alyxboot.tga")
            self.assertEqual(found, (source / "alyxboot.bmp").resolve())

    def test_search_starts_at_a_content_folder_below_the_home_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory).resolve()
            (home / "Pictures").mkdir()                          # the user's own, not the scene's
            project = home / "Downloads" / "pack"
            (project / "textures").mkdir(parents=True)
            scene_dir = project / "scenes_old" / "deep"
            scene_dir.mkdir(parents=True)
            with mock.patch.object(Path, "home", return_value=home):
                self.assertEqual(images.ImageResolver(scene_dir / "a.xsi")._content_root(), project)
                loose = images.ImageResolver(home / "Downloads" / "a.xsi")
                self.assertEqual(loose._content_root(), home / "Downloads")

    def test_search_stops_at_the_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for number in range(6):
                (root / "textures" / str(number)).mkdir(parents=True)
                (root / "textures" / str(number) / f"image{number}.png").write_bytes(b"x")
            with mock.patch.object(images, "MAX_INDEX_ENTRIES", 9):
                resolver = images.ImageResolver(root / "a.xsi")
                self.assertIsNone(resolver.resolve("U:\\x\\image5.png"))
                self.assertTrue(resolver.search_stopped)
            resolver = images.ImageResolver(root / "a.xsi")
            self.assertIsNotNone(resolver.resolve("U:\\x\\image5.png"))
            self.assertFalse(resolver.search_stopped)

    def test_split_stored_path(self):
        self.assertEqual(images.split_stored_path("U:\\a\\b.tga"), ["a", "b.tga"])
        self.assertEqual(images.split_stored_path("[Project Path]\\Pictures\\c.pic"), ["Pictures", "c.pic"])


class PrimitiveTests(unittest.TestCase):
    def test_primitives_are_closed_where_expected(self):
        for kind in ("cube", "sphere", "cylinder", "cone", "torus", "icosahedron", "dodecahedron"):
            points, faces = primitives.generate(kind, {})
            self.assertTrue(faces, kind)
            edges = {}
            for face in faces:
                for a, b in zip(face, face[1:] + face[:1]):
                    key = (min(a, b), max(a, b))
                    edges[key] = edges.get(key, 0) + 1
            self.assertTrue(all(count == 2 for count in edges.values()), kind)
            self.assertTrue(all(0 <= i < len(points) for f in faces for i in f), kind)


if __name__ == "__main__":
    unittest.main()
