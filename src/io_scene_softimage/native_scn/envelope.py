# SPDX-License-Identifier: GPL-3.0-or-later
"""Envelopes (skinning) of native scenes.

Reverse engineered from the Half-Life 2 source scenes (XSI 3.0 - 3.51), see docs/native-format.md:

* The envelope operator (class 470cf890) refers to: the polymsh it deforms, the mesh's global kinematic
  state, the point cluster it applies to (e4dd8e40), the weight map (c0fbfe80), then one pair per deformer:
  the deformer's bind matrix object (12f18b50) followed by the deformer's global kinematic state. When the
  skeleton belongs to another model, the pairs are references into that model's stream (Obj.external).
* Bind matrix objects hold the deformer's global transform when the envelope was applied, in one of two
  layouts: 16 compact doubles (records.cdouble), a 4x4 matrix in row-vector convention (translation in the
  last row); or, in later versions, an FSRT1010 chunk with scaling, translation and Euler angles.
* Between the weight map and the first pair stands one more bind matrix object, without a kinematic state:
  the global transform of the mesh itself when the envelope was applied. Softimage places the points with it
  and then moves them by the deformers only, whatever the mesh's present transform.
* The weight map holds, after its parameter block: <u8> <u32 size> <deformer count> <number> <u8>, five bytes
  per deformer (display colours), the point count, a float32 per point, then a run-length encoded deformer x
  point matrix of float32 weights in percent. Each run is a compact number v = (skip << 16) | count followed
  by `count` float32 values: skip `skip` cells (zero weight), then store `count` cells. Rows are deformers in
  operator order; columns are the cluster's points. A point's weights usually sum to 100, but single weights
  may be negative or above 100.
"""

from __future__ import annotations

import struct

import numpy as np

from .. import convert
from .records import Lost, cdouble, cnum

CLS_ENVELOPE = "470cf890-d3aa-11d0-996c-00a0243f0e60"
CLS_WEIGHTS = "c0fbfe80-e7f4-11d0-996d-00a0243f0e60"
CLS_BIND = "12f18b50-d380-11d0-9225-08003629ea02"
CLS_POINT_CLUSTER = "e4dd8e40-1e1c-11d0-aa2e-00a0243e34c4"


def _srt_matrix(d: bytes, obj) -> np.ndarray | None:
    """FSRT1010 <u32 size> <u16> <3 f64 scaling> <u8> <3 f64 translation> ATOR <u32> <u32 size = 25>
    <u8 kind = 0> <3 f64 XYZ angles in radians>."""
    p = d.find(b"FSRT1010", obj.body, obj.end)
    if p < 0 or p + 100 > obj.end or d[p + 63:p + 67] != b"ATOR":
        return None
    size, kind = struct.unpack_from("<IB", d, p + 71)
    if size != 25 or kind != 0:
        return None
    scaling = struct.unpack_from("<3d", d, p + 14)
    translation = struct.unpack_from("<3d", d, p + 39)
    angles = np.degrees(struct.unpack_from("<3d", d, p + 76))
    matrix = convert.transform_matrix(translation, tuple(angles), scaling)
    return matrix if np.isfinite(matrix).all() else None


def bind_matrix(d: bytes, obj) -> np.ndarray | None:
    """The 4x4 bind matrix (column-vector convention) of a 12f18b50 object, or None."""
    matrix = _srt_matrix(d, obj)
    if matrix is not None:
        return matrix
    for start in range(obj.body, min(obj.end, obj.body + 128)):
        try:
            q = start
            values = []
            for _ in range(16):
                if d[q] < 0xF8:
                    raise Lost("not a compact double")
                value, q = cdouble(d, q)
                values.append(value)
        except (Lost, IndexError, struct.error):
            continue
        matrix = np.array(values).reshape(4, 4)
        if abs(matrix[3, 3] - 1.0) < 1e-6 and np.allclose(matrix[:3, 3], 0.0, atol=1e-6):
            return matrix.T
    return None


def decode_weights(d: bytes, obj) -> np.ndarray | None:
    """deformers x points weight matrix (percent) of a c0fbfe80 object, or None when it is damaged."""
    try:
        p = obj.body + 5 + struct.unpack_from("<I", d, obj.body + 1)[0]      # past the parameter block
        end = p + 5 + struct.unpack_from("<I", d, p + 1)[0]
        deformers, p = cnum(d, p + 5)
        _unknown, p = cnum(d, p)
        points, p = cnum(d, p + 1 + 5 * deformers)
    except (Lost, IndexError, struct.error):
        return None
    if end > obj.end or not deformers or not points or p + 4 * points > end:
        return None
    matrix = _runs(d, p + 4 * points, end, deformers, points)
    return matrix if matrix is not None and np.isfinite(matrix).all() else None


