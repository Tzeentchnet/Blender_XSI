# SPDX-License-Identifier: GPL-3.0-or-later
"""Create Blender data from the Blender-independent dotXSI scene model."""

from __future__ import annotations

from math import radians
import os
from pathlib import Path
import re
from typing import Callable

import bpy
from mathutils import Euler, Matrix, Vector

from . import pic_image
from .model import (
    AnimationCurve,
    Material,
    PolymatricksOp,
    Scene,
    SceneObject,
    Transform,
)


Report = Callable[[set[str], str], None]
C = Matrix.Rotation(radians(90.0), 4, "X")
C_INV = C.inverted()
FIXED_KINDS = {"CAMERA", "LIGHT"}
LIGHT_POWER = {"POINT": 1000.0, "SPOT": 2000.0, "SUN": 3.0, "AREA": 1000.0}


def convert_point(point: tuple[float, float, float]) -> tuple[float, float, float]:
    x, y, z = point
    return (x, -z, y)


def _polymatricks_matrix(
    ops: list[PolymatricksOp],
    overrides: dict[str, list[float]] | None = None,
) -> Matrix:
    matrix = Matrix.Identity(4)
    for op in ops:
        if op.kind == "TRANSLATE":
            vec = (
                overrides["location"]
                if overrides and "location" in overrides and op.name.lower() == "translate"
                else op.values[:3]
            )
            matrix = matrix @ Matrix.Translation(Vector(vec))
        elif op.kind == "ROTATE":
            axis = Vector(op.values[:3])
            if axis.length_squared < 1e-12:
                continue
            angle = op.values[3]
            if overrides and "rotation_euler" in overrides:
                lname = op.name.lower()
                if lname == "rotationx":
                    angle = overrides["rotation_euler"][0]
                elif lname == "rotationy":
                    angle = overrides["rotation_euler"][1]
                elif lname == "rotationz":
                    angle = overrides["rotation_euler"][2]
            matrix = matrix @ Matrix.Rotation(radians(angle), 4, axis)
        elif op.kind == "SCALE":
            scl = (
                overrides["scale"]
                if overrides and "scale" in overrides and op.name.lower() == "scale"
                else op.values[:3]
            )
            matrix = matrix @ Matrix.Diagonal((scl[0], scl[1], scl[2], 1.0))
    return matrix


def _polymatricks_defaults(
    transform: Transform,
) -> tuple[list[float], list[float], list[float]]:
    position = list(transform.position)
    rotation = list(transform.rotation)
    scale = list(transform.scale)
    for op in transform.polymatricks:
        lname = op.name.lower()
        if op.kind == "TRANSLATE" and lname == "translate":
            position = list(op.values[:3])
        elif op.kind == "ROTATE":
            if lname == "rotationx":
                rotation[0] = op.values[3]
            elif lname == "rotationy":
                rotation[1] = op.values[3]
            elif lname == "rotationz":
                rotation[2] = op.values[3]
        elif op.kind == "SCALE" and lname == "scale":
            scale = list(op.values[:3])
    return position, rotation, scale


def _evaluated_local_matrix(
    transform: Transform,
    overrides: dict[str, list[float]] | None = None,
) -> Matrix:
    if transform.polymatricks:
        return _polymatricks_matrix(transform.polymatricks, overrides)
    if overrides is not None:
        return local_matrix(
            Transform(
                position=tuple(overrides["location"]),
                rotation=tuple(overrides["rotation_euler"]),
                scale=tuple(overrides["scale"]),
                rotation_order=transform.rotation_order,
            )
        )
    return local_matrix(transform)


def local_matrix(transform: Transform) -> Matrix:
    if transform.matrix is not None and len(transform.matrix) == 16:
        m = transform.matrix
        return Matrix((m[0:4], m[4:8], m[8:12], m[12:16])).transposed()
    if transform.polymatricks:
        return _polymatricks_matrix(transform.polymatricks)
    rotation = Euler(
        tuple(radians(value) for value in transform.rotation),
        transform.rotation_order,
    )
    return Matrix.LocRotScale(
        Vector(transform.position),
        rotation.to_quaternion(),
        Vector(transform.scale),
    )


def blender_matrix(
    transform: Transform,
    own_fix: bool = False,
    parent_fix: bool = False,
) -> Matrix:
    matrix = C @ local_matrix(transform) @ C_INV
    if parent_fix:
        matrix = C_INV @ matrix
    if own_fix:
        matrix = matrix @ C
    return matrix


class ImageResolver:
    def __init__(self, source_path: str, search: bool):
        self.source_path = Path(source_path).resolve()
        self.search = search
        self._cache: dict[str, Path | None] = {}
        self._search_roots = self._roots()

    def _roots(self) -> list[Path]:
        source_dir = self.source_path.parent
        roots = [source_dir, source_dir / "Pictures", source_dir.parent / "Pictures"]
        cursor = source_dir
        while cursor.parent != cursor:
            if cursor.name.casefold() == "scenes":
                roots.extend((cursor.parent, cursor.parent / "Pictures"))
                break
            cursor = cursor.parent
        unique: list[Path] = []
        for root in roots:
            if root not in unique:
                unique.append(root)
        return unique

    def resolve(self, filename: str) -> Path | None:
        normalized = re.sub(r"(?i)^\[project path\][\\/]*", "", filename).replace("\\", os.sep)
        key = normalized.casefold()
        if key in self._cache:
            return self._cache[key]
        requested = Path(normalized)
        rel_str = re.sub(r"^[A-Za-z]:[\\/]*", "", normalized).lstrip(os.sep)
        rel = Path(rel_str) if rel_str else Path(requested.name)
        candidates: list[Path] = []
        if requested.is_absolute() or re.match(r"^[A-Za-z]:[\\/]", filename):
            candidates.append(requested)
        candidates.extend(root / rel for root in self._search_roots)
        if requested.name:
            candidates.extend(root / requested.name for root in self._search_roots)
        for candidate in candidates:
            if candidate.is_file():
                resolved = candidate.resolve()
                self._cache[key] = resolved
                return resolved
        if self.search and requested.name:
            basename_key = requested.name.casefold()
            for root in self._search_roots:
                found = self._find_bounded(root, basename_key)
                if found:
                    self._cache[key] = found
                    return found
        self._cache[key] = None
        return None

    @staticmethod
    def _find_bounded(root: Path, basename: str, max_depth: int = 4) -> Path | None:
        if not root.is_dir():
            return None
        root_depth = len(root.parts)
        for current, directories, files in os.walk(root):
            depth = len(Path(current).parts) - root_depth
            if depth >= max_depth:
                directories[:] = []
            match = next((name for name in files if name.casefold() == basename), None)
            if match:
                return (Path(current) / match).resolve()
        return None


