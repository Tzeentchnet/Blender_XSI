# SPDX-License-Identifier: GPL-3.0-or-later
"""Decode native Softimage .scn envelope skinning, static bind poses, and pose constraints."""

from __future__ import annotations

import math
import struct

from . import records

CLS_ENVELOPOP = "470cf890-d3aa-11d0-996c-00a0243f0e60"
CLS_ENVELOPE_WEIGHTS = "c0fbfe80-e7f4-11d0-996d-00a0243f0e60"
CLS_STATIC_KINE = "12f18b50-d380-11d0-9225-08003629ea02"
CLS_KINEMATICS = "d557cf35-57e3-11d2-8b5a-00a024ee586f"
CLS_KINE_GLOBAL = "7abf1486-448d-11d0-be37-00a024ee478d"
CLS_POSE_CONSTRAINT = "d42bbf71-3c47-11d2-8b42-00a024ee586f"
CLS_POSE_CONSTRAINT_OP = "e432f6e1-8f4a-11d0-be4d-00a024ee478d"

P_POSE_CNS_BLEND = "4a984973-4662-11d5-b8bd-00a0c92469be"
P_POSE_CNS_ACTIVE = "a68c9423-af5b-11d2-bbd4-000000000000"


class Deformer:
    """Single deformer binding on an enveloped mesh."""

    def __init__(self, target, bind_pose, weights):
        self.target = target
        self.bind_pose = bind_pose
        self.weights = weights


class Envelope:
    """Skin deformers and normalized [0..1] vertex weights for a polymsh."""

    def __init__(self, deformers):
        self.deformers = deformers


class PoseConstraint:
    """Softimage Pose Constraint targeting another SceneObject with a local offset."""

    def __init__(self, target, offset, active=True, blend=1.0):
        self.target = target
        self.offset = offset
        self.active = active
        self.blend = blend


def read_static_kine(data: bytes, obj):
    """Decode a StaticKineState object's FSRT1010 + ATOR bind transform into a Transform."""
    from .scene import Transform

    fi = data.find(b"FSRT1010", obj.start, obj.end)
    ai = data.find(b"ATOR", obj.start, obj.end)
    if fi < 0 or ai < 0:
        return None
    if fi + 63 > obj.end or ai + 37 > obj.end:
        return None
    try:
        scl = list(struct.unpack_from("<3d", data, fi + 14))
        pos = list(struct.unpack_from("<3d", data, fi + 39))
        rot_rad = struct.unpack_from("<3d", data, ai + 13)
    except struct.error:
        return None
    tr = Transform()
    tr.pos = pos
    tr.rot = [math.degrees(r) for r in rot_rad]
    tr.quat = [0.0, 0.0, 0.0, 0.0]
    tr.scl = scl
    return tr


def read_envelope_weights(data: bytes, obj) -> list[list[tuple[int, float]]] | None:
    """Decode an Envelope_Weights property object into per-deformer [(vertex_idx, weight_0_to_1), ...]."""
    if obj.body + 5 > obj.end:
        return None
    try:
        param_size = struct.unpack_from("<I", data, obj.body + 1)[0]
        p0 = obj.body + 5 + param_size
        if p0 + 5 > obj.end or data[p0] != 0x19:
            return None
        bsize = struct.unpack_from("<I", data, p0 + 1)[0]
    except struct.error:
        return None
    if p0 + 5 + bsize > obj.end:
        return None
    payload = data[p0 + 5 : p0 + 5 + bsize]
    try:
        ndef, p = records.cnum(payload, 0)
        _z0, p = records.cnum(payload, p)
        p += 1 + ndef * 5
        npts, p = records.cnum(payload, p)
        p += npts * 4
    except (records.Lost, IndexError):
        return None
    if ndef < 0 or npts < 0 or p > len(payload):
        return None

    cols: list[list[tuple[int, float]]] = [[] for _ in range(ndef)]
    total = ndef * npts
    idx = 0
    while idx < total and p < len(payload):
        try:
            v, p = records.cnum(payload, p)
        except (records.Lost, IndexError):
            break
        nz = v & 0xFFFF
        zs = v >> 16
        idx += zs
        if p + nz * 4 > len(payload):
            break
        for _ in range(nz):
            (w,) = struct.unpack_from("<f", payload, p)
            p += 4
            di = idx // npts
            vi = idx % npts
            if 0 <= di < ndef and w > 0.0:
                cols[di].append((vi, w / 100.0))
            idx += 1
    return cols


def _ordered_refs(st, obj) -> list[tuple[int, int]]:
    """Return all in-stream (0x06) and cross-stream (0x0E) references in `obj` in byte order."""
    d = st.data
    om = st.markers["object"]
    gaps, cur = [], obj.body
    for child in obj.children:
        gaps.append((cur, child.start))
        cur = child.end
    gaps.append((cur, obj.end))

    out: list[tuple[int, int]] = []
    for lo, hi in gaps:
        p = lo
        while p < hi:
            p = d.find(bytes([om]), p, hi)
            if p < 0 or p + 6 > hi:
                break
            tag = d[p + 5]
            if tag in (0x06, 0x0E):
                try:
                    size = struct.unpack_from("<I", d, p + 1)[0]
                    if 5 <= size <= 16 and p + 5 + size <= hi:
                        _kind, q = records.cnum(d, p + 6)
                        h, q = records.cnum(d, q)
                        if q + 2 == p + 5 + size:
                            out.append((tag, h))
                except (records.Lost, IndexError, struct.error):
                    pass
            p += 1
    return out


def _resolve_ref(st, tag: int, handle: int, by_stream_handle, global_by_handle):
    if tag == 0x06:
        return by_stream_handle.get((id(st), handle))
    resolved = global_by_handle.get(handle)
    if resolved is not None and resolved[0] is not st:
        return resolved
    return global_by_handle.get(handle)