def _runs(d: bytes, p: int, end: int, deformers: int, points: int) -> np.ndarray | None:
    cells = deformers * points
    if cells > 1 << 28:
        return None
    out = np.zeros(cells, dtype=np.float32)
    cell = 0
    try:
        while cell < cells and p < end:
            v, p = cnum(d, p)
            count, skip = v & 0xFFFF, v >> 16
            cell += skip
            if cell + count > cells or p + 4 * count > end:
                return None
            if count:
                out[cell:cell + count] = np.frombuffer(d, dtype="<f4", count=count, offset=p)
                p += 4 * count
                cell += count
    except (Lost, IndexError):
        return None
    return out.reshape(deformers, points) if cell == cells else None


def _named_owner(obj):
    while obj is not None:
        name = obj.params.get(3)
        if isinstance(name, str) and name:
            return obj
        obj = obj.parent
    return None


def _bmsh_bind_matrices(st, primitive, deformer_count):
    """The target bind matrix and ordered deformer matrices of an early envelope operator."""
    for op in st.objects:
        if not any(handle == primitive.handle for handle, _cls, _pos in op.refs):
            continue
        matrices = []
        for handle, _cls, _pos in op.refs:
            ref = st.by_handle.get(handle)
            if ref is None:
                continue
            matrix = bind_matrix(st.data, ref)
            if matrix is not None:
                matrices.append((ref, matrix))
        target_index = next(
            (
                index for index, (obj, _matrix) in enumerate(matrices)
                if obj.parent is primitive.parent
            ),
            None,
        )
        if target_index is None:
            continue
        deformers = matrices[target_index + 1:target_index + 1 + deformer_count]
        if len(deformers) == deformer_count:
            return matrices[target_index][1], [matrix for _obj, matrix in deformers]
    return None, []


def _attach_bmsh(sc) -> None:
    from .materials import cluster_elements

    for target in sc.objects:
        if target.kind != "polymsh" or target.mesh is None or target.mesh.layout != "BMSH":
            continue
        body = getattr(target, "body", None)
        if body is None:
            continue
        st = body[0]
        group = next(
            (
                obj for obj in st.objects
                if isinstance(obj.params.get(3), str)
                and obj.params[3].casefold() == "for_envelope"
            ),
            None,
        )
        if group is None:
            continue
        deformers = []
        for handle, _cls, _pos in group.refs:
            obj = st.by_handle.get(handle)
            owner = _named_owner(obj) if obj is not None else None
            if owner is not None:
                deformers.append((owner.params[3], owner))
        clusters = {}
        prefix = "envelopselcls"
        for obj in st.objects:
            name = obj.params.get(3)
            if not isinstance(name, str) or not name.casefold().startswith(prefix):
                continue
            suffix = name[len(prefix):]
            if suffix and not suffix.isdigit():
                continue
            index = int(suffix) if suffix else 0
            elements = cluster_elements(st, obj)
            if elements:
                clusters[index] = elements
        if not deformers or set(clusters) != set(range(len(deformers))):
            continue
        mesh_bind, deformer_binds = _bmsh_bind_matrices(st, target.primitive, len(deformers))
        if mesh_bind is not None:
            target.mesh_bind_matrix = mesh_bind
        if len(deformer_binds) == len(deformers):
            scene_objects = {
                (id(so.body[0]), so.handle): so
                for so in sc.objects
                if getattr(so, "body", None) is not None
            }
            for (_name, owner), matrix in zip(deformers, deformer_binds):
                deformer = scene_objects.get((id(st), owner.handle))
                if deformer is not None and deformer.bind_matrix is None:
                    deformer.bind_matrix = matrix
        else:
            sc.warnings.append(
                f"{target.name}: legacy envelope bind matrices could not be decoded"
            )
        nodes = {
            name: so for so in sc.objects for name, owner in deformers
            if getattr(so, "body", None) == (st, owner)
        }
        used = set()
        envelope = {}
        valid = True
        for index, (name, _owner) in enumerate(deformers):
            vertices = clusters[index]
            current = set(vertices)
            if (
                len(current) != len(vertices)
                or used.intersection(current)
                or any(vertex < 0 or vertex >= len(target.mesh.points) for vertex in vertices)
            ):
                valid = False
                break
            used.update(current)
            envelope[name] = (
                np.asarray(vertices, dtype=np.int64),
                np.ones(len(vertices), dtype=np.float32),
            )
        if valid:
            target.envelope, target.envelope_nodes = envelope, nodes