def _same_name(left: str, right: str) -> bool:
    a, b = left.strip(), right.strip()
    return (
        a.casefold() == b.casefold()
        or a.rsplit(".", 1)[-1].casefold() == b.rsplit(".", 1)[-1].casefold()
    )


def _compute_world_matrices(
    roots: list[SceneObject],
) -> tuple[dict[int, Matrix], dict[int, SceneObject | None]]:
    world_si: dict[int, Matrix] = {}
    parent_of: dict[int, SceneObject | None] = {}

    def walk(obj: SceneObject, parent: SceneObject | None, parent_mat: Matrix) -> None:
        mat = parent_mat @ local_matrix(obj.transform)
        world_si[id(obj)] = mat
        parent_of[id(obj)] = parent
        for child in obj.children:
            walk(child, obj, mat)

    identity = Matrix.Identity(4)
    for root in roots:
        walk(root, None, identity)
    return world_si, parent_of


def build(
    context,
    scene: Scene,
    *,
    import_materials: bool,
    import_textures: bool,
    search_textures: bool,
    import_animation: bool,
    use_collection: bool,
    report: Report,
    import_armatures: bool = True,
) -> list[bpy.types.Object]:
    base_collection = context.collection or context.scene.collection
    collection = base_collection
    if use_collection:
        collection = bpy.data.collections.new(Path(scene.source_path).stem or scene.name)
        base_collection.children.link(collection)
    for obj in list(context.selected_objects):
        obj.select_set(False)
    resolver = ImageResolver(scene.source_path, search_textures)
    materials = (
        _build_materials(scene, resolver, import_textures, report)
        if import_materials
        else {}
    )

    world_si, parent_of = _compute_world_matrices(scene.objects)
    deformer_names = [
        deformer
        for obj in scene.walk()
        if obj.mesh is not None
        for deformer in obj.mesh.envelope_weights
    ]
    bone_nodes: set[int] = set()
    if import_armatures:
        for obj in scene.walk():
            if obj.kind == "BONE" or (
                obj.kind == "EMPTY"
                and any(_same_name(obj.name, deformer) for deformer in deformer_names)
            ):
                bone_nodes.add(id(obj))

    made: dict[int, bpy.types.Object] = {}
    objects: list[bpy.types.Object] = []
    absolute: list[tuple[bpy.types.Object, SceneObject]] = []
    bone_parented_children: list[tuple[bpy.types.Object, SceneObject, SceneObject]] = []

    def walk(
        source: SceneObject,
        parent: bpy.types.Object | None,
        parent_source: SceneObject | None,
    ) -> None:
        if id(source) in bone_nodes:
            for child in source.children:
                walk(child, None, source)
            return
        obj = _make_object(
            source,
            scene,
            materials,
            collection,
            import_materials,
            report,
        )
        made[id(source)] = obj
        objects.append(obj)
        if parent is not None:
            obj.parent = parent
        elif parent_source is not None and id(parent_source) in bone_nodes:
            bone_parented_children.append((obj, source, parent_source))
        obj.rotation_mode = source.transform.rotation_order
        obj.matrix_basis = blender_matrix(
            source.transform,
            own_fix=source.kind in FIXED_KINDS,
            parent_fix=(
                parent_source is not None and parent_source.kind in FIXED_KINDS
            ),
        )
        if not source.visible:
            obj.hide_viewport = True
            obj.hide_render = True
        obj["softimage_template"] = source.source_template
        if (
            source.camera
            and source.camera.position is not None
            and source.camera.target is not None
        ) or (
            source.light
            and source.light.position is not None
            and (
                source.light.target is not None
                or (
                    source.light.kind == "SUN"
                    and source.light.position != (0.0, 0.0, 0.0)
                )
                or (
                    source.light.kind == "POINT"
                    and (
                        source.light.position != (0.0, 0.0, 0.0)
                        or source.source_template in {"SI_Light", "XSI_Light"}
                    )
                )
            )
        ):
            absolute.append((obj, source))
        for child in source.children:
            walk(child, obj, source)

    for root in scene.objects:
        walk(root, None, None)

    bone_armature, arm_clusters = _build_armatures(
        context,
        scene,
        collection,
        bone_nodes,
        parent_of,
        world_si,
        made,
        objects,
        bone_parented_children,
    )

    if absolute:
        context.view_layer.update()
    for obj, source in absolute:
        if source.camera:
            assert source.camera.position is not None and source.camera.target is not None
            obj.matrix_world = _look_at(
                source.camera.position,
                source.camera.target,
                source.camera.roll,
            )
        elif source.light:
            assert source.light.position is not None
            if source.light.target is not None:
                obj.matrix_world = _look_at(
                    source.light.position,
                    source.light.target,
                    0.0,
                )
            elif source.light.kind == "SUN":
                look = _look_at((0.0, 0.0, 0.0), source.light.position, 0.0)
                look.translation = obj.matrix_world.translation.copy()
                obj.matrix_world = look
            elif source.light.kind == "POINT":
                obj.matrix_world = (
                    Matrix.Translation(Vector(convert_point(source.light.position)))
                    @ C
                )

    if import_materials:
        _wire_vertex_colors(made)
    if import_animation:
        current_frame = context.scene.frame_current
        for source in scene.walk():
            if id(source) in bone_nodes:
                continue
            if source.animation:
                parent_source = parent_of.get(id(source))
                _animate_object(
                    made[id(source)],
                    source,
                    report,
                    own_fix=source.kind in FIXED_KINDS,
                    parent_fix=(
                        parent_source is not None and parent_source.kind in FIXED_KINDS
                    ),
                )
        _animate_armatures(arm_clusters, bone_armature, parent_of, report)
        if scene.frame_end >= scene.frame_start:
            context.scene.frame_start = int(scene.frame_start)
            context.scene.frame_end = int(scene.frame_end)
        if scene.frame_rate > 0:
            fps = max(1, round(scene.frame_rate))
            context.scene.render.fps = fps
            context.scene.render.fps_base = (
                fps / scene.frame_rate
                if not scene.frame_rate.is_integer()
                else 1.0
            )
        context.scene.frame_set(current_frame)
    for obj in objects:
        obj.select_set(True)
    if objects:
        active = next((obj for obj in objects if not obj.hide_viewport), objects[0])
        context.view_layer.objects.active = active
    return objects