def _find_weights_obj(st, prim, env_op, by_stream_handle, global_by_handle):
    """Locate the Envelope_Weights property referenced from `env_op` or `prim`."""
    visited = set()
    queue = [(st, env_op, 0), (st, prim, 0)]
    while queue:
        cur_st, cur_obj, depth = queue.pop(0)
        if cur_obj is None or (id(cur_st), cur_obj.handle) in visited:
            continue
        visited.add((id(cur_st), cur_obj.handle))
        if cur_st.guid(cur_obj.pbase) == CLS_ENVELOPE_WEIGHTS:
            return cur_st, cur_obj
        if depth >= 3:
            continue
        for tag, h in _ordered_refs(cur_st, cur_obj):
            resolved = _resolve_ref(cur_st, tag, h, by_stream_handle, global_by_handle)
            if resolved is not None and (id(resolved[0]), resolved[1].handle) not in visited:
                queue.append((resolved[0], resolved[1], depth + 1))
    return None, None


def attach(sc) -> None:
    """Attach `PoseConstraint` and `Envelope` skinning data onto `sc.objects`."""
    from .scene import KINE_LOCAL, Transform

    by_stream_handle = {}
    global_by_handle = {}
    for st in sc.models.values():
        for obj in st.objects:
            by_stream_handle[(id(st), obj.handle)] = (st, obj)
            global_by_handle[obj.handle] = (st, obj)

    kine_global_to_so = {}
    body_kinematics = {}
    for so in sc.objects:
        so.envelope = None
        so.pose_constraint = None
        body_pair = getattr(so, "body", None)
        if body_pair is None or so.kind == "model":
            continue
        st, body = body_pair
        for h, _c, _p in body.refs:
            kine = st.by_handle.get(h)
            if kine is not None and st.guid(kine.pbase) == CLS_KINEMATICS:
                body_kinematics[id(so)] = (st, kine)
                for h2, _c2, _p2 in kine.refs:
                    state = st.by_handle.get(h2)
                    if state is not None and st.guid(state.pbase) == CLS_KINE_GLOBAL:
                        kine_global_to_so[(id(st), state.handle)] = so

    kine_global_any = {h: so for (_sid, h), so in kine_global_to_so.items()}

    # Pose Constraints (from kinematics -> PoseConstraint -> PoseConstraintOp -> target kine_global)
    for so in sc.objects:
        kpair = body_kinematics.get(id(so))
        if kpair is None:
            continue
        st, kine = kpair
        for h, _c, _p in kine.refs:
            cns = st.by_handle.get(h)
            if cns is None or st.guid(cns.pbase) != CLS_POSE_CONSTRAINT:
                continue
            target_so = None
            for _tag, oph in _ordered_refs(st, cns):
                op = st.by_handle.get(oph)
                if op is None or st.guid(op.pbase) != CLS_POSE_CONSTRAINT_OP:
                    continue
                for t2, th in _ordered_refs(st, op):
                    cand = (
                        kine_global_to_so.get((id(st), th))
                        if t2 == 0x06
                        else kine_global_any.get(th)
                    )
                    if cand is not None and cand is not so:
                        target_so = cand
                        break
                if target_so is not None:
                    break
            if target_so is None:
                continue
            active = True
            blend = 1.0
            offset = Transform()
            kine_ids = {k: [] for k in KINE_LOCAL}
            inv_guids = {g: i for i, g in st.guids.items()}
            for k, gs in KINE_LOCAL.items():
                kine_ids[k] = [inv_guids.get(g) for g in gs]
            sc._fill(cns, offset, kine_ids)
            for pid, val in cns.params.items():
                pg = st.guid(pid)
                if pg == P_POSE_CNS_ACTIVE:
                    active = bool(val)
                elif pg == P_POSE_CNS_BLEND and isinstance(val, (int, float)) and not isinstance(val, bool):
                    blend = float(val)
            so.pose_constraint = PoseConstraint(target_so, offset, active=active, blend=blend)
            break

    # Envelope skinning on polygon meshes
    for so in sc.objects:
        if so.kind != "polymsh" or so.primitive is None or getattr(so, "body", None) is None:
            continue
        st, _body = so.body
        env_op = None
        for h, _c, _p in so.primitive.refs:
            ref = st.by_handle.get(h)
            if ref is not None and st.guid(ref.pbase) == CLS_ENVELOPOP:
                env_op = ref
                break
        if env_op is None:
            continue

        ew_st, ew_obj = _find_weights_obj(st, so.primitive, env_op, by_stream_handle, global_by_handle)
        cols = read_envelope_weights(ew_st.data, ew_obj) if ew_obj is not None else None

        tokens = []
        for tag, h in _ordered_refs(st, env_op):
            target = kine_global_to_so.get((id(st), h)) if tag == 0x06 else kine_global_any.get(h)
            if target is not None:
                tokens.append(("kg", target))
                continue
            resolved = _resolve_ref(st, tag, h, by_stream_handle, global_by_handle)
            if resolved is not None:
                rst, robj = resolved
                if rst.guid(robj.pbase) == CLS_STATIC_KINE:
                    tokens.append(("sk", read_static_kine(rst.data, robj)))

        deformers = []
        idx = 0
        while idx < len(tokens) - 1:
            if tokens[idx][0] == "sk" and tokens[idx + 1][0] == "kg":
                bind_pose = tokens[idx][1]
                target_so = tokens[idx + 1][1]
                weights = cols[len(deformers)] if (cols is not None and len(deformers) < len(cols)) else []
                deformers.append(Deformer(target_so, bind_pose, weights))
                idx += 2
            else:
                idx += 1

        if deformers:
            so.envelope = Envelope(deformers)
