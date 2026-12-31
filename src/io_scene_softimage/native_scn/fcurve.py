# SPDX-License-Identifier: GPL-3.0-or-later
"""Decoder for Softimage native .scn FCURVE objects (UC1010 / UC3010)."""

from __future__ import annotations

from dataclasses import dataclass
import struct

from . import records

CLS_FCURVE = "e2a86051-f669-11d1-8d60-080036f3cc02"
DEFAULT_FPS = 30000.0 / 1001.0

KINE_LOCAL_SLOTS = {
    11: ("pos", 0),
    12: ("pos", 1),
    13: ("pos", 2),
    16: ("rot", 0),
    17: ("rot", 1),
    18: ("rot", 2),
    25: ("scl", 0),
    26: ("scl", 1),
    27: ("scl", 2),
}

_SENTINEL = struct.pack("<dd", -1.7976931348623157e308, 1.7976931348623157e308)
_KEY_STRUCT = struct.Struct("<7dI")

INTERP_CONSTANT = 1
INTERP_LINEAR = 2
INTERP_CUBIC = 3


@dataclass(frozen=True)
class FCurveKey:
    time: float
    value: float
    left_tan_x: float
    left_tan_y: float
    right_tan_x: float
    right_tan_y: float
    interpolation: int


@dataclass
class FCurve:
    channel: str
    axis: int
    interpolation: int
    keys: list[FCurveKey]

    def evaluate(self, t_seconds: float) -> float:
        keys = self.keys
        if not keys:
            return 0.0
        if len(keys) == 1 or t_seconds <= keys[0].time:
            return keys[0].value
        if t_seconds >= keys[-1].time:
            return keys[-1].value
        for idx in range(len(keys) - 1):
            k0 = keys[idx]
            k1 = keys[idx + 1]
            if t_seconds == k0.time:
                return k0.value
            if t_seconds == k1.time:
                return k1.value
            if k0.time < t_seconds < k1.time:
                mode = k0.interpolation or self.interpolation
                if mode == INTERP_CONSTANT:
                    return k0.value
                dt = k1.time - k0.time
                if dt <= 0.0:
                    return k0.value
                if mode == INTERP_LINEAR:
                    u = (t_seconds - k0.time) / dt
                    return k0.value + (k1.value - k0.value) * u
                return _eval_bezier_2d(k0, k1, t_seconds)
        return keys[-1].value


def _eval_bezier_2d(k0: FCurveKey, k1: FCurveKey, target_t: float) -> float:
    x0, x1, x2, x3 = k0.time, k0.right_tan_x, k1.left_tan_x, k1.time
    y0, y1, y2, y3 = k0.value, k0.right_tan_y, k1.left_tan_y, k1.value
    lo, hi = 0.0, 1.0
    u = (target_t - x0) / max(1e-12, x3 - x0)
    for _ in range(16):
        inv = 1.0 - u
        x = (
            inv * inv * inv * x0
            + 3.0 * inv * inv * u * x1
            + 3.0 * inv * u * u * x2
            + u * u * u * x3
        )
        dx = (
            3.0 * inv * inv * (x1 - x0)
            + 6.0 * inv * u * (x2 - x1)
            + 3.0 * u * u * (x3 - x2)
        )
        err = x - target_t
        if abs(err) < 1e-9:
            break
        if err > 0.0:
            hi = u
        else:
            lo = u
        if abs(dx) > 1e-9:
            nxt = u - err / dx
            u = nxt if lo < nxt < hi else 0.5 * (lo + hi)
        else:
            u = 0.5 * (lo + hi)
    inv = 1.0 - u
    return (
        inv * inv * inv * y0
        + 3.0 * inv * inv * u * y1
        + 3.0 * inv * u * u * y2
        + u * u * u * y3
    )


def decode_fcurve_payload(data: bytes) -> tuple[int, list[FCurveKey]] | None:
    """Decode a Softimage UC1010/UC3010 FCURVE payload into (interpolation, keys)."""
    for tag in (b"UC3010", b"UC1010"):
        idx = data.find(tag)
        if idx < 0 or idx + 10 > len(data):
            continue
        size = struct.unpack_from("<I", data, idx + 6)[0]
        payload = data[idx + 10 : idx + 10 + size]
        mp = payload.find(_SENTINEL)
        if mp < 0 or mp + 24 > len(payload):
            return None
        interp, nkeys = struct.unpack_from("<II", payload, mp + 16)
        if nkeys < 0 or mp + 24 + nkeys * _KEY_STRUCT.size > len(payload):
            return None
        keys: list[FCurveKey] = []
        pos = mp + 24
        for _ in range(nkeys):
            t, val, _lval, ltx, lty, rtx, rty, kinterp = _KEY_STRUCT.unpack_from(payload, pos)
            keys.append(FCurveKey(t, val, ltx, lty, rtx, rty, kinterp))
            pos += _KEY_STRUCT.size
        return interp, keys
    return None


def _slot_before_ref(d: bytes, body: int, pos: int) -> int | None:
    """Extract the parameter slot cnum right before a ref inside kine_local."""
    if pos < body + 3 or d[pos - 1] != 0xF0:
        return None
    for start in range(max(body, pos - 6), pos - 1):
        if d[start] != 0xF0:
            continue
        try:
            slot, nxt = records.cnum(d, start + 1)
        except (records.Lost, IndexError):
            continue
        if nxt == pos - 1:
            return slot
    return None


def read_kine_local_fcurves(st, kine_local_obj) -> list[FCurve]:
    """Read animated local transform FCurves attached to a kine_local object."""
    curves: list[FCurve] = []
    for h, _cls, pos in kine_local_obj.refs:
        fc_obj = st.by_handle.get(h)
        if fc_obj is None or st.guid(fc_obj.pbase) != CLS_FCURVE:
            continue
        slot = _slot_before_ref(st.data, kine_local_obj.body, pos)
        mapping = KINE_LOCAL_SLOTS.get(slot) if slot is not None else None
        if mapping is None:
            continue
        decoded = decode_fcurve_payload(st.data[fc_obj.body : fc_obj.end])
        if decoded is None:
            continue
        interp, keys = decoded
        if not keys:
            continue
        channel, axis = mapping
        curves.append(FCurve(channel, axis, interp, keys))
    return curves