def _links(sc, st, obj) -> list[tuple]:
    """(stream, object or None) for every reference of `obj`, in file order, also into other streams."""
    owners = {}
    for other in sc.models.values():
        if other.owner is not None:
            owners.setdefault(other.owner, []).append(other)
    found = [(pos, st, st.by_handle.get(handle)) for handle, _cls, pos in obj.refs]
    for owner, handle, pos in obj.external:
        other = next((s for s in owners.get(owner, ()) if handle in s.by_handle), None)
        found.append((pos, other, other.by_handle[handle] if other is not None else None))
    return [(stream, target) for _pos, stream, target in sorted(found, key=lambda item: item[0])]


def attach(sc) -> None:
    """Fill `envelope` ({deformer name: (vertices, weights)}, 1.0 = 100 %), `envelope_nodes` and `envelope_bind` on
    enveloped polymsh objects and `bind_matrix` (Softimage global 4x4) on their deformers."""
    by_primitive = {}
    for so in sc.objects:
        if so.kind == "polymsh" and so.primitive is not None and so.mesh is not None:
            body = getattr(so, "body", None)
            if body is not None:
                by_primitive[(id(body[0]), so.primitive.handle)] = so
    for st in sc.models.values():
        for op in st.objects:
            if st.guid(op.pbase) != CLS_ENVELOPE or not (op.refs or op.external):
                continue
            links = [(stream, obj) for stream, obj in _links(sc, st, op) if obj is not None]
            target = next((by_primitive[(id(stream), obj.handle)] for stream, obj in links
                           if (id(stream), obj.handle) in by_primitive), None)
            problem = _attach_operator(sc, target, links) if target is not None else ""
            if problem:
                sc.warnings.append("%s: imported without its envelope (skinning): %s" % (target.name, problem))
    _attach_bmsh(sc)


def _attach_operator(sc, target, links) -> str:
    """Store one envelope operator's data on its target. Returns why that is not possible, or ""."""
    from .materials import cluster_elements

    def first(guid):
        return next(((stream, obj) for stream, obj in links if stream.guid(obj.pbase) == guid), None)

    kine_owner = getattr(sc, "kine_global_owner", {})
    pairs, own = [], None
    for (stream, obj), (next_stream, following) in zip(links, links[1:]):
        if stream.guid(obj.pbase) != CLS_BIND:
            continue
        deformer = kine_owner.get(id(next_stream), {}).get(following.handle)
        if deformer is not None:
            pairs.append((stream, obj, deformer))
        elif not pairs and own is None:
            own = (stream, obj)
    weights, cluster = first(CLS_WEIGHTS), first(CLS_POINT_CLUSTER)
    if weights is None or not pairs:
        return "its deformers or weights were not found"
    matrix = decode_weights(weights[0].data, weights[1])
    if matrix is None or len(matrix) != len(pairs):
        return "its weights could not be decoded"
    points, stored = len(target.mesh.points), matrix.shape[1]
    columns = cluster_elements(*cluster) if cluster is not None else None
    if not columns or len(columns) != stored:
        columns = range(stored) if stored == points else None
    if columns is None or max(columns) >= points:
        return "its weights are for %d points, but the stored mesh has %d" % (stored, points)
    vertex_of_column = np.asarray(columns, dtype=np.int64)
    envelope, nodes = {}, {}
    for row, (stream, bind_obj, deformer) in enumerate(pairs):
        nonzero = np.flatnonzero(np.abs(matrix[row]) > 1e-6)
        if len(nonzero):
            name = deformer.name if deformer.name not in envelope else deformer.full_name
            envelope[name] = (vertex_of_column[nonzero], matrix[row, nonzero] / 100.0)
            nodes[name] = deformer
        bind = bind_matrix(stream.data, bind_obj)
        if bind is not None and getattr(deformer, "bind_matrix", None) is None:
            deformer.bind_matrix = bind
    target.envelope, target.envelope_nodes = envelope, nodes
    if own is not None:
        target.envelope_bind = bind_matrix(own[0].data, own[1])
    return ""