def _bone_vis_rotation(
    rest_no_scale: Matrix,
    child_rests: list[Matrix],
    parent_rest: Matrix | None,
    has_xsi_axis: bool,
) -> Matrix:
    """Visual local-space rotation aligning Blender +Y along Softimage's limb/bone axis."""
    head = rest_no_scale.translation
    inv_rot = rest_no_scale.to_3x3().inverted()
    d_local = None
    if child_rests:
        avg = sum((c.translation - head for c in child_rests), Vector((0.0, 0.0, 0.0))) / len(child_rests)
        if avg.length > 1e-4:
            d_local = (inv_rot @ avg).normalized()
    if d_local is None and has_xsi_axis:
        return Matrix.Rotation(radians(-90.0), 4, "Z")
    if d_local is None and parent_rest is not None:
        diff = head - parent_rest.translation
        if diff.length > 1e-4:
            d_local = (inv_rot @ diff).normalized()
    if d_local is None:
        return Matrix.Identity(4)
    y_axis = Vector((0.0, 1.0, 0.0))
    if y_axis.dot(d_local) < -0.9999:
        return Matrix.Rotation(radians(180.0), 4, "Z")
    return y_axis.rotation_difference(d_local).to_matrix().to_4x4()


def _build_armatures(
    context,
    scene: Scene,
    collection: bpy.types.Collection,
    bone_nodes: set[int],
    parent_of: dict[int, SceneObject | None],
    world_si: dict[int, Matrix],
    made: dict[int, bpy.types.Object],
    objects: list[bpy.types.Object],
    bone_parented_children: list[tuple[bpy.types.Object, SceneObject, SceneObject]],
) -> tuple[
    dict[int, tuple[bpy.types.Object, str]],
    list[dict[str, object]],
]:
    if not bone_nodes:
        return {}, []

    # Group bone nodes in encounter order by nearest non-bone ancestor.
    clusters: dict[int | None, tuple[SceneObject | None, list[SceneObject]]] = {}
    for obj in scene.walk():
        if id(obj) not in bone_nodes:
            continue
        anc = parent_of.get(id(obj))
        while anc is not None and id(anc) in bone_nodes:
            anc = parent_of.get(id(anc))
        owner_id = id(anc) if anc is not None else None
        if owner_id not in clusters:
            clusters[owner_id] = (anc, [])
        clusters[owner_id][1].append(obj)

    bone_armature: dict[int, tuple[bpy.types.Object, str]] = {}
    bone_rest_arm: dict[int, Matrix] = {}
    bone_vis_rot: dict[int, Matrix] = {}
    bone_len_map: dict[int, float] = {}
    arm_clusters: list[dict[str, object]] = []

    for owner, bones in clusters.values():
        cluster_ids = {id(b) for b in bones}
        arm_parent = owner
        # Avoid cyclic parenting if the non-bone owner is a mesh deformed by these bones.
        if (
            arm_parent is not None
            and arm_parent.mesh is not None
            and any(
                _same_name(b.name, deformer)
                for b in bones
                for deformer in arm_parent.mesh.envelope_weights
            )
        ):
            arm_parent = parent_of.get(id(arm_parent))

        arm_name = f"{owner.name}_Armature" if owner is not None else "Softimage_Armature"
        arm_data = bpy.data.armatures.new(arm_name)
        arm_data.display_type = "OCTAHEDRAL"
        arm_obj = bpy.data.objects.new(arm_name, arm_data)
        arm_obj.show_in_front = True
        collection.objects.link(arm_obj)
        objects.append(arm_obj)

        if arm_parent is not None and id(arm_parent) in made:
            arm_obj.parent = made[id(arm_parent)]
            arm_obj.matrix_basis = Matrix.Identity(4)
            arm_world_bl = C @ world_si[id(arm_parent)] @ C_INV
        else:
            arm_world_bl = Matrix.Identity(4)
        arm_world_inv = arm_world_bl.inverted()

        # Precompute rest pose matrices (orthonormalized in armature space).
        rest_mats: dict[int, Matrix] = {}
        for bone in bones:
            rest_si = (
                local_matrix(bone.base_pose)
                if bone.base_pose is not None
                else world_si[id(bone)]
            )
            rest_arm = arm_world_inv @ (C @ rest_si @ C_INV)
            loc, quat, _scl = rest_arm.decompose()
            rest_mats[id(bone)] = Matrix.Translation(loc) @ quat.to_matrix().to_4x4()

        child_bones: dict[int, list[SceneObject]] = {id(b): [] for b in bones}
        for bone in bones:
            p = parent_of.get(id(bone))
            if p is not None and id(p) in cluster_ids:
                child_bones[id(p)].append(bone)

        vis_rot: dict[int, Matrix] = {}
        for bone in bones:
            p = parent_of.get(id(bone))
            kids = child_bones[id(bone)]
            vis_rot[id(bone)] = _bone_vis_rotation(
                rest_mats[id(bone)],
                [rest_mats[id(k)] for k in kids],
                rest_mats.get(id(p)) if (p is not None and id(p) in cluster_ids) else None,
                has_xsi_axis=(bone.bone_length is not None and bone.bone_length > 1e-3),
            )
            bone_vis_rot[id(bone)] = vis_rot[id(bone)]

        bone_names: dict[int, str] = {}
        prev_active = context.view_layer.objects.active
        context.view_layer.objects.active = arm_obj
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            edit_bones_by_id: dict[int, bpy.types.EditBone] = {}
            for bone in bones:
                rest_no_scale = rest_mats[id(bone)]
                head_pos = rest_no_scale.translation
                kids = child_bones[id(bone)]
                if kids:
                    dists = [
                        (rest_mats[id(kid)].translation - head_pos).length
                        for kid in kids
                    ]
                    valid = [d for d in dists if d > 1e-3]
                    bone_len = sum(valid) / len(valid) if valid else 0.25
                elif bone.bone_length and bone.bone_length > 1e-3:
                    bone_len = float(bone.bone_length)
                else:
                    bone_len = 0.25

                eb = arm_data.edit_bones.new(bone.name)
                eb.head = Vector((0.0, 0.0, 0.0))
                eb.tail = Vector((0.0, bone_len, 0.0))
                eb.matrix = rest_no_scale @ vis_rot[id(bone)]
                p = parent_of.get(id(bone))
                if p is not None and id(p) in edit_bones_by_id:
                    eb.parent = edit_bones_by_id[id(p)]
                    eb.use_connect = False
                edit_bones_by_id[id(bone)] = eb
                bone_names[id(bone)] = eb.name
                bone_rest_arm[id(bone)] = rest_no_scale
                bone_len_map[id(bone)] = bone_len
                bone_armature[id(bone)] = (arm_obj, eb.name)
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")
            context.view_layer.objects.active = prev_active

        # Set static pose transforms on PoseBones.
        for bone in bones:
            bname = bone_names[id(bone)]
            rv = vis_rot[id(bone)]
            pbone = arm_obj.pose.bones[bname]
            pbone.rotation_mode = bone.transform.rotation_order
            p = parent_of.get(id(bone))
            if p is not None and id(p) in cluster_ids:
                rest_local = bone_rest_arm[id(p)].inverted() @ bone_rest_arm[id(bone)]
                target_local = C @ _evaluated_local_matrix(bone.transform) @ C_INV
                raw_basis = rest_local.inverted() @ target_local
            else:
                target_arm = arm_world_inv @ (C @ world_si[id(bone)] @ C_INV)
                raw_basis = bone_rest_arm[id(bone)].inverted() @ target_arm
            pbone.matrix_basis = rv.inverted() @ raw_basis @ rv

        # Compute parent offset relative to arm_parent for root bones (when lifted above a mesh).
        parent_rel_bl: dict[int, Matrix] = {}
        arm_parent_world_si = world_si[id(arm_parent)] if arm_parent is not None else Matrix.Identity(4)
        arm_parent_inv_si = arm_parent_world_si.inverted()
        for bone in bones:
            p = parent_of.get(id(bone))
            if p is not None and id(p) in cluster_ids:
                continue
            if p is arm_parent:
                parent_rel_bl[id(bone)] = Matrix.Identity(4)
            elif p is not None:
                rel_si = arm_parent_inv_si @ world_si[id(p)]
                parent_rel_bl[id(bone)] = C @ rel_si @ C_INV
            else:
                parent_rel_bl[id(bone)] = Matrix.Identity(4)

        arm_clusters.append(
            {
                "arm_obj": arm_obj,
                "bones": bones,
                "cluster_ids": cluster_ids,
                "bone_names": bone_names,
                "bone_rest_arm": bone_rest_arm,
                "bone_vis_rot": vis_rot,
                "parent_rel_bl": parent_rel_bl,
            }
        )

    # Bone-parent any non-bone children of bones.
    for child_obj, _child_src, parent_bone_src in bone_parented_children:
        if id(parent_bone_src) in bone_armature:
            arm_obj, bname = bone_armature[id(parent_bone_src)]
            bone_len = bone_len_map.get(id(parent_bone_src), 0.25)
            rv = bone_vis_rot.get(id(parent_bone_src), Matrix.Identity(4))
            child_obj.parent = arm_obj
            child_obj.parent_type = "BONE"
            child_obj.parent_bone = bname
            child_obj.matrix_parent_inverse = (
                Matrix.Translation(Vector((0.0, -bone_len, 0.0))) @ rv.inverted()
            )

    # Bind skinned meshes to their matching Armatures and normalize vertex group names.
    for source in scene.walk():
        if source.mesh is None or not source.mesh.envelope_weights:
            continue
        mesh_obj = made.get(id(source))
        if mesh_obj is None:
            continue
        matched_armatures: list[bpy.types.Object] = []
        for deformer in list(source.mesh.envelope_weights.keys()):
            match = next(
                (
                    (arm_obj, bname)
                    for b_id, (arm_obj, bname) in bone_armature.items()
                    if _same_name(bname, deformer)
                ),
                None,
            )
            if match is None:
                continue
            arm_obj, bname = match
            vgroup = mesh_obj.vertex_groups.get(deformer)
            if vgroup is not None and vgroup.name != bname and mesh_obj.vertex_groups.get(bname) is None:
                vgroup.name = bname
            if arm_obj not in matched_armatures:
                matched_armatures.append(arm_obj)
        for idx, arm_obj in enumerate(matched_armatures):
            mod_name = "Armature" if idx == 0 else f"Armature_{idx + 1}"
            mod = mesh_obj.modifiers.new(name=mod_name, type="ARMATURE")
            mod.object = arm_obj

    return bone_armature, arm_clusters


