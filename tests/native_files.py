# SPDX-License-Identifier: GPL-3.0-or-later
"""Builds small native scenes byte by byte, in the layout docs/native-format.md describes.

No Softimage file may be put in this repository, so the tests make their own. `Stream` writes one model's
object stream and `compound_file` puts the streams in an OLE container; the result opens like a real .scn.
"""

from __future__ import annotations

import struct
import uuid

from io_scene_softimage.native_scn import animation, envelope, scene

GUID = {kind: guid for guid, kind in scene.KIND.items()}
KINEMATICS = {"local": scene.KINE_LOCAL, "global": scene.KINE_GLOBAL}
IDENTITY = ((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1))


# ---------------------------------------------------------------------- scalars
def cnum(value: int) -> bytes:
    for width, tag in enumerate((0xF0, 0xE0, 0xD0, 0xC0)):
        if value < 1 << (4 + 8 * width):
            return bytes([tag | value & 15]) + (value >> 4).to_bytes(width, "little")
    raise ValueError(value)


def cdouble(value: float) -> bytes:
    short = {0.0: b"\xff", 1.0: b"\xfe", -1.0: b"\xfd"}
    return short.get(value) or b"\xfc" + struct.pack("<d", value)


def sized(marker: int, payload: bytes) -> bytes:
    return bytes([marker]) + struct.pack("<I", len(payload)) + payload


# ---------------------------------------------------------------------- object streams
class Stream:
    """One model's object stream. `owner` is the number by which references name it."""

    def __init__(self, owner: int, model: str | None = None):
        self.owner = owner
        self.ids: dict[str, int] = {}
        name = {scene.P_NAME: model} if model else {}
        self.data = b"\x00" + struct.pack("<I", 0) + self._parameters(name)

    def _id(self, guid: str) -> int:
        return self.ids.setdefault(guid, len(self.ids) + 1)

    def _parameters(self, values: dict) -> bytes:
        out = b"\x48" + struct.pack("<HH", 0, 3)                          # group header
        for guid, value in values.items():
            if isinstance(value, bool):
                kind, data = 0x0B, bytes([value])
            elif isinstance(value, str):
                kind, data = 0x1F, cnum(len(value)) + value.encode("utf-16-le")
            else:
                kind, data = 0x05, cdouble(float(value))
            out += b"\x84" + struct.pack("<HH", self._id(guid), kind) + data
        return sized(1, out + b"\x01\x00\x00")

    def add(self, handle: int, guid: str, parameters: dict | None = None, refs=(), payload: bytes = b"") -> None:
        """An object. `refs` holds handles of this stream, or (other Stream, handle)."""
        body = b"\x03" + cnum(handle) + struct.pack("<HH", 1, self._id(guid)) + self._parameters(parameters or {})
        body += payload
        for ref in refs:
            stream, number = ref if isinstance(ref, tuple) else (self, ref)
            body += sized(3, (b"\x06" if stream is self else b"\x0e") + cnum(stream.owner) + cnum(number)
                          + struct.pack("<H", 1))
        self.data += sized(3, body)

    def node(self, handle: int, name: str, kind: str, position=(0, 0, 0), children=(), primitive=None,
             curves=None, world=None) -> None:
        """An X3D object with its body, primitive and kinematics, which use the handles after its own."""
        body, shape, kine, local, world_state = range(handle + 1, handle + 6)
        self.add(handle, GUID["x3d"], {scene.P_NAME: name}, [body, *children])
        self.add(body, GUID["body"], refs=[shape, kine])
        self.add(shape, GUID[kind], **(primitive or {}))
        self.kinematics(kine, local, world_state, position, world or position, curves or {})

    def kinematics(self, handle: int, local: int, world_state: int, position, world, curves: dict) -> None:
        self.add(handle, GUID["kinematics"], refs=[world_state, local])
        entries = b"".join(b"\x01\x00" + struct.pack("<H", self._id(scene.KINE_LOCAL[key][axis])) + b"\x07\x00"
                           for key, axis in curves)
        self.add(local, GUID["kine_local"], dict(zip(scene.KINE_LOCAL["pos"], position)), list(curves.values()),
                 entries)
        self.add(world_state, GUID["kine_global"], dict(zip(scene.KINE_GLOBAL["pos"], world)))

    def bytes(self) -> bytes:
        return b"IGAM" + b"\0" * 8 + self.data

    def guid_table(self) -> bytes:
        table = b"".join(struct.pack("<H", index) + uuid.UUID(guid).bytes_le for guid, index in self.ids.items())
        return b"DIUG0010" + struct.pack("<I", len(table)) + table


