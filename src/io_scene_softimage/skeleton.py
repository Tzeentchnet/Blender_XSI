# SPDX-License-Identifier: GPL-3.0-or-later
"""Choosing which Softimage nodes become armature bones, and their rest geometry (no bpy).

Seeds (mode AUTO):
* IK chain parts: chain roots, joints and effectors (dotXSI SI_IK_*, native root / bone / eff);
* envelope deformers (any node that deforms a mesh);
* biped-style names (`Bip01...`, `ValveBiped...`) used by 3ds Max Biped / Valve skeletons, whose dotXSI
  exports carry no IK templates and often no envelopes (skinning baked to shape animation).

A node between two seeds (seed ancestor and seed descendant) is promoted to a bone so the bone hierarchy
is contiguous. Bones that share the same non-bone parent form one armature, parented to that node's
object. Rest geometry is computed in armature space (the parent node's frame) from base poses when the
file has them, otherwise from the stored transforms.

A Blender bone cannot store the scale or mirroring of its node, so the rest bone B is the orthonormal
frame closest to N0 @ R, where N0 is the node's rest matrix. Poses keep the difference K = N0^-1 @ B:
a node matrix N is posed as N @ K, so the skinning matrix N @ K @ B^-1 = N @ N0^-1 is exact for every
node, mirrored or scaled. Relative to a parent bone p that makes the pose channels
B^-1 @ N0_p @ L @ K, with L the node's local matrix.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re

import numpy as np

from . import convert
from .convert import AxisConversion
from .model import Scene, SceneObject

BIPED_NAME = re.compile(r"(?i)^(bip\d*|valvebiped)([ _.\-]|$)")
R_BONE = np.array([[0.0, 1.0, 0.0, 0.0], [-1.0, 0.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0],
                   [0.0, 0.0, 0.0, 1.0]])
R_BONE_INV = R_BONE.T


@dataclass(eq=False)
class Group:
    name: str
    parent: SceneObject | None
    roots: list[SceneObject] = field(default_factory=list)
    nodes: list[SceneObject] = field(default_factory=list)


@dataclass
class Plan:
    groups: list[Group] = field(default_factory=list)
    group_of: dict[int, Group] = field(default_factory=dict)
    rest_arm: dict[int, np.ndarray] = field(default_factory=dict)
    bone_rest: dict[int, np.ndarray] = field(default_factory=dict)
    pose_left: dict[int, np.ndarray] = field(default_factory=dict)
    pose_right: dict[int, np.ndarray] = field(default_factory=dict)
    bone_parent: dict[int, SceneObject] = field(default_factory=dict)
    length: dict[int, float] = field(default_factory=dict)
    static_basis: dict[int, np.ndarray] = field(default_factory=dict)
    all_nodes: list[SceneObject] = field(default_factory=list)

    def pose_basis(self, node: SceneObject, local: np.ndarray) -> np.ndarray:
        """Pose channels (matrix_basis) of a bone for converted node-local matrices (one or a stack)."""
        return self.pose_left[id(node)] @ local @ self.pose_right[id(node)]


def is_seed(node: SceneObject) -> bool:
    if node.camera is not None or node.light is not None:
        return False
    if node.kind == "MODEL" or node.properties.get("softimage_model"):
        return False   # model containers (e.g. a `ValveBiped` model holding the rig) are not bones
    if node.kind == "BONE" or node.bone_role:
        return True
    return bool(BIPED_NAME.match(node.name))


def plan(scene: Scene, mode: str, conv: AxisConversion) -> Plan:
    result = Plan()
    if mode.upper() == "NONE":
        return result
    scene.link_parents()
    seeds: set[int] = set()
    descendant_seed: dict[int, bool] = {}

    def mark(node: SceneObject) -> bool:
        below = False
        for child in node.children:
            below |= mark(child)
        descendant_seed[id(node)] = below
        seed = is_seed(node)
        if seed:
            seeds.add(id(node))
        return below or seed

    for root in scene.objects:
        mark(root)

    bones: set[int] = set()

    def choose(node: SceneObject, seed_above: bool) -> None:
        if id(node) in seeds or (seed_above and descendant_seed[id(node)]
                                 and node.camera is None and node.light is None):
            bones.add(id(node))
        for child in node.children:
            choose(child, seed_above or id(node) in seeds)

    for root in scene.objects:
        choose(root, False)
    if not bones:
        return result

    groups: dict[int, Group] = {}

    def collect(node: SceneObject, group: Group | None) -> None:
        if id(node) in bones:
            if group is None:
                key = id(node.parent) if node.parent is not None else 0
                group = groups.get(key)
                if group is None:
                    group = Group(name="", parent=node.parent)
                    groups[key] = group
                    result.groups.append(group)
                group.roots.append(node)
            group.nodes.append(node)
            result.group_of[id(node)] = group
            result.all_nodes.append(node)
            for child in node.children:
                collect(child, group if id(child) in bones else None)
        else:
            for child in node.children:
                collect(child, None)

    for root in scene.objects:
        collect(root, None)

    for group in result.groups:
        if len(group.roots) == 1:
            group.name = f"{group.roots[0].name} Armature"
        elif group.parent is not None:
            group.name = f"{group.parent.name} Armature"
        else:
            group.name = "Armature"
        _rest_geometry(result, group, conv)
    return result


def _orthonormal(matrix: np.ndarray) -> np.ndarray:
    out = matrix.copy()
    basis = matrix[:3, :3]
    if np.linalg.det(basis) < 0:
        basis = basis * (-1.0, 1.0, 1.0)     # undo mirroring without turning the bone (its Y axis) around
    u, _s, vt = np.linalg.svd(basis)
    rotation = u @ vt
    if np.linalg.det(rotation) < 0:
        u[:, -1] *= -1
        rotation = u @ vt
    out[:3, :3] = rotation
    out[3] = (0.0, 0.0, 0.0, 1.0)
    return out


def world_matrix(node: SceneObject | None, conv: AxisConversion) -> np.ndarray:
    """Converted world matrix of a node from the stored (static) transforms."""
    out = np.eye(4)
    while node is not None:
        out = conv.transform(convert.local_matrix(node.transform)) @ out
        node = node.parent
    return out


def _invertible(matrix: np.ndarray) -> np.ndarray:
    """The matrix, or its closest rigid frame when a zero scale makes it singular."""
    lengths = np.linalg.norm(matrix[:3, :3], axis=0)
    volume = abs(np.linalg.det(matrix[:3, :3]))
    if lengths.min() > 1e-9 and volume > 1e-9 * lengths.prod():
        return matrix
    return _orthonormal(matrix)


def _rest_geometry(result: Plan, group: Group, conv: AxisConversion) -> None:
    to_armature = None
    posed = any(node.base_pose is not None for node in group.nodes)
    for node in group.nodes:
        parent = node.parent if node.parent is not None and id(node.parent) in result.group_of else None
        if parent is not None and result.group_of[id(parent)] is group:
            result.bone_parent[id(node)] = parent
        else:
            parent = None
        if node.base_pose is not None:     # world space
            if to_armature is None:
                to_armature = np.linalg.inv(_invertible(world_matrix(group.parent, conv)))
            rest = to_armature @ conv.transform(convert.local_matrix(node.base_pose))
        else:
            rest = conv.transform(convert.local_matrix(node.transform))
            if parent is not None:
                rest = result.rest_arm[id(parent)] @ rest
        result.rest_arm[id(node)] = _invertible(rest)
        posed |= result.rest_arm[id(node)] is not rest
    _bone_lengths(result, group, conv)
    for node in group.nodes:
        rest = result.rest_arm[id(node)]
        bone = _orthonormal(rest @ R_BONE)
        parent = result.bone_parent.get(id(node))
        result.bone_rest[id(node)] = bone
        result.pose_left[id(node)] = np.linalg.inv(bone) @ (
            result.rest_arm[id(parent)] if parent is not None else np.eye(4)
        )
        result.pose_right[id(node)] = np.linalg.inv(rest) @ bone
    # Static pose: where the current transform differs from the base pose used as rest.
    for node in group.nodes if posed else ():
        basis = result.pose_basis(node, conv.transform(convert.local_matrix(node.transform)))
        if not np.allclose(basis, np.eye(4), atol=1e-6):
            result.static_basis[id(node)] = basis


def _bone_lengths(result: Plan, group: Group, conv: AxisConversion) -> None:
    """How long each bone is drawn; poses and skinning do not depend on it.

    1. The joint length stored in the file.
    2. The projection of the farthest child onto the node's X axis.
    3. The last joint of an IK chain reaches the chain's effector.
    4. Deformers listed without a hierarchy still point at the next joint: the nearest one exactly on the axis,
       unless it is far beyond the joints around the bone (a bent finger may point at the knee).
    5. Otherwise a guess: the distance to the nearest joint, at most half the length of the bone before it.

    Chain roots, effectors and nodes on top of the joint below them are points, so they stay small. Nothing
    guessed is longer than a tenth of the skeleton, unless the bone before it is measured.
    """
    nodes = group.nodes
    index = {id(node): i for i, node in enumerate(nodes)}
    frames = np.array([result.rest_arm[id(node)] for node in nodes])
    heads = frames[:, :3, 3]
    norms = np.linalg.norm(frames[:, :3, 0], axis=1)
    norms[norms <= 1e-12] = 1.0
    axes = frames[:, :3, 0] / norms[:, None]
    # Blender derives a bone's direction from its two ends, stored as 32-bit floats: far from the origin, a very
    # short bone has no direction at all, which breaks everything below it.
    shortest = max(1e-3 * conv.scale, 2e-3 * float(np.abs(heads).max()))
    children = [[index[id(child)] for child in node.children if id(child) in index] for node in nodes]
    before = [index.get(id(result.bone_parent.get(id(node)))) for node in nodes]
    lengths = np.zeros(len(nodes))
    nearest = np.zeros(len(nodes))
    points = np.zeros(len(nodes), dtype=bool)
    aimed: dict[int, tuple[float, int]] = {}       # joint -> the closest bone that points at it (rule 4)
    for i, node in enumerate(nodes):
        offsets = heads - heads[i]
        distances = np.linalg.norm(offsets, axis=1)
        along = offsets @ axes[i]
        apart = distances > shortest
        nearest[i] = distances[apart].min() if apart.any() else 0.0
        if node.bone_length and node.bone_length > 0:
            lengths[i] = node.bone_length * conv.scale * norms[i]
            continue
        if node.bone_role in {"IK_ROOT", "IK_EFFECTOR"}:
            points[i] = True
            continue
        below = [j for j in children[i] if apart[j] and along[j] > 0.5 * distances[j]]
        if below:
            lengths[i] = along[below].max()
        elif any(not apart[j] for j in children[i]):
            points[i] = True
        elif node.bone_role == "IK_JOINT":
            effector = _effector(node, index)
            if effector is not None and apart[effector] and along[effector] > 0.99 * distances[effector]:
                lengths[i] = along[effector]
        elif before[i] is None and not children[i]:
            ahead = np.flatnonzero(apart & (along > 0.999 * distances) & (distances < 5 * nearest[i]))
            if len(ahead):
                target = int(ahead[distances[ahead].argmin()])
                lengths[i] = distances[target]
                aimed[target] = min(aimed.get(target, (np.inf, i)), (lengths[i], i))
    for target, (_distance, i) in aimed.items():
        if before[target] is None:
            before[target] = i
    measured = lengths > shortest
    longest = 0.1 * float(np.linalg.norm(np.ptp(heads, axis=0)))
    for i, node in enumerate(nodes):
        length = float(lengths[i])
        if points[i]:
            length = min(0.25 * nearest[i], longest) or 0.25 * conv.scale
        elif not measured[i]:
            previous = before[i]
            while previous is not None and points[previous]:
                previous = before[previous]
            if previous is not None and measured[previous]:
                length = min(nearest[i], 0.5 * lengths[previous])
            else:
                length = min(nearest[i], longest) or conv.scale
        result.length[id(node)] = max(float(length), shortest)


def _effector(joint: SceneObject, index: dict[int, int]) -> int | None:
    """The effector of the IK chain a joint belongs to: a child of the chain's root."""
    node = joint.parent
    while node is not None and node.bone_role == "IK_JOINT":
        node = node.parent
    if node is None or node.bone_role != "IK_ROOT":
        return None
    return next((index[id(child)] for child in node.children
                 if child.bone_role == "IK_EFFECTOR" and id(child) in index), None)