def _make_object(
    source: SceneObject,
    scene: Scene,
    materials: dict[str, bpy.types.Material],
    collection: bpy.types.Collection,
    import_materials: bool,
    report: Report,
) -> bpy.types.Object:
    if source.kind == "MESH" and source.mesh is not None:
        data = _make_mesh(source, scene, materials, import_materials, report)
    elif source.kind == "CAMERA" and source.camera is not None:
        data = _make_camera(source)
    elif source.kind == "LIGHT" and source.light is not None:
        data = _make_light(source)
    else:
        data = None
    obj = bpy.data.objects.new(source.name, data)
    collection.objects.link(obj)
    if source.mesh is not None:
        for group_name, weights in source.mesh.envelope_weights.items():
            group = obj.vertex_groups.new(name=group_name)
            for vertex, weight in weights:
                group.add([vertex], weight, "REPLACE")
    if source.kind == "BONE":
        obj.empty_display_type = "ARROWS"
        obj.empty_display_size = (
            source.bone_length if (source.bone_length and source.bone_length > 0) else 1.0
        )
        obj["softimage_bone"] = True
    return obj


def _make_mesh(
    source: SceneObject,
    scene: Scene,
    materials: dict[str, bpy.types.Material],
    import_materials: bool,
    report: Report,
) -> bpy.types.Mesh:
    source_mesh = source.mesh
    assert source_mesh is not None
    mesh = bpy.data.meshes.new(source.name)
    mesh.from_pydata(
        [convert_point(point) for point in source_mesh.points],
        [],
        source_mesh.polygons,
    )
    mesh.update()
    loop_count = len(mesh.loops)
    if source_mesh.corner_normals:
        if len(source_mesh.corner_normals) == loop_count:
            normals = [convert_point(normal) for normal in source_mesh.corner_normals]
            mesh.normals_split_custom_set(normals)
        else:
            report(
                {"WARNING"},
                f"{source.name}: skipped {len(source_mesh.corner_normals)} corner normals "
                f"for {loop_count} mesh loops.",
            )
    for name, values in source_mesh.uv_layers.items():
        if len(values) != loop_count:
            report(
                {"WARNING"},
                f"{source.name}: skipped UV set {name!r}; it has {len(values)} values "
                f"for {loop_count} mesh loops.",
            )
            continue
        layer = mesh.uv_layers.new(name=name or "UVMap")
        layer.data.foreach_set("uv", [component for uv in values for component in uv])
    for name, values in source_mesh.color_layers.items():
        if len(values) != loop_count:
            report(
                {"WARNING"},
                f"{source.name}: skipped color set {name!r}; it has {len(values)} values "
                f"for {loop_count} mesh loops.",
            )
            continue
        layer = mesh.color_attributes.new(
            name=name or "Color",
            type="FLOAT_COLOR",
            domain="CORNER",
        )
        layer.data.foreach_set(
            "color", [component for color in values for component in color]
        )
    if import_materials:
        resolved_face_materials = [
            name or (source.material or "")
            for name in source_mesh.face_materials
        ]
        material_names = [
            name for name in dict.fromkeys(resolved_face_materials) if name
        ]
        if not material_names and source.material:
            material_names = [source.material]
        slots: dict[str, int] = {}
        for material_name in material_names:
            material = _ensure_material(materials, material_name, report)
            mesh.materials.append(material)
            slots[material_name] = len(mesh.materials) - 1
        for polygon, material_name in zip(mesh.polygons, resolved_face_materials):
            if not material_name:
                continue
            if material_name in slots:
                polygon.material_index = slots[material_name]
            else:
                material = _ensure_material(materials, material_name, report)
                mesh.materials.append(material)
                slots[material_name] = len(mesh.materials) - 1
                polygon.material_index = slots[material_name]
    return mesh