def polygon_mesh(points, polygons) -> bytes:
    """The geometry block of a frozen polygon mesh (XSI 3.x layout)."""
    nodes = [vertex for polygon in polygons for vertex in polygon]
    edges = {frozenset(pair) for polygon in polygons for pair in zip(polygon, polygon[1:] + polygon[:1])}
    out = cnum(len(points)) + cnum(len(edges) + 1) + cnum(len(polygons)) + cnum(len(nodes)) + b"\x21\x07\x10\x00\x00"
    out += b"\xf1" + cnum(len(points)) + b"\xf0" + cnum(len(points)) + cnum(len(nodes)) + b"\xf0"
    out += b"".join(cnum(vertex) + b"\0" for vertex in nodes)
    out += cnum(len(points)) * 2 + cnum(64) + b"".join(cdouble(float(c)) for point in points for c in point)
    out += cnum(len(nodes)) + cnum(len(polygons)) + cnum(8) + cnum(0)
    node = 0
    for polygon in polygons:
        out += cnum(len(polygon)) + b"".join(cnum(node + i) for i in range(len(polygon)))
        node += len(polygon)
    return b"\x01\x0d" + struct.pack("<I", len(out) + 5) + sized(14, out)


def cluster(elements) -> bytes:
    return sized(25, b"\0" + cnum(len(elements)) + b"".join(map(cnum, elements)))


def weight_map(rows) -> bytes:
    """Deformers x points weights in percent; every run holds one deformer's row."""
    points = len(rows[0])
    out = cnum(len(rows)) + cnum(0) + b"\0" + b"\0" * 5 * len(rows) + cnum(points) + b"\0" * 4 * points
    return sized(25, out + b"".join(cnum(points) + struct.pack(f"<{points}f", *row) for row in rows))


def matrix_bind(matrix=IDENTITY) -> bytes:
    """A bind matrix as 16 compact doubles (row vectors)."""
    return b"".join(cdouble(float(matrix[column][row])) for row in range(4) for column in range(4))


def srt_bind(position=(0, 0, 0), radians=(0, 0, 0), scaling=(1, 1, 1)) -> bytes:
    """A bind matrix as scaling, translation and Euler angles."""
    chunk = struct.pack("<H3dB3d", 0, *scaling, 0, *position) + b"ATOR" + struct.pack("<IIB3d", 0, 25, 0, *radians)
    return b"FSRT1010" + struct.pack("<I", len(chunk)) + chunk


def fcurve(keys) -> bytes:
    """A linear F-curve through (seconds, value)."""
    limit = struct.unpack("<d", b"\xff" * 6 + b"\xef\x7f")[0]
    return struct.pack("<3dII", 0.0, -limit, limit, 2, len(keys)) + b"".join(
        struct.pack("<7dI", time, value, value, time, value, time, value, 2) for time, value in keys)


