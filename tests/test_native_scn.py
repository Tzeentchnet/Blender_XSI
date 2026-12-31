# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import importlib
from pathlib import Path
import struct
import sys
import tempfile
import types
import unittest
import uuid

from io_scene_softimage.native_scn import cfb, envelope, fcurve, materials, mesh, movecomponent, rebuild, records, scene


def _minimal_cfb_bytes() -> bytes:
    """Build a valid 1536-byte (header + FAT + directory) empty CFB file."""
    header = bytearray(512)
    header[:8] = cfb.SIGNATURE
    struct.pack_into("<HHHHH", header, 24, 0x003E, 0x0003, 0xFFFE, 9, 6)
    struct.pack_into(
        "<IIIIIIIII",
        header,
        40,
        0,          # n_dir
        1,          # n_fat
        1,          # dir_start = sector 1
        0,          # _tx
        0x1000,     # cutoff
        cfb.ENDOFCHAIN,
        0,
        cfb.ENDOFCHAIN,
        0,
    )
    fat_secs = [cfb.FREESECT] * 109
    fat_secs[0] = 0
    struct.pack_into("<109I", header, 76, *fat_secs)

    fat = bytearray(512)
    fat_entries = [cfb.FREESECT] * 128
    fat_entries[0] = cfb.FATSECT
    fat_entries[1] = cfb.ENDOFCHAIN
    struct.pack_into("<128I", fat, 0, *fat_entries)

    directory = bytearray(512)
    root_name = "Root Entry\0".encode("utf-16-le")
    directory[: len(root_name)] = root_name
    struct.pack_into("<H", directory, 64, len(root_name))
    directory[66] = cfb.ROOT
    struct.pack_into("<III", directory, 68, cfb.NOSTREAM, cfb.NOSTREAM, cfb.NOSTREAM)
    struct.pack_into("<I", directory, 116, cfb.ENDOFCHAIN)
    struct.pack_into("<Q", directory, 120, 0)
    return bytes(header + fat + directory)


def _dir_entry(name: str, etype: int, left: int, right: int, child: int, start: int, size: int) -> bytes:
    entry = bytearray(128)
    raw_name = (name + "\0").encode("utf-16-le")
    entry[: len(raw_name)] = raw_name
    struct.pack_into("<H", entry, 64, len(raw_name))
    entry[66] = etype
    struct.pack_into("<III", entry, 68, left, right, child)
    struct.pack_into("<I", entry, 116, start)
    struct.pack_into("<Q", entry, 120, size)
    return bytes(entry)