def _make_camera(source: SceneObject) -> bpy.types.Camera:
    settings = source.camera
    assert settings is not None
    camera = bpy.data.cameras.new(source.name)
    camera.type = settings.projection
    camera.clip_start = max(1e-6, settings.near)
    camera.clip_end = max(camera.clip_start, settings.far)
    if settings.projection == "ORTHO":
        camera.ortho_scale = settings.ortho_height
    else:
        fov = max(0.5, min(179.0, settings.field_of_view))
        if settings.fov_type == "VERTICAL":
            camera.sensor_fit = "VERTICAL"
            camera.angle_y = radians(fov)
        else:
            camera.sensor_fit = "HORIZONTAL"
            camera.angle_x = radians(fov)
    if settings.aspect:
        camera["softimage_aspect"] = settings.aspect
    return camera


def _make_light(source: SceneObject) -> bpy.types.Light:
    settings = source.light
    assert settings is not None
    light = bpy.data.lights.new(source.name, settings.kind)
    light.color = settings.color
    light.energy = LIGHT_POWER.get(settings.kind, 1000.0) * settings.intensity
    if settings.kind == "SPOT":
        cone = max(1.0, min(180.0, settings.cone_angle))
        light.spot_size = radians(cone)
        if settings.cone_angle:
            light.spot_blend = max(
                0.0, min(1.0, settings.spread_angle / settings.cone_angle)
            )
    return light


def _look_at(
    position: tuple[float, float, float],
    target: tuple[float, float, float],
    roll: float,
) -> Matrix:
    location = Vector(convert_point(position))
    direction = Vector(convert_point(target)) - location
    if direction.length_squared < 1e-12:
        direction = Vector((0.0, 0.0, -1.0))
    rotation = direction.to_track_quat("-Z", "Y").to_matrix().to_4x4()
    if roll:
        rotation = rotation @ Matrix.Rotation(radians(roll), 4, "Z")
    return Matrix.Translation(location) @ rotation


def _find_material(
    materials: dict[str, bpy.types.Material], name: str
) -> bpy.types.Material | None:
    return materials.get(name) or materials.get(name.rsplit(".", 1)[-1])


def _ensure_material(
    materials: dict[str, bpy.types.Material],
    name: str,
    report: Report,
) -> bpy.types.Material:
    material = _find_material(materials, name)
    if material is not None:
        return material
    short_name = name.rsplit(".", 1)[-1] or "Material"
    material = bpy.data.materials.new(short_name)
    material["softimage_missing_definition"] = name
    materials[name] = material
    materials.setdefault(short_name, material)
    report(
        {"WARNING"},
        f"Material {name!r} is referenced by geometry but has no definition; "
        "created a placeholder.",
    )
    return material


def _build_materials(
    scene: Scene,
    resolver: ImageResolver,
    import_textures: bool,
    report: Report,
) -> dict[str, bpy.types.Material]:
    made: dict[str, bpy.types.Material] = {}
    for source in scene.materials.values():
        material = _make_material(
            source,
            scene,
            resolver,
            import_textures,
            report,
        )
        made[source.name] = material
        made.setdefault(source.name.rsplit(".", 1)[-1], material)
    return made


def load_blender_image(path: str | Path) -> bpy.types.Image:
    """Load an image into Blender, decoding Softimage .pic files natively."""
    resolved = str(Path(path).resolve())
    if pic_image.is_pic_file(resolved):
        for existing in bpy.data.images:
            if existing.get("softimage_source_path") == resolved:
                return existing
        try:
            width, height, has_alpha, pixels = pic_image.load_pic_file(resolved)
        except (OSError, pic_image.PICError) as exc:
            raise RuntimeError(str(exc)) from exc
        image = bpy.data.images.new(Path(resolved).name, width, height, alpha=has_alpha)
        image.pixels.foreach_set(pixels)
        image.pack()
        image["softimage_source_path"] = resolved
        return image
    loaded = bpy.data.images.load(resolved, check_existing=True)
    if not loaded.has_data and tuple(loaded.size) == (0, 0):
        if loaded.users == 0:
            bpy.data.images.remove(loaded)
        raise RuntimeError("unsupported or unreadable image format")
    return loaded


def _attach_image_node(
    nodes,
    links,
    scene: Scene,
    resolver: ImageResolver,
    material: bpy.types.Material,
    image_ref: str,
    location: tuple[float, float],
    colorspace: str,
    uv_node,
    report: Report,
    *,
    mark_missing: bool,
):
    filename = (
        scene.images.get(image_ref)
        or scene.images.get(image_ref.rsplit(".", 1)[-1])
        or image_ref
    )
    found = resolver.resolve(filename)
    if not found:
        if mark_missing:
            material["softimage_missing_image"] = filename
        report(
            {"WARNING"},
            f"Material {material.name}: image file not found: {filename}",
        )
        return None
    try:
        loaded_image = load_blender_image(found)
    except RuntimeError as exc:
        if mark_missing:
            material["softimage_missing_image"] = filename
        report(
            {"WARNING"},
            f"Material {material.name}: could not load image {filename}: {exc}",
        )
        return None
    if colorspace != "sRGB":
        try:
            loaded_image.colorspace_settings.name = colorspace
        except (AttributeError, TypeError, ValueError):
            pass
    texture = nodes.new("ShaderNodeTexImage")
    texture.location = location
    texture.label = filename
    texture.image = loaded_image
    if uv_node is not None:
        links.new(uv_node.outputs["UV"], texture.inputs["Vector"])
    return texture