# ---------------------------------------------------------------------- container
def compound_file(streams: dict[str, bytes]) -> bytes:
    """An OLE compound file with these streams; storages follow from their paths."""
    size, end, free, none = 512, 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFF
    paths = [""]
    for path in streams:
        parts = path.split("/")
        paths.extend(p for n in range(1, len(parts) + 1) if (p := "/".join(parts[:n])) not in paths)
    directory_sectors = -(-len(paths) * 128 // size)
    data_sectors = {path: -(-len(data) // size) for path, data in streams.items()}
    fat_sectors = 1
    while fat_sectors * size // 4 < fat_sectors + directory_sectors + sum(data_sectors.values()):
        fat_sectors += 1
    fat = [0xFFFFFFFD] * fat_sectors
    body = []

    def chain(count: int) -> int:
        first = len(fat)
        fat.extend([*range(first + 1, first + count), end] if count else [])
        return first if count else end

    directory = chain(directory_sectors)
    entries = b""
    for index, path in enumerate(paths):
        children = [i for i, p in enumerate(paths) if i and p.rpartition("/")[0] == path]
        siblings = [i for i in range(index + 1, len(paths)) if index
                    and paths[i].rpartition("/")[0] == path.rpartition("/")[0]]
        data = streams.get(path)
        name = (path.rpartition("/")[2] or "Root Entry").encode("utf-16-le")
        start = 0 if data is None else chain(data_sectors[path])
        if data is not None:
            body.append(data.ljust(data_sectors[path] * size, b"\0"))
        entries += name.ljust(64, b"\0") + struct.pack(
            "<HBBIII36xIQ", len(name) + 2, 5 if not index else 1 if data is None else 2, 1, none,
            siblings[0] if siblings else none, children[0] if children else none,
            start if index else end, len(data or b""))
    header = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1".ljust(24, b"\0") + struct.pack("<HHHHH6x", 0x3E, 3, 0xFFFE, 9, 6)
    header += struct.pack("<IIIIIIIII", 0, fat_sectors, directory, 0, 0, end, 0, end, 0)      # no small streams
    header += struct.pack("<109I", *range(fat_sectors), *[free] * (109 - fat_sectors))
    fat += [free] * (fat_sectors * size // 4 - len(fat))
    return (header + struct.pack(f"<{len(fat)}I", *fat) + entries.ljust(directory_sectors * size, b"\0")
            + b"".join(body))


ROOT_STORAGE = "TLShell/Objects/Scene_Root"


def scene_file(root: Stream, *models: Stream) -> bytes:
    storages = [ROOT_STORAGE, *(f"{ROOT_STORAGE}/Scene.Models/InternalModel{n + 1}" for n in range(len(models)))]
    streams = {}
    for storage, stream in zip(storages, (root, *models)):
        streams[storage + "/Objects"], streams[storage + "/GUIDS"] = stream.bytes(), stream.guid_table()
    return compound_file(streams)


# ---------------------------------------------------------------------- a skinned character
PLANK = [(0, 0, 0), (4, 0, 0), (4, 1, 0), (0, 1, 0), (8, 0, 0), (8, 1, 0)]


def skinned_scene() -> bytes:
    """A plank of two quads, skinned to two bones that belong to another model.

    The first quad follows Upper (at the origin), the far edge Lower (4 along X), which turns 90 degrees about
    its Z axis within one second. The mesh was skinned 10 above the place where it stands now, and an unrelated
    null in its own model is also called Lower."""
    body, rig = Stream(1), Stream(2, "Rig")
    turn = {("rot", 2): 40}
    rig.node(10, "Upper", "bone", children=[20])
    rig.node(20, "Lower", "bone", (4, 0, 0), curves=turn)
    rig.add(40, animation.CLS_FCURVE, payload=fcurve([(0.0, 0.0), (1.0, 90.0)]))
    rig.add(41, envelope.CLS_BIND, payload=matrix_bind())
    rig.add(42, envelope.CLS_BIND, payload=srt_bind((4, 0, 0)))
    body.node(10, "Plank", "polymsh", primitive={
        "payload": polygon_mesh(PLANK, [[0, 1, 2, 3], [1, 4, 5, 2]])})
    body.node(20, "Lower", "null", (0, 0, 50))
    body.add(30, envelope.CLS_POINT_CLUSTER, payload=cluster(range(6)))
    body.add(31, envelope.CLS_WEIGHTS, payload=weight_map([[100, 100, 100, 100, 0, 0], [0, 0, 0, 0, 100, 100]]))
    body.add(32, envelope.CLS_BIND, payload=srt_bind((0, 10, 0)))
    body.add(33, envelope.CLS_ENVELOPE, refs=[12, 15, 15, 30, 31, 32, 31, (rig, 41), (rig, 15), (rig, 42), (rig, 25)])
    return scene_file(body, rig)
