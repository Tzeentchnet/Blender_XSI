# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

from pathlib import Path
import struct
import tempfile
import unittest

import native_files as files
import numpy as np

from io_scene_softimage import convert, native_import
from io_scene_softimage.native_scn import cfb, envelope, materials, records, scene


class _EmptyCompoundFile:
    @staticmethod
    def exists(_path):
        return False


class NativeSceneTests(unittest.TestCase):
    def test_material_reader_handles_files_without_source_streams(self):
        self.assertEqual(materials.read(_EmptyCompoundFile()), ({}, {}, []))

    def test_detects_shifted_object_marker(self):
        def object_block(handle):
            payload = b"\x03" + bytes([0xF0 | handle]) + struct.pack("<HH", 1, 2) + b"\0"
            return b"\x04" + struct.pack("<I", len(payload)) + payload

        data = records.MAGIC + b"\0" * 8 + object_block(1) + object_block(2)
        self.assertEqual(
            records.detect_markers(data),
            {"list": 3, "object": 4},
        )

    def test_accepts_older_class_definition_tag(self):
        self.assertIsNotNone(records.CLASSDEF.search(b"\x05\x00\x01\x00POT 0010"))


class CompoundFileTests(unittest.TestCase):
    STREAMS = {"A/Objects": bytes(range(256)) * 5, "A/B/GUIDS": b"guids", "Top": b"x" * 70000}

    def test_reads_every_stream(self):
        container = cfb.CompoundFile(files.compound_file(self.STREAMS))
        self.assertEqual({path: container.read(path) for path in container.streams()}, self.STREAMS)
        self.assertEqual(container.storages(), ["A", "A/B"])

    def test_damage_is_reported(self):
        good = files.compound_file(self.STREAMS)

        def patched(position, value):
            return good[:position] + struct.pack("<I", value) + good[position + 4:]

        fat = 512
        for name, damaged in {
            "not a container": b"PK" + good[2:], "header cut short": good[:300], "sector size": patched(30, 0x00060020),
            "FAT outside the file": patched(76, 1 << 20), "FAT cut short": good[:700],
            "directory chain loops": patched(fat + 4 * 2, 2),
        }.items():
            with self.subTest(name), self.assertRaises(cfb.CFBError):
                cfb.CompoundFile(damaged)
        # A damaged directory may lead back to an entry above: every entry is still listed once.
        directory = 512 * (1 + struct.unpack_from("<I", good, 48)[0])
        looped = cfb.CompoundFile(patched(directory + 2 * 128 + 76, 1))
        self.assertLessEqual(len(looped.streams()), 3)


class ReferenceTests(unittest.TestCase):
    def test_own_and_other_streams(self):
        other, stream = files.Stream(300), files.Stream(5)
        stream.add(1, files.GUID["null"], refs=[2, (other, 7000)])
        stream.add(2, files.GUID["null"])
        decoded = records.ObjectStream(stream.bytes(), records.guid_table(stream.guid_table()))
        first = decoded.by_handle[1]
        self.assertEqual([handle for handle, _cls, _pos in first.refs], [2])
        self.assertEqual([(owner, handle) for owner, handle, _pos in first.external], [(300, 7000)])
        self.assertEqual(decoded.owner, 5)


def read_scene(data: bytes) -> scene.Scene:
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "scene.scn"
        path.write_bytes(data)
        return scene.read(str(path))


class EnvelopeTests(unittest.TestCase):
    def test_deformers_of_another_model(self):
        native = read_scene(files.skinned_scene())
        plank = native.find("Plank")
        self.assertEqual(plank.envelope["Upper"][0].tolist(), [0, 1, 2, 3])
        self.assertEqual(plank.envelope["Lower"][0].tolist(), [4, 5])
        # The null called Lower in the mesh's own model is not the deformer.
        self.assertEqual(plank.envelope_nodes["Lower"].full_name, "Rig.Lower")
        np.testing.assert_allclose(plank.envelope_nodes["Lower"].bind_matrix[:3, 3], [4, 0, 0])
        np.testing.assert_allclose(plank.envelope_bind[:3, 3], [0, 10, 0])

        model = native_import.to_model(native)
        self.assertEqual(model.warnings, [])
        mesh = next(node for node in model.walk() if node.mesh is not None)
        deformer = mesh.mesh.envelope_nodes["Lower"]
        self.assertEqual((deformer.parent.name, deformer.bone_role), ("Upper", "IK_JOINT"))
        self.assertEqual([node.bone_role for node in model.walk() if node.name == "Lower" and node is not deformer], [""])
        np.testing.assert_allclose(convert.local_matrix(mesh.base_pose)[:3, 3], [0, 10, 0])

    def test_weights_for_another_mesh_are_reported(self):
        body, rig = files.Stream(1), files.Stream(2, "Rig")
        rig.node(10, "Bone", "bone")
        rig.add(41, envelope.CLS_BIND, payload=files.matrix_bind())
        body.node(10, "Plank", "polymsh", primitive={"payload": files.polygon_mesh(files.PLANK, [[0, 1, 2, 3], [1, 4, 5, 2]])})
        body.add(30, envelope.CLS_POINT_CLUSTER, payload=files.cluster(range(9)))
        body.add(31, envelope.CLS_WEIGHTS, payload=files.weight_map([[100] * 9]))
        body.add(33, envelope.CLS_ENVELOPE, refs=[12, 30, 31, (rig, 41), (rig, 15)])
        native = read_scene(files.scene_file(body, rig))
        self.assertIsNone(native.find("Plank").envelope)
        self.assertEqual(len(native.warnings), 1)
        self.assertRegex(native.warnings[0], "Plank: .*weights are for 9 points, but the stored mesh has 6")

    def test_bind_matrix_from_scaling_rotation_translation(self):
        stream = files.Stream(1)
        stream.add(1, envelope.CLS_BIND, payload=files.srt_bind((1, 2, 3), (0, 0, np.pi / 2), (2, 1, 1)))
        obj = records.ObjectStream(stream.bytes(), {}).by_handle[1]
        np.testing.assert_allclose(envelope.bind_matrix(stream.bytes(), obj),
                                   [[0, -1, 0, 1], [2, 0, 0, 2], [0, 0, 1, 3], [0, 0, 0, 1]], atol=1e-12)