def _make_material(
    source: Material,
    scene: Scene,
    resolver: ImageResolver,
    import_textures: bool,
    report: Report,
) -> bpy.types.Material:
    material = bpy.data.materials.new(source.name.rsplit(".", 1)[-1] or source.name)
    if material.node_tree is None:
        material.use_nodes = True
    material.diffuse_color = source.diffuse
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    if bsdf is None:
        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        output = nodes.get("Material Output") or nodes.new("ShaderNodeOutputMaterial")
        links.new(bsdf.outputs[0], output.inputs["Surface"])
    _set_input(bsdf, "Base Color", source.diffuse)
    _set_input(bsdf, "Roughness", source.roughness)
    _set_input(bsdf, "Metallic", source.metallic)
    _set_input(bsdf, "Specular Tint", (*source.specular, 1.0))
    _set_input(bsdf, "Alpha", source.alpha)
    if source.emission_strength:
        _set_input(bsdf, "Emission Color", (*source.emission, 1.0))
        _set_input(bsdf, "Emission Strength", source.emission_strength)
    material["softimage_shader"] = source.shader
    if import_textures and (source.image or source.specular_image or source.normal_image):
        uv_node = None
        if source.uv_map:
            uv_node = nodes.new("ShaderNodeUVMap")
            uv_node.location = (-650, 0)
            uv_node.uv_map = source.uv_map
        diffuse_tex = None
        if source.image:
            diffuse_tex = _attach_image_node(
                nodes,
                links,
                scene,
                resolver,
                material,
                source.image,
                (-350, 200),
                "sRGB",
                uv_node,
                report,
                mark_missing=True,
            )
            if diffuse_tex is not None:
                links.new(diffuse_tex.outputs["Color"], bsdf.inputs["Base Color"])
                if source.alpha < 1.0 and diffuse_tex.outputs.get("Alpha"):
                    links.new(diffuse_tex.outputs["Alpha"], bsdf.inputs["Alpha"])
            elif max(source.diffuse[:3]) < 1e-4:
                fallback_color = (0.8, 0.8, 0.8, source.diffuse[3])
                _set_input(bsdf, "Base Color", fallback_color)
                material.diffuse_color = fallback_color
                material["softimage_black_diffuse_fallback"] = True
        if source.specular_image and bsdf.inputs.get("Specular IOR Level") is not None:
            spec_tex = _attach_image_node(
                nodes,
                links,
                scene,
                resolver,
                material,
                source.specular_image,
                (-350, -80),
                "Non-Color",
                uv_node,
                report,
                mark_missing=False,
            )
            if spec_tex is not None:
                links.new(spec_tex.outputs["Color"], bsdf.inputs["Specular IOR Level"])
        if source.normal_image and bsdf.inputs.get("Normal") is not None:
            norm_tex = _attach_image_node(
                nodes,
                links,
                scene,
                resolver,
                material,
                source.normal_image,
                (-420, -360),
                "Non-Color",
                uv_node,
                report,
                mark_missing=False,
            )
            if norm_tex is not None:
                normal_map = nodes.new("ShaderNodeNormalMap")
                normal_map.location = (-160, -360)
                links.new(norm_tex.outputs["Color"], normal_map.inputs["Color"])
                links.new(normal_map.outputs["Normal"], bsdf.inputs["Normal"])
        if uv_node is not None and not uv_node.outputs["UV"].is_linked:
            nodes.remove(uv_node)
    return material