def _cfb_with_tlshell_streams(streams: list[tuple[str, bytes]]) -> bytes:
    """Build a valid CFB file containing TLShell/<stream> entries stored as regular sectors."""
    data_sectors = bytearray()
    fat_entries = [cfb.FATSECT]  # sec 0 = FAT
    stream_meta = []
    next_sec = 1

    # Reserve directory sectors after FAT once we know count (fits in 2 sectors = 8 entries)
    dir_secs = 2
    dir_start = 1
    for i in range(dir_secs - 1):
        fat_entries.append(next_sec + i + 1)
    fat_entries.append(cfb.ENDOFCHAIN)
    next_sec += dir_secs

    for name, payload in streams:
        nsecs = max(1, (len(payload) + 511) // 512)
        start_sec = next_sec
        for i in range(nsecs):
            fat_entries.append(next_sec + i + 1 if i + 1 < nsecs else cfb.ENDOFCHAIN)
        padded = payload.ljust(nsecs * 512, b"\x00")
        data_sectors.extend(padded)
        stream_meta.append((name, start_sec, len(payload)))
        next_sec += nsecs

    while len(fat_entries) < 128:
        fat_entries.append(cfb.FREESECT)

    dir_buf = bytearray(dir_secs * 512)
    # sid 0: Root -> child 1 (TLShell)
    dir_buf[0:128] = _dir_entry("Root Entry", cfb.ROOT, cfb.NOSTREAM, cfb.NOSTREAM, 1, cfb.ENDOFCHAIN, 0)
    # sid 1: TLShell storage -> child 2
    first_child = 2 if stream_meta else cfb.NOSTREAM
    dir_buf[128:256] = _dir_entry("TLShell", cfb.STORAGE, cfb.NOSTREAM, cfb.NOSTREAM, first_child, 0, 0)
    for idx, (name, start_sec, sz) in enumerate(stream_meta):
        sid = 2 + idx
        right = sid + 1 if idx + 1 < len(stream_meta) else cfb.NOSTREAM
        dir_buf[sid * 128 : (sid + 1) * 128] = _dir_entry(
            name, cfb.STREAM, cfb.NOSTREAM, right, cfb.NOSTREAM, start_sec, sz
        )

    header = bytearray(512)
    header[:8] = cfb.SIGNATURE
    struct.pack_into("<HHHHH", header, 24, 0x003E, 0x0003, 0xFFFE, 9, 6)
    struct.pack_into(
        "<IIIIIIIII",
        header,
        40,
        0, 1, dir_start, 0, 0, cfb.ENDOFCHAIN, 0, cfb.ENDOFCHAIN, 0,
    )
    fat_secs = [cfb.FREESECT] * 109
    fat_secs[0] = 0
    struct.pack_into("<109I", header, 76, *fat_secs)
    fat = struct.pack("<128I", *fat_entries[:128])
    return bytes(header + fat + dir_buf + data_sectors)


def _cnum(v: int) -> bytes:
    if v < 0:
        # Negative compact int tags A(0), B(1)
        if -16 <= v < 0:
            return bytes([0xA0 | (v & 0xF)])
        val = v + (1 << 12)
        return bytes([0xB0 | (val & 0xF), (val >> 4) & 0xFF])
    return mesh._cnum_bytes(v)


class NativeSCNTests(unittest.TestCase):
    def test_cfb_rejects_malformed_inputs(self):
        with self.assertRaises(cfb.CFBError):
            cfb.CompoundFile(b"short")

        bad_shift = bytearray(_minimal_cfb_bytes())
        struct.pack_into("<H", bad_shift, 30, 2)  # sshift = 2 (< 6)
        with self.assertRaises(cfb.CFBError):
            cfb.CompoundFile(bytes(bad_shift))

        oob_fat = bytearray(_minimal_cfb_bytes())
        struct.pack_into("<I", oob_fat, 76, 999)
        with self.assertRaises(cfb.CFBError):
            cfb.CompoundFile(bytes(oob_fat))

        bad_dir = bytearray(_minimal_cfb_bytes())
        struct.pack_into("<I", bad_dir, 48, cfb.ENDOFCHAIN)  # empty dir_start
        with self.assertRaises(cfb.CFBError):
            cfb.CompoundFile(bytes(bad_dir))

    def test_materials_read_without_sources_initializes_warnings(self):
        cf = cfb.CompoundFile(_minimal_cfb_bytes())
        mats, shaders = materials.read(cf)
        self.assertEqual(mats, {})
        self.assertEqual(shaders, {})
        self.assertEqual(materials.read.warnings, [])

    def test_rebuild_and_movecomponent_guards(self):
        self.assertIsNone(rebuild.primitive_mesh({"type": "grid", "params": {"subdivu": 0, "subdivv": 2}}))
        self.assertIsNone(rebuild.primitive_mesh({"type": "sphere", "params": {"subdivu": 0, "subdivv": 4}}))
        self.assertIsNone(
            rebuild.primitive_mesh(
                {"type": "sphere", "params": {"subdivu": 4, "subdivv": 1, "startvangle": 0.0, "endvangle": 180.0}}
            )
        )

        cube = {"type": "cube", "params": {"length": 2.0}}
        pts, polys = rebuild.primitive_mesh(cube)
        self.assertEqual(len(pts), 8)
        self.assertEqual(len(polys), 6)

        good_move = movecomponent.Move(
            "pnt",
            [0],
            ((1.0, 1.0, 1.0), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)),
            ((1.0, 1.0, 1.0), (0.0, 0.0, 0.0), (2.0, 0.0, 0.0)),
        )
        moved = rebuild.with_moves(cube, [good_move])
        self.assertIsNotNone(moved)
        self.assertAlmostEqual(moved[0][0][0], pts[0][0] + 2.0)

        singular_move = movecomponent.Move(
            "pnt",
            [0],
            ((0.0, 1.0, 1.0), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)),
            ((1.0, 1.0, 1.0), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)),
        )
        self.assertIsNone(rebuild.with_moves(cube, [singular_move]))

        oob_move = movecomponent.Move(
            "pnt",
            [999],
            ((1.0, 1.0, 1.0), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)),
            ((1.0, 1.0, 1.0), (0.0, 0.0, 0.0), (1.0, 0.0, 0.0)),
        )
        self.assertIsNone(rebuild.with_moves(cube, [oob_move]))

    def test_native_materials_resolve_image(self):
        saved_bpy = sys.modules.get("bpy")
        sys.modules["bpy"] = types.ModuleType("bpy")
        try:
            native_materials = importlib.import_module("io_scene_softimage.native_materials")
            with tempfile.TemporaryDirectory() as tmp:
                proj = Path(tmp) / "Show"
                scenes = proj / "Scenes"
                pics = proj / "Pictures"
                nested = pics / "chars" / "hero"
                scenes.mkdir(parents=True)
                nested.mkdir(parents=True)
                scene_path = scenes / "shot.scn"
                scene_path.write_bytes(b"")
                tex_direct = pics / "foo.png"
                tex_direct.write_bytes(b"png")
                tex_nested = nested / "deep.png"
                tex_nested.write_bytes(b"png")

                found, _ = native_materials.resolve_image(
                    [r"[Project Path]\Pictures\foo.png"],
                    str(scene_path),
                )
                self.assertEqual(Path(found).resolve(), tex_direct.resolve())

                found_rel, _ = native_materials.resolve_image(
                    [r"Pictures\chars\hero\deep.png"],
                    str(scene_path),
                )
                self.assertEqual(Path(found_rel).resolve(), tex_nested.resolve())

                found_none, _ = native_materials.resolve_image(
                    [r"C:\Missing\deep.png"],
                    str(scene_path),
                    search=False,
                )
                self.assertIsNone(found_none)

                found_search, _ = native_materials.resolve_image(
                    [r"C:\Missing\deep.png"],
                    str(scene_path),
                    search=True,
                )
                self.assertEqual(Path(found_search).resolve(), tex_nested.resolve())
        finally:
            if saved_bpy is None:
                sys.modules.pop("bpy", None)
            else:
                sys.modules["bpy"] = saved_bpy

    def test_legacy_polymsh_decoding(self):
        # 5 vertices, 2 polygons (quad [0,1,2,3] + tri [1,4,2] sharing edge 1-2), 6 edges, 7 nodes
        npts, nedges1, npolys, nnodes = 5, 7, 2, 7
        blob = bytearray()
        blob.extend(_cnum(npts) + _cnum(nedges1) + _cnum(npolys) + _cnum(nnodes))
        blob.extend(b"\x11" + struct.pack("<I", 4) + b"\x00\x00\x00\x00")
        # Section 1: node -> vertex index (range=npts, n=nnodes, extra=0)
        node_verts = [0, 1, 2, 3, 1, 4, 2]
        blob.extend(_cnum(npts) + _cnum(nnodes) + _cnum(0))
        for nv in node_verts:
            blob.extend(_cnum(nv) + b"\x00")
        # Section 2: points as 0xFC f64 cdoubles
        pts = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0), (2.0, 0.5, 0.0)]
        blob.extend(_cnum(npts) + _cnum(npts) + _cnum(24))
        for x, y, z in pts:
            blob.extend(b"\xfc" + struct.pack("<d", x) + b"\xfc" + struct.pack("<d", y) + b"\xfc" + struct.pack("<d", z))
        # Section 3 & 4: edge_poly0 / edge_poly1 (entry 0 placeholder, then 6 edges)
        # Edge 1..4: poly 0 corners 0,1,2,3 (poly1=-1 except corner 1 (edge 1->2) shared with poly 1 corner 2 (2->1)!)
        # Edge 5..6: poly 1 corners 0 (1->4), 1 (4->2)
        ep0 = [-1, 0, 0, 0, 0, 1, 1]
        ef0 = [0, 0, 1, 2, 3, 0, 1]
        ep1 = [-1, -1, 1, -1, -1, -1, -1]
        ef1 = [0, 0, 2, 0, 0, 0, 0]
        for eps, efs in ((ep0, ef0), (ep1, ef1)):
            blob.extend(_cnum(npolys) + _cnum(nedges1) + _cnum(0))
            for ep, ef in zip(eps, efs):
                blob.extend(_cnum(ep) + bytes([ef]))
        # Section 5: polygons
        blob.extend(_cnum(nnodes) + _cnum(npolys) + _cnum(4))
        blob.extend(_cnum(1) + _cnum(1))  # counts for deg 3, deg 4
        blob.extend(_cnum(4) + b"".join(_cnum(i) for i in (0, 1, 2, 3)))
        blob.extend(_cnum(3) + b"".join(_cnum(i) for i in (4, 5, 6)))

        inner = bytes(blob)
        outer = b"\x01\x0d" + struct.pack("<I", len(inner) + 5) + b"\x0e" + struct.pack("<I", len(inner)) + inner
        obj = records.Obj()
        obj.body = 0
        obj.end = len(outer)
        decoded = mesh.read_polymsh(outer, obj)
        self.assertEqual(decoded.points, pts)
        self.assertEqual(decoded.polygons, [[0, 1, 2, 3], [1, 4, 2]])
        self.assertTrue(decoded.edges_ok)

    def test_fcurve_decoding_uc1010_and_uc3010_and_slot_binding(self):
        sentinel = struct.pack("<dd", -1.7976931348623157e308, 1.7976931348623157e308)
        for tag, interp in ((b"UC1010", fcurve.INTERP_LINEAR), (b"UC3010", fcurve.INTERP_CUBIC)):
            body = bytearray(sentinel)
            body.extend(struct.pack("<II", interp, 2))
            body.extend(struct.pack("<7dI", 0.0, 2.0, 2.0, -0.3, 2.0, 0.3, 2.0, interp))
            body.extend(struct.pack("<7dI", 1.0, 10.0, 10.0, 0.7, 10.0, 1.3, 10.0, interp))
            payload = tag + struct.pack("<I", len(body)) + bytes(body)
            res = fcurve.decode_fcurve_payload(payload)
            self.assertIsNotNone(res)
            got_interp, keys = res
            self.assertEqual(got_interp, interp)
            self.assertEqual(len(keys), 2)
            fc = fcurve.FCurve("pos", 0, got_interp, keys)
            self.assertAlmostEqual(fc.evaluate(0.0), 2.0)
            self.assertAlmostEqual(fc.evaluate(1.0), 10.0)
            mid = fc.evaluate(0.5)
            self.assertAlmostEqual(mid, 6.0, places=5)

        # Verify slot extraction inside a fake kine_local ObjectStream ref
        fc_obj = records.Obj()
        fc_obj.handle = 99
        fc_obj.pbase = 1
        fc_body = b"UC3010" + struct.pack("<I", len(body)) + bytes(body)
        # kine_local has `\xf0 <slot=12=0xfc> \xf0` right before ref `03 07 00 00 00 06 ...`
        prefix = b"\x00\x00\xf0\xfc\xf0"
        ref_pos = len(prefix)
        kine_data = prefix + b"\x03\x07\x00\x00\x00\x06\xf0\xe3\x06\x01\x00" + fc_body
        fc_obj.body = ref_pos + 11
        fc_obj.end = len(kine_data)
        kine_obj = records.Obj()
        kine_obj.body = 0
        kine_obj.end = ref_pos + 11
        kine_obj.refs = [(99, 1, ref_pos)]

        class FakeStream:
            data = kine_data
            by_handle = {99: fc_obj}

            @staticmethod
            def guid(idx):
                return fcurve.CLS_FCURVE if idx == 1 else None

        curves = fcurve.read_kine_local_fcurves(FakeStream(), kine_obj)
        self.assertEqual(len(curves), 1)
        self.assertEqual((curves[0].channel, curves[0].axis), ("pos", 1))
        self.assertAlmostEqual(curves[0].evaluate(1.0), 10.0)

    def test_legacy_material_and_image_fallback(self):
        # Build synthetic TLShell/Sources + Sources_GUIDS without Shader Definitions
        guid_list = [
            materials.CLS_MATERIAL,          # 0
            materials.CLS_LEGACY_PHONG,      # 1
            materials.CLS_LEGACY_IMAGE,      # 2
            materials.CLS_CLIP,              # 3
            materials.CLS_IMAGE_SOURCE + "-0000-0000-0000-000000000000",  # 4
            materials.P_NAME,                # 5
            "64e99530-cc1b-11d2-8bf3-00a0243e3672",  # 6 diffuse
            "64efb1f0-cc1b-11d2-8bf3-00a0243e3672",  # 7 specular
            "64fbeb70-cc1b-11d2-8bf3-00a0243e3672",  # 8 shiny
            materials.P_RGBA_R,              # 9
            materials.P_RGBA_G,              # 10
            materials.P_RGBA_B,              # 11
            materials.P_RGBA_A,              # 12
            materials.PORTS["d7f221a0-58f4-11d0-8552-00a02417d029"[:0] + "d7f221a0-58f4-11d0-8552-00a02417d029"] if False else "d7f221a0-58f4-11d0-8552-00a02417d029",  # 13 surface port
            "2b91c031-677a-11d1-b0cf-00a024c79288",  # 14 unused
        ]
        # Simplify: build guid table explicitly
        guids = [
            materials.CLS_MATERIAL,                              # 0
            materials.CLS_LEGACY_PHONG,                          # 1
            materials.CLS_LEGACY_IMAGE,                          # 2
            materials.CLS_CLIP,                                  # 3
            "bb74aa1e-0000-0000-0000-000000000000",              # 4 CLS_IMAGE_SOURCE
            materials.P_NAME,                                    # 5
            "64e99530-cc1b-11d2-8bf3-00a0243e3672",              # 6 diffuse port / color subobj class
            "64efb1f0-cc1b-11d2-8bf3-00a0243e3672",              # 7 specular port / color subobj class
            "64fbeb70-cc1b-11d2-8bf3-00a0243e3672",              # 8 shiny
            materials.P_RGBA_R,                                  # 9
            materials.P_RGBA_G,                                  # 10
            materials.P_RGBA_B,                                  # 11
            materials.P_RGBA_A,                                  # 12
            "d7f221a0-58f4-11d0-8552-00a02417d029",              # 13 material surface port
        ]
        diug_body = b"".join(struct.pack("<H", idx) + uuid.UUID(g).bytes_le for idx, g in enumerate(guids))
        guids_data = b"DIUG0010" + struct.pack("<I", len(diug_body)) + diug_body

        def _rec_str(lead, pid, s):
            b = s.encode("utf-16-le")
            return bytes([lead]) + struct.pack("<HH", pid, records.VT_LPWSTR) + _cnum(len(s)) + b

        def _rec_f32(lead, pid, v):
            return bytes([lead]) + struct.pack("<HHf", pid, records.VT_R4, v)

        def _ref_blk(handle, cls=0):
            return b"\x06\xb0\xff\xff\xff\xff" + _cnum(handle) + struct.pack("<H", cls)

        def _conn_blk(conns):
            # 01 01 + 00 <u32 sz> <u16 n> <entries...> <blocks...>
            entries = bytearray(struct.pack("<H", len(conns)))
            blocks = bytearray()
            for gid_idx, target_h in conns:
                entries.extend(struct.pack("<HHHH", 3, 1, gid_idx, 7))
                rb = _ref_blk(target_h)
                blocks.extend(b"\x02" + struct.pack("<I", len(rb)) + rb)
            inner = bytes(entries + blocks)
            return b"\x01\x01\x00" + struct.pack("<I", len(inner)) + inner

        def _obj_blk(handle, pbase, payload):
            hdr = b"\x03" + _cnum(handle) + struct.pack("<HH", 0, pbase)
            full = hdr + payload
            return b"\x03" + struct.pack("<I", len(full)) + full

        # 1. Image Source (h=5): path string
        src_payload = _rec_str(0x04, 5, r"Pictures\hero.png")
        src_blk = _obj_blk(5, 4, src_payload)

        # 2. ImageClip (h=4): name + ref to source h=5
        clip_payload = _rec_str(0x04, 5, "hero_clip") + _ref_blk(5)
        clip_blk = _obj_blk(4, 3, clip_payload)

        # 3. Legacy Image shader (h=3): strings "Image", "UV0" + ref to clip h=4
        img_payload = _rec_str(0x84, 5, "Image") + _rec_str(0x04, 5, "UV0") + _ref_blk(4)
        img_blk = _obj_blk(3, 2, img_payload)

        # 4. Diffuse RGBA subobject (h=2)
        diff_recs = (
            b"\x48\x06\x00\x04\x00"
            + _rec_f32(0x84, 9, 0.25)
            + _rec_f32(0x84, 10, 0.5)
            + _rec_f32(0x84, 11, 0.75)
            + _rec_f32(0x04, 12, 1.0)
        )
        diff_blk = _obj_blk(2, 6, b"\x01" + struct.pack("<I", len(diff_recs)) + diff_recs)

        # 5. Specular RGBA subobject (h=6)
        spec_recs = (
            b"\x48\x07\x00\x04\x00"
            + _rec_f32(0x84, 9, 0.9)
            + _rec_f32(0x84, 10, 0.9)
            + _rec_f32(0x04, 11, 0.9)
        )
        spec_blk = _obj_blk(6, 7, b"\x01" + struct.pack("<I", len(spec_recs)) + spec_recs)

        # 6. Legacy Phong shader (h=1): shiny=42.0, diffuse connected to img h=3, refs to subobjects h=2, h=6
        phong_recs = (
            b"\x48\x01\x00\x04\x00"
            + _rec_str(0x84, 5, "Phong")
            + _rec_f32(0x04, 8, 42.0)
            + _conn_blk([(6, 3)])
        )
        phong_payload = b"\x01" + struct.pack("<I", len(phong_recs)) + phong_recs + _ref_blk(2) + _ref_blk(6)
        phong_blk = _obj_blk(1, 1, phong_payload)

        # 7. CLS_MATERIAL (h=0): name="LegacyMat", surface port connected to Phong h=1
        mat_recs = (
            b"\x48\x00\x00\x04\x00"
            + _rec_str(0x04, 5, "LegacyMat")
            + _conn_blk([(13, 1)])
        )
        mat_blk = _obj_blk(0, 0, b"\x01" + struct.pack("<I", len(mat_recs)) + mat_recs)

        sources_data = records.MAGIC + (b"\x00" * 8) + src_blk + clip_blk + img_blk + diff_blk + spec_blk + phong_blk + mat_blk
        cf = cfb.CompoundFile(_cfb_with_tlshell_streams([("Sources", sources_data), ("Sources_GUIDS", guids_data)]))
        mats, shaders = materials.read(cf)
        self.assertEqual(materials.read.warnings, [])
        self.assertIn("None.LegacyMat", mats)
        surf = mats["None.LegacyMat"].ports["surface"]
        self.assertEqual(surf.progid, "Softimage.material-phong.1.0")
        self.assertAlmostEqual(surf.params["shiny"], 42.0, places=5)
        self.assertIsInstance(surf.params["diffuse"], materials.Link)
        img_sh = surf.params["diffuse"].shader
        self.assertEqual(img_sh.progid, "Softimage.txt2d-image-explicit.1.0")
        self.assertEqual(img_sh.clip, 4)
        self.assertEqual(img_sh.params["tspace_id"], "UV0")
        self.assertAlmostEqual(surf.params["specular"]["red"], 0.9, places=5)
        clip_name, paths = materials.clip_paths(cf, img_sh.clip)
        self.assertEqual(clip_name, "hero_clip")
        self.assertEqual(paths, [r"Pictures\hero.png"])

    def test_scene_object_neutral_pose_defaults_and_guids(self):
        so = scene.SceneObject("Limb")
        self.assertEqual(so.neutral.pos, [0.0, 0.0, 0.0])
        self.assertEqual(so.neutral.rot, [0.0, 0.0, 0.0])
        self.assertEqual(so.neutral.scl, [1.0, 1.0, 1.0])
        self.assertEqual(len(scene.KINE_NEUTRAL["pos"]), 3)
        self.assertEqual(len(scene.KINE_NEUTRAL["rot"]), 3)
        self.assertEqual(len(scene.KINE_NEUTRAL["scl"]), 3)

    def test_envelope_static_kine_and_rle_weights(self):
        import math

        sk_buf = bytearray(128)
        sk_buf[20:28] = b"FSRT1010"
        struct.pack_into("<3d", sk_buf, 20 + 14, 1.0, 2.0, 1.0)
        struct.pack_into("<3d", sk_buf, 20 + 39, 0.5, 2.0, -1.5)
        sk_buf[85:89] = b"ATOR"
        struct.pack_into("<3d", sk_buf, 85 + 13, math.pi / 2.0, 0.0, -math.pi / 4.0)
        sk_obj = types.SimpleNamespace(start=0, end=len(sk_buf))
        tr = envelope.read_static_kine(bytes(sk_buf), sk_obj)
        self.assertIsNotNone(tr)
        self.assertEqual(tr.pos, [0.5, 2.0, -1.5])
        self.assertEqual(tr.scl, [1.0, 2.0, 1.0])
        self.assertAlmostEqual(tr.rot[0], 90.0, places=5)
        self.assertAlmostEqual(tr.rot[1], 0.0, places=5)
        self.assertAlmostEqual(tr.rot[2], -45.0, places=5)

        def enc_cnum(val: int) -> bytes:
            for width, base_bits, tag in ((1, 4, 0xF), (2, 12, 0xE), (3, 20, 0xD), (4, 28, 0xC)):
                if val < (1 << base_bits):
                    lead = (tag << 4) | (val & 0xF)
                    rest = val >> 4
                    return bytes([lead] + [(rest >> (8 * i)) & 0xFF for i in range(width - 1)])
            raise ValueError(val)

        # 2 deformers x 4 verts = 8 slots; col 0: v0=100%, v1=40%; skip 3 slots -> col 1: v1=60%, v2=100%
        payload = bytearray()
        payload += enc_cnum(2)
        payload += enc_cnum(0)
        payload += b"\x00" * (1 + 2 * 5)
        payload += enc_cnum(4)
        payload += b"\x00" * (4 * 4)
        payload += enc_cnum((0 << 16) | 2) + struct.pack("<ff", 100.0, 40.0)
        payload += enc_cnum((3 << 16) | 2) + struct.pack("<ff", 60.0, 100.0)

        ew_buf = (
            b"\x01" + struct.pack("<I", 4) + b"\x00" * 4
            + b"\x19" + struct.pack("<I", len(payload)) + bytes(payload)
        )
        ew_obj = types.SimpleNamespace(body=0, end=len(ew_buf))
        cols = envelope.read_envelope_weights(ew_buf, ew_obj)
        self.assertEqual(len(cols), 2)
        self.assertEqual(len(cols[0]), 2)
        self.assertEqual(cols[0][0][0], 0)
        self.assertAlmostEqual(cols[0][0][1], 1.0, places=5)
        self.assertEqual(cols[0][1][0], 1)
        self.assertAlmostEqual(cols[0][1][1], 0.4, places=5)
        self.assertEqual(cols[1][0][0], 1)
        self.assertAlmostEqual(cols[1][0][1], 0.6, places=5)
        self.assertEqual(cols[1][1][0], 2)
        self.assertAlmostEqual(cols[1][1][1], 1.0, places=5)


if __name__ == "__main__":
    unittest.main()