class CenterOperatorTests(unittest.TestCase):
    def _plank(self, *operators):
        stream = files.Stream(1)
        for index, values in enumerate(operators):
            stream.add(50 + index, scene.CENTER_OP, values)
        # The mesh lists its operators last one first.
        stream.node(10, "Plank", "polymsh", primitive={
            "payload": files.polygon_mesh(files.PLANK, [[0, 1, 2, 3], [1, 4, 5, 2]]),
            "refs": [50 + index for index in reversed(range(len(operators)))]})
        native = read_scene(files.scene_file(stream))
        node = next(node for node in native_import.to_model(native).walk() if node.mesh is not None)
        return native.find("Plank"), node

    def test_moves_the_stored_points(self):
        _scale, rotation, position = scene.CENTER_PARAMS
        native, node = self._plank({position[0]: 5.0}, {rotation[2]: 90.0})
        # Created first, applied first: along X, then a quarter turn about Z.
        np.testing.assert_allclose(node.mesh.points[1], [0, 9, 0], atol=1e-12)
        self.assertEqual(native.ops, [])
        self.assertNotIn("softimage_unapplied_operators", node.properties)

    def test_muted_operator_changes_nothing(self):
        _scale, _rotation, position = scene.CENTER_PARAMS
        _native, node = self._plank({scene.P_MUTE: True, position[0]: 5.0})
        np.testing.assert_allclose(node.mesh.points, files.PLANK)

    def test_scaling_along_other_axes_is_left_to_the_user(self):
        scale, _rotation, _position = scene.CENTER_PARAMS
        native, node = self._plank({scale[0]: 2.0, scene.CENTER_ORIENTATION[0]: 0.5})
        self.assertIsNone(native.center)
        self.assertEqual(node.properties["softimage_unapplied_operators"], "center")


class DamagedSceneTests(unittest.TestCase):
    def test_parents_in_a_circle(self):
        stream = files.Stream(1)
        stream.node(10, "A", "null", children=[20])
        stream.node(20, "B", "null", children=[10, 30])
        stream.node(30, "C", "null", children=[30])
        native = read_scene(files.scene_file(stream))
        self.assertEqual(sorted(node.name for root in native.roots for node in root.walk()), ["A", "B", "C"])
        self.assertEqual(native.find("B").parent.name, "A")

    def test_values_of_the_wrong_type(self):
        stream = files.Stream(1)
        stream.add(1, files.GUID["x3d"], {scene.P_NAME: 7.0}, [2])
        stream.add(2, files.GUID["body"], refs=[3])
        stream.add(3, files.GUID["kinematics"], refs=[4])
        x, y, z = scene.KINE_LOCAL["pos"]
        stream.add(4, files.GUID["kine_local"], {x: "text", y: float("nan"), z: 3.0})
        native = read_scene(files.scene_file(stream))
        self.assertEqual((native.objects[0].name, native.objects[0].local.pos), ("?", [0.0, 0.0, 3.0]))

    def test_any_cut_or_changed_byte_gives_a_known_error(self):
        good = files.skinned_scene()
        rng = np.random.default_rng(1)
        expected = (cfb.CFBError, records.Lost, ValueError)
        for step in range(400):
            data = bytearray(good)
            for position in rng.integers(8, len(data), 4):
                data[position] = rng.integers(256)
            if step % 4 == 0:
                del data[rng.integers(8, len(data)):]
            try:
                native_import.to_model(read_scene(bytes(data)))
            except expected:
                pass


if __name__ == "__main__":
    unittest.main()