def _wire_vertex_colors(made: dict[int, bpy.types.Object]) -> None:
    """Wire painted vertex-color attributes to unlinked Principled BSDF Base Color inputs."""
    mat_users: dict[str, set[str]] = {}
    meshes = [obj for obj in made.values() if obj.type == "MESH" and obj.data is not None]
    for obj in meshes:
        for mat in obj.data.materials:
            if mat is not None:
                mat_users.setdefault(mat.name, set()).add(obj.name)

    for obj in meshes:
        attrs = obj.data.color_attributes
        if not attrs:
            continue
        layer_name = attrs[0].name
        explicit_vcol = layer_name.lower() == "vertex_color"
        if not obj.data.materials:
            if explicit_vcol:
                mat = bpy.data.materials.new(f"{obj.name}_VCol")
                if mat.node_tree is None:
                    mat.use_nodes = True
                bsdf = next(
                    (n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"),
                    None,
                )
                if bsdf is not None:
                    vcol_node = mat.node_tree.nodes.new("ShaderNodeVertexColor")
                    vcol_node.layer_name = layer_name
                    vcol_node.location = (-250, 120)
                    mat.node_tree.links.new(vcol_node.outputs["Color"], bsdf.inputs["Base Color"])
                obj.data.materials.append(mat)
            continue

        for slot_idx, mat in enumerate(list(obj.data.materials)):
            if mat is None or mat.node_tree is None:
                continue
            bsdf = next(
                (n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"),
                None,
            )
            if bsdf is None or bsdf.inputs["Base Color"].is_linked:
                continue
            if not (explicit_vcol or mat.get("softimage_black_diffuse_fallback")):
                continue
            if len(mat_users.get(mat.name, set())) > 1:
                mat = mat.copy()
                obj.data.materials[slot_idx] = mat
                bsdf = next(
                    (n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"),
                    None,
                )
            vcol_node = mat.node_tree.nodes.new("ShaderNodeVertexColor")
            vcol_node.layer_name = layer_name
            vcol_node.location = (-250, 120)
            mat.node_tree.links.new(vcol_node.outputs["Color"], bsdf.inputs["Base Color"])


def _set_input(node, name: str, value) -> None:
    socket = node.inputs.get(name)
    if socket is None:
        return
    if isinstance(value, tuple):
        current = socket.default_value
        length = len(current) if hasattr(current, "__len__") else len(value)
        socket.default_value = (value + (1.0,) * length)[:length]
    else:
        socket.default_value = value


def _is_visibility_channel(channel: str) -> bool:
    cleaned = channel.upper().replace("_", "").replace("-", "")
    if cleaned in {"NODEVIS", "VISIBILITY", "VIEWVIS", "RENDVIS"}:
        return True
    last = channel.rsplit(".", 1)[-1].upper()
    return last in {"VISIBILITY", "VIEWVIS", "RENDVIS"}


def _populate_fcurve(
    target_fcurves,
    data_path: str,
    index: int,
    points: list[tuple[float, float]],
    interpolation: str,
    extrapolation: str = "",
) -> None:
    fcurve = target_fcurves.new(data_path=data_path, index=index)
    fcurve.keyframe_points.add(len(points))
    for point, (frame, value) in zip(fcurve.keyframe_points, points):
        point.co = (frame, value)
        point.interpolation = interpolation
        if interpolation == "BEZIER":
            point.handle_left_type = "AUTO_CLAMPED"
            point.handle_right_type = "AUTO_CLAMPED"
    if extrapolation in {"CYCLE", "CYCLE_OFFSET", "OSCILLATE"}:
        modifier = fcurve.modifiers.new(type="CYCLES")
        modifier.mode_before = "NONE"
        modifier.mode_after = {
            "CYCLE": "REPEAT",
            "CYCLE_OFFSET": "REPEAT_OFFSET",
            "OSCILLATE": "MIRROR",
        }[extrapolation]
    fcurve.update()


def _sample_transform_frames(
    source: SceneObject,
    channels: dict[tuple[str, int], tuple[AnimationCurve, list[tuple[float, ...]]]],
    *,
    own_fix: bool = False,
    parent_fix: bool = False,
) -> tuple[list[tuple[float, Matrix]], str, str]:
    frames = sorted({key[0] for _curve, keys in channels.values() for key in keys})
    default_pos, default_rot, default_scl = _polymatricks_defaults(source.transform)
    samples: list[tuple[float, Matrix]] = []
    for frame in frames:
        position = list(default_pos)
        rotation = list(default_rot)
        scale = list(default_scl)
        destinations = {"location": position, "rotation_euler": rotation, "scale": scale}
        for (data_path, index), (curve, sorted_keys) in channels.items():
            destinations[data_path][index] = _sample_curve(curve, frame, sorted_keys)
        local_si = _evaluated_local_matrix(source.transform, destinations)
        matrix = C @ local_si @ C_INV
        if parent_fix:
            matrix = C_INV @ matrix
        if own_fix:
            matrix = matrix @ C
        samples.append((frame, matrix))

    interpolation = "LINEAR"
    if all("CONSTANT" in curve.interpolation.upper() for curve, _ in channels.values()):
        interpolation = "CONSTANT"
    elif any(
        "CUBIC" in curve.interpolation.upper() or "HERMITE" in curve.interpolation.upper()
        for curve, _ in channels.values()
    ):
        interpolation = "BEZIER"

    extraps = {curve.extrapolation for curve, _ in channels.values() if curve.extrapolation}
    extrapolation = next(iter(extraps), "") if len(extraps) == 1 else ""
    return samples, interpolation, extrapolation


def _animate_object(
    obj: bpy.types.Object,
    source: SceneObject,
    report: Report,
    *,
    own_fix: bool = False,
    parent_fix: bool = False,
) -> None:
    grouped: dict[str, list[AnimationCurve]] = {}
    for curve in source.animation:
        grouped.setdefault(curve.action, []).append(curve)

    animation_data = None
    created_any = False
    order = source.transform.rotation_order
    for action_name, group_curves in grouped.items():
        channels = {
            mapping: (curve, sorted(curve.keys, key=lambda item: item[0]))
            for curve in group_curves
            if (mapping := _channel_mapping(curve.channel)) is not None and curve.keys
        }
        vis_curves = [
            sorted(curve.keys, key=lambda item: item[0])
            for curve in group_curves
            if _is_visibility_channel(curve.channel) and curve.keys
        ]
        if not channels and not vis_curves:
            continue

        clip_label = f"{source.name} Action" if not action_name else f"{source.name} - {action_name}"
        action = bpy.data.actions.new(clip_label)

        decomposed: list[tuple[float, tuple[Vector, Euler, Vector]]] = []
        interpolation = "LINEAR"
        extrapolation = ""
        if channels:
            raw_mats, interpolation, extrapolation = _sample_transform_frames(
                source, channels, own_fix=own_fix, parent_fix=parent_fix
            )
            prev_euler: Euler | None = None
            for frame, matrix in raw_mats:
                location, quaternion, converted_scale = matrix.decompose()
                converted_rotation = (
                    quaternion.to_euler(order)
                    if prev_euler is None
                    else quaternion.to_euler(order, prev_euler)
                )
                prev_euler = converted_rotation
                decomposed.append((frame, (location, converted_rotation, converted_scale)))

        vis_points = [
            (key[0], 0.0 if key[1] > 0.5 else 1.0)
            for key in (vis_curves[-1] if vis_curves else ())
        ]

        if hasattr(action, "slots"):
            slot = action.slots.new(obj.id_type, obj.name)
            layer = action.layers.new("Softimage")
            strip = layer.strips.new(type="KEYFRAME")
            target_fcurves = strip.channelbag(slot, ensure=True).fcurves
        else:
            slot = None
            target_fcurves = action.fcurves

        if decomposed:
            for data_path, value_index in (
                ("location", 0),
                ("rotation_euler", 1),
                ("scale", 2),
            ):
                for component in range(3):
                    _populate_fcurve(
                        target_fcurves,
                        data_path,
                        component,
                        [(frame, values[value_index][component]) for frame, values in decomposed],
                        interpolation,
                        extrapolation,
                    )
        if vis_points:
            for data_path in ("hide_viewport", "hide_render"):
                _populate_fcurve(target_fcurves, data_path, 0, vis_points, "CONSTANT")

        if animation_data is None:
            animation_data = obj.animation_data_create()
            animation_data.action = action
            if slot is not None:
                animation_data.action_slot = slot
        else:
            action.use_fake_user = True
        created_any = True

    if not created_any:
        report(
            {"WARNING"},
            f"{source.name}: no supported transform channels were found in its F-curves.",
        )


def _animate_armatures(
    arm_clusters: list[dict[str, object]],
    bone_armature: dict[int, tuple[bpy.types.Object, str]],
    parent_of: dict[int, SceneObject | None],
    report: Report,
) -> None:
    for cluster in arm_clusters:
        arm_obj = cluster["arm_obj"]
        bones = cluster["bones"]
        cluster_ids = cluster["cluster_ids"]
        bone_names = cluster["bone_names"]
        bone_rest_arm = cluster["bone_rest_arm"]
        bone_vis_rot = cluster["bone_vis_rot"]
        parent_rel_bl = cluster["parent_rel_bl"]

        actions_ordered: dict[str, list[tuple[SceneObject, list[AnimationCurve]]]] = {}
        for bone in bones:
            if not bone.animation:
                continue
            by_action: dict[str, list[AnimationCurve]] = {}
            for curve in bone.animation:
                by_action.setdefault(curve.action, []).append(curve)
            for action_name, curves in by_action.items():
                actions_ordered.setdefault(action_name, []).append((bone, curves))

        animation_data = None
        for action_name, bone_entries in actions_ordered.items():
            clip_label = (
                f"{arm_obj.name} Action"
                if not action_name
                else f"{arm_obj.name} - {action_name}"
            )
            action = None
            target_fcurves = None
            slot = None

            for bone, curves in bone_entries:
                channels = {
                    mapping: (curve, sorted(curve.keys, key=lambda item: item[0]))
                    for curve in curves
                    if (mapping := _channel_mapping(curve.channel)) is not None and curve.keys
                }
                if not channels:
                    continue

                if action is None:
                    action = bpy.data.actions.new(clip_label)
                    if hasattr(action, "slots"):
                        slot = action.slots.new(arm_obj.id_type, arm_obj.name)
                        layer = action.layers.new("Softimage")
                        strip = layer.strips.new(type="KEYFRAME")
                        target_fcurves = strip.channelbag(slot, ensure=True).fcurves
                    else:
                        target_fcurves = action.fcurves

                raw_mats, interpolation, extrapolation = _sample_transform_frames(
                    bone, channels
                )
                p = parent_of.get(id(bone))
                if p is not None and id(p) in cluster_ids:
                    rest_local = bone_rest_arm[id(p)].inverted() @ bone_rest_arm[id(bone)]
                    rest_inv = rest_local.inverted()
                    pre_mat = Matrix.Identity(4)
                else:
                    rest_inv = bone_rest_arm[id(bone)].inverted()
                    pre_mat = parent_rel_bl[id(bone)]

                order = bone.transform.rotation_order
                rv = bone_vis_rot.get(id(bone), Matrix.Identity(4))
                rv_inv = rv.inverted()
                prev_euler: Euler | None = None
                decomposed: list[tuple[float, tuple[Vector, Euler, Vector]]] = []
                for frame, local_bl in raw_mats:
                    pose_basis = rv_inv @ (rest_inv @ (pre_mat @ local_bl)) @ rv
                    loc, quat, scl = pose_basis.decompose()
                    rot = (
                        quat.to_euler(order)
                        if prev_euler is None
                        else quat.to_euler(order, prev_euler)
                    )
                    prev_euler = rot
                    decomposed.append((frame, (loc, rot, scl)))

                escaped_name = bone_names[id(bone)].replace('"', '\\"')
                prefix = f'pose.bones["{escaped_name}"]'
                for prop_name, value_index in (
                    ("location", 0),
                    ("rotation_euler", 1),
                    ("scale", 2),
                ):
                    for component in range(3):
                        _populate_fcurve(
                            target_fcurves,
                            f"{prefix}.{prop_name}",
                            component,
                            [
                                (frame, values[value_index][component])
                                for frame, values in decomposed
                            ],
                            interpolation,
                            extrapolation,
                        )

            if action is None:
                continue
            if animation_data is None:
                animation_data = arm_obj.animation_data_create()
                animation_data.action = action
                if slot is not None:
                    animation_data.action_slot = slot
            else:
                action.use_fake_user = True


def _channel_mapping(channel: str) -> tuple[str, int] | None:
    normalized = (
        channel.upper()
        .replace("_", "-")
        .replace(".", "-")
        .replace(" ", "-")
    )
    aliases = {
        "POS": "TRANSLATION",
        "POSITION": "TRANSLATION",
        "TRANS": "TRANSLATION",
        "ROT": "ROTATION",
        "SCL": "SCALING",
        "SCALE": "SCALING",
    }
    parts = [part for part in normalized.split("-") if part]
    while parts and parts[0] in {"KINE", "LOCAL", "GLOBAL"}:
        parts.pop(0)
    if len(parts) == 1:
        for prefix in ("POS", "ROT", "SCL"):
            if parts[0].startswith(prefix) and parts[0][-1:] in "XYZ":
                parts = [prefix, parts[0][-1]]
                break
    elif len(parts) < 2:
        for prefix in ("POS", "ROT", "SCL"):
            if normalized.startswith(prefix) and normalized[-1:] in "XYZ":
                parts = [prefix, normalized[-1]]
                break
    if len(parts) < 2 or parts[-1] not in {"X", "Y", "Z"}:
        return None
    kind = aliases.get(parts[0], parts[0])
    data_path = {
        "TRANSLATION": "location",
        "ROTATION": "rotation_euler",
        "SCALING": "scale",
    }.get(kind)
    if data_path is None:
        return None
    return data_path, "XYZ".index(parts[-1])


def _sample_curve(
    curve: AnimationCurve,
    frame: float,
    keys: list[tuple[float, ...]] | None = None,
) -> float:
    sorted_keys = (
        keys if keys is not None else sorted(curve.keys, key=lambda item: item[0])
    )
    if frame <= sorted_keys[0][0]:
        return sorted_keys[0][1]
    if frame >= sorted_keys[-1][0]:
        return sorted_keys[-1][1]
    interp = curve.interpolation.upper()
    for left, right in zip(sorted_keys, sorted_keys[1:]):
        if left[0] <= frame <= right[0]:
            dt = right[0] - left[0]
            if "CONSTANT" in interp or dt == 0.0:
                return left[1]
            t = (frame - left[0]) / dt
            if ("CUBIC" in interp or "HERMITE" in interp) and len(left) >= 6 and len(right) >= 6:
                m0 = (left[5] / left[4]) * dt if abs(left[4]) > 1e-9 else 0.0
                m1 = (right[3] / right[2]) * dt if abs(right[2]) > 1e-9 else 0.0
                t2 = t * t
                t3 = t2 * t
                return (
                    (2.0 * t3 - 3.0 * t2 + 1.0) * left[1]
                    + (t3 - 2.0 * t2 + t) * m0
                    + (-2.0 * t3 + 3.0 * t2) * right[1]
                    + (t3 - t2) * m1
                )
            return left[1] + (right[1] - left[1]) * t
    return sorted_keys[-1][1]
