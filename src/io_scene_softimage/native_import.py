# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender adapter for the vendored native Softimage scene reader."""

from __future__ import annotations

import math
from math import cos, radians, sin, sqrt

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

from . import native_materials
from .blender_scene import LIGHT_POWER, _bone_vis_rotation, _populate_fcurve, convert_point
from .native_scn import fcurve as scn_fcurve, rebuild
from .native_scn.scene import Transform as ScnTransform


C = Matrix.Rotation(radians(90.0), 4, "X")
C_INV = C.inverted()
FIXED_KINDS = {"camera", "light"}
SKELETON_KINDS = {"root", "bone", "eff"}


def _local_matrix(transform) -> Matrix:
    quaternion = Quaternion(transform.quat)
    if quaternion.magnitude < 1e-9:
        quaternion = Euler(
            tuple(radians(value) for value in transform.rot),
            "XYZ",
        ).to_quaternion()
    else:
        quaternion.normalize()
    return Matrix.LocRotScale(
        Vector(transform.pos),
        quaternion,
        Vector(transform.scl),
    )


def _blender_matrix(transform, own_fix: bool, parent_fix: bool, neutral=None) -> Matrix:
    local_si = _local_matrix(transform)
    if neutral is not None:
        local_si = _local_matrix(neutral) @ local_si
    matrix = C @ local_si @ C_INV
    if parent_fix:
        matrix = C_INV @ matrix
    if own_fix:
        matrix = matrix @ C
    return matrix


def _orthonormal(matrix: Matrix) -> Matrix:
    loc, quat, _scl = matrix.decompose()
    return Matrix.Translation(loc) @ quat.to_matrix().to_4x4()


def build(
    context,
    scene,
    report,
    use_collection: bool = True,
    import_materials: bool = True,
    import_textures: bool = True,
    search_textures: bool = True,
    import_animation: bool = True,
    import_armatures: bool = True,
):
    base_collection = context.collection or context.scene.collection
    collection = base_collection
    if use_collection:
        name = bpy.path.display_name_from_filepath(scene.path)
        collection = bpy.data.collections.new(name)
        base_collection.children.link(collection)
    for selected in list(context.selected_objects):
        selected.select_set(False)
    made: dict[int, bpy.types.Object] = {}
    objects: list[bpy.types.Object] = []
    skel_binding: dict[int, tuple[bpy.types.Object, str, Matrix, Matrix, float]] = {}
    deformer_ids: set[int] = set()
    bind_poses_si: dict[int, ScnTransform] = {}
    envelope_vgroups: dict[int, list[tuple[int, bpy.types.VertexGroup]]] = {}

    for so in scene.objects:
        env = getattr(so, "envelope", None)
        if env is None:
            continue
        for deformer in env.deformers:
            tid = id(deformer.target)
            deformer_ids.add(tid)
            if deformer.bind_pose is not None and tid not in bind_poses_si:
                bind_poses_si[tid] = deformer.bind_pose

    world_si: dict[int, Matrix] = {}

    def _calc_world_si(node, parent_world: Matrix) -> None:
        local_m = _local_matrix(node.local)
        if getattr(node, "neutral", None) is not None:
            local_m = _local_matrix(node.neutral) @ local_m
        cur_world = parent_world @ local_m
        world_si[id(node)] = cur_world
        for child in node.children:
            _calc_world_si(child, cur_world)

    for root in scene.roots:
        _calc_world_si(root, Matrix.Identity(4))

    def make(source):
        if source.kind == "polymsh" and source.mesh is not None:
            npts = len(source.mesh.points)
            valid_polygons = [
                poly
                for poly in source.mesh.polygons
                if len(poly) >= 3 and all(0 <= idx < npts for idx in poly)
            ]
            if len(valid_polygons) < len(source.mesh.polygons):
                report(
                    {"WARNING"},
                    f"{source.name}: skipped {len(source.mesh.polygons) - len(valid_polygons)} invalid polygon(s).",
                )
            mesh = bpy.data.meshes.new(source.name)
            mesh.from_pydata(
                [convert_point(point) for point in source.mesh.points],
                [],
                valid_polygons,
            )
            mesh.update()
            obj = bpy.data.objects.new(source.name, mesh)
            ops = list(source.ops)
            env = getattr(source, "envelope", None)
            if import_armatures and env is not None:
                ops = [op for op in ops if op != "envelopop"]
                vgroups: list[tuple[int, bpy.types.VertexGroup]] = []
                for deformer in env.deformers:
                    vg = obj.vertex_groups.new(name=deformer.target.name)
                    for vi, weight in deformer.weights:
                        if 0 <= vi < npts and weight > 0.0:
                            vg.add([vi], weight, "REPLACE")
                    vgroups.append((id(deformer.target), vg))
                envelope_vgroups[id(source)] = vgroups
            if ops:
                obj["softimage_unapplied_operators"] = ", ".join(ops)
            return obj
        if source.kind == "polymsh" and source.generator is not None:
            ops = list(source.generator.get("ops") or [])
            moves = source.generator.get("moves")
            rebuilt = None
            if moves and "movecomponentop" in ops:
                rebuilt = rebuild.with_moves(source.generator, moves)
                if rebuilt is not None:
                    ops = [op for op in ops if op != "movecomponentop"]
            if rebuilt is None:
                rebuilt = rebuild.primitive_mesh(source.generator)
            if rebuilt is not None:
                points, polygons = rebuilt
                mesh = bpy.data.meshes.new(source.name)
                mesh.from_pydata(
                    [convert_point(point) for point in points],
                    [],
                    polygons,
                )
                mesh.update()
                obj = bpy.data.objects.new(source.name, mesh)
                if ops:
                    obj["softimage_unapplied_operators"] = ", ".join(ops)
                return obj
            fallback = _fallback_primitive(source)
            if fallback is not None:
                fallback["softimage_live_primitive"] = source.generator["type"]
                fallback["softimage_import_notes"] = (
                    "Rebuilt from generator parameters; exact Softimage point order "
                    "and stacked operators were not preserved."
                )
                return fallback
            report(
                {"WARNING"},
                f"{source.name}: live {source.generator['type']} could not be rebuilt; "
                "imported as an empty.",
            )
        if source.kind == "camera":
            settings = source.camera or {}
            camera = bpy.data.cameras.new(source.name)
            if settings.get("proj", 1) == 0:
                camera.type = "ORTHO"
                camera.ortho_scale = settings.get("orthoheight", 10.0)
            elif settings.get("fov"):
                fov = max(0.5, min(179.0, float(settings["fov"])))
                camera.sensor_fit = (
                    "VERTICAL" if settings.get("fovtype", 1) == 0 else "HORIZONTAL"
                )
                if camera.sensor_fit == "VERTICAL":
                    camera.angle_y = radians(fov)
                else:
                    camera.angle_x = radians(fov)
            clip_start = max(1e-6, float(settings.get("near", camera.clip_start)))
            clip_end = max(clip_start, float(settings.get("far", camera.clip_end)))
            camera.clip_start = clip_start
            camera.clip_end = clip_end
            return bpy.data.objects.new(source.name, camera)
        if source.kind == "light":
            settings = source.light or {}
            kind = {0: "POINT", 1: "SUN", 2: "SPOT"}.get(
                settings.get("Type", 0), "POINT"
            )
            light = bpy.data.lights.new(source.name, kind)
            shader = settings.get("soft_light")
            intensity = 0.75
            if shader:
                light.color = (shader["red"], shader["green"], shader["blue"])
                light.use_shadow = bool(shader["shadow"])
                intensity = shader["intensity"]
            light.energy = LIGHT_POWER[kind] * intensity / 0.75
            if kind == "SPOT":
                raw_cone = float(settings.get("LightCone", 60.0))
                cone = max(1.0, min(180.0, raw_cone))
                light.spot_size = radians(cone)
                if shader and raw_cone:
                    light.spot_blend = max(
                        0.0, min(1.0, shader["spread"] / raw_cone)
                    )
            return bpy.data.objects.new(source.name, light)
        obj = bpy.data.objects.new(source.name, None)
        if source.kind in SKELETON_KINDS:
            obj.empty_display_type = "ARROWS"
            obj.empty_display_size = (
                source.bone_length if (source.bone_length and source.bone_length > 0) else 0.15
            )
            obj["softimage_skeleton_kind"] = source.kind
        return obj

    def _is_armature_node(node) -> bool:
        return node.kind in SKELETON_KINDS or id(node) in deformer_ids

    def _collect_skeleton_subtree(root_so):
        skel_nodes = []
        non_skel_children = []

        def visit(node):
            skel_nodes.append(node)
            for child in node.children:
                if _is_armature_node(child):
                    visit(child)
                else:
                    non_skel_children.append((child, node))

        visit(root_so)
        return skel_nodes, non_skel_children

    def _build_skeleton_subtree(root_so, parent_source):
        skel_nodes, non_skel_children = _collect_skeleton_subtree(root_so)
        arm_data = bpy.data.armatures.new(root_so.name)
        arm_data.display_type = "OCTAHEDRAL"
        arm_obj = bpy.data.objects.new(root_so.name, arm_data)
        arm_obj.show_in_front = True
        collection.objects.link(arm_obj)
        objects.append(arm_obj)
        if parent_source is not None and id(parent_source) in made:
            arm_obj.parent = made[id(parent_source)]
            arm_obj.matrix_basis = Matrix.Identity(4)

        parent_fix_root = (
            parent_source is not None and parent_source.kind in FIXED_KINDS
        )
        parent_world_bl = (
            Matrix.Identity(4)
            if parent_source is None
            else (C @ world_si[id(parent_source)] @ C_INV)
        )
        parent_world_inv = parent_world_bl.inverted()

        rest_arm: dict[int, Matrix] = {}
        pose_arm: dict[int, Matrix] = {}
        local_mats: dict[int, Matrix] = {}
        for sn in skel_nodes:
            local_mat = _blender_matrix(
                sn.local,
                own_fix=False,
                parent_fix=(sn is root_so and parent_fix_root),
                neutral=getattr(sn, "neutral", None),
            )
            local_mats[id(sn)] = local_mat
            if getattr(sn, "pose_constraint", None) is not None or id(sn) in deformer_ids:
                pose_world_bl = C @ _local_matrix(sn.glob) @ C_INV
                pose_arm[id(sn)] = _orthonormal(parent_world_inv @ pose_world_bl)
            elif sn is root_so:
                pose_arm[id(sn)] = _orthonormal(local_mat)
            else:
                pose_arm[id(sn)] = _orthonormal(pose_arm[id(sn.parent)] @ local_mat)

            bind_tr = bind_poses_si.get(id(sn))
            if bind_tr is not None:
                bind_world_bl = C @ _local_matrix(bind_tr) @ C_INV
                rest_arm[id(sn)] = _orthonormal(parent_world_inv @ bind_world_bl)
            else:
                rest_arm[id(sn)] = pose_arm[id(sn)]

        vis_rot: dict[int, Matrix] = {}
        for sn in skel_nodes:
            child_rests = [rest_arm[id(c)] for c in sn.children if id(c) in rest_arm]
            parent_rest = None if sn is root_so else rest_arm.get(id(sn.parent))
            vis_rot[id(sn)] = _bone_vis_rotation(
                rest_arm[id(sn)],
                child_rests,
                parent_rest,
                has_xsi_axis=(sn.kind == "bone"),
            )

        bone_names: dict[int, str] = {}
        bone_len_map: dict[int, float] = {}
        prev_active = context.view_layer.objects.active
        context.view_layer.objects.active = arm_obj
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            edit_bones_by_id: dict[int, bpy.types.EditBone] = {}
            for sn in skel_nodes:
                mat = rest_arm[id(sn)]
                head = mat.translation
                if sn.kind == "bone" and sn.bone_length and sn.bone_length > 1e-4:
                    bone_len = float(sn.bone_length)
                else:
                    dists = [
                        (rest_arm[id(c)].translation - head).length
                        for c in sn.children
                        if id(c) in rest_arm
                    ]
                    valid = [d for d in dists if d > 1e-4]
                    bone_len = sum(valid) / len(valid) if valid else 0.15

                eb = arm_data.edit_bones.new(sn.name)
                eb.head = Vector((0.0, 0.0, 0.0))
                eb.tail = Vector((0.0, bone_len, 0.0))
                eb.matrix = mat @ vis_rot[id(sn)]
                if sn is not root_so and id(sn.parent) in edit_bones_by_id:
                    eb.parent = edit_bones_by_id[id(sn.parent)]
                    eb.use_connect = False
                edit_bones_by_id[id(sn)] = eb
                bone_names[id(sn)] = eb.name
                bone_len_map[id(sn)] = bone_len
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")
            context.view_layer.objects.active = prev_active

        for sn in skel_nodes:
            bname = bone_names[id(sn)]
            rv = vis_rot[id(sn)]
            blen = bone_len_map.get(id(sn), 0.15)
            pbone = arm_obj.pose.bones[bname]
            pbone.rotation_mode = "XYZ"
            if sn is root_so:
                rest_local = rest_arm[id(sn)]
                pose_local = pose_arm[id(sn)]
            else:
                rest_parent_inv = rest_arm[id(sn.parent)].inverted()
                rest_local = rest_parent_inv @ rest_arm[id(sn)]
                pose_local = pose_arm[id(sn.parent)].inverted() @ pose_arm[id(sn)]
            skel_binding[id(sn)] = (arm_obj, bname, rest_local, rv, blen)
            target_local = (
                pose_local
                if (id(sn) in bind_poses_si or getattr(sn, "pose_constraint", None) is not None)
                else local_mats[id(sn)]
            )
            pbone.matrix_basis = rv.inverted() @ (rest_local.inverted() @ target_local) @ rv

        made[id(root_so)] = arm_obj
        for child_so, skel_parent_so in non_skel_children:
            walk(child_so, None)
            child_obj = made.get(id(child_so))
            if child_obj is not None:
                bname = bone_names[id(skel_parent_so)]
                blen = bone_len_map.get(id(skel_parent_so), 0.15)
                rv = vis_rot.get(id(skel_parent_so), Matrix.Identity(4))
                child_obj.parent = arm_obj
                child_obj.parent_type = "BONE"
                child_obj.parent_bone = bname
                child_obj.matrix_parent_inverse = (
                    Matrix.Translation(Vector((0.0, -blen, 0.0))) @ rv.inverted()
                )

    def walk(source, parent_source):
        if (
            import_armatures
            and _is_armature_node(source)
            and (parent_source is None or not _is_armature_node(parent_source))
            and any(
                node.kind in {"root", "bone"} or id(node) in deformer_ids
                for node in source.walk()
            )
        ):
            _build_skeleton_subtree(source, parent_source)
            return
        obj = make(source)
        collection.objects.link(obj)
        if parent_source is not None and id(parent_source) in made:
            obj.parent = made[id(parent_source)]
        obj.matrix_basis = _blender_matrix(
            source.local,
            own_fix=source.kind in FIXED_KINDS,
            parent_fix=(
                parent_source is not None and parent_source.kind in FIXED_KINDS
            ),
            neutral=getattr(source, "neutral", None),
        )
        made[id(source)] = obj
        objects.append(obj)
        for child in source.children:
            walk(child, source)

    for root in scene.roots:
        walk(root, None)
    if import_armatures:
        for so_id, vgroups in envelope_vgroups.items():
            mesh_obj = made.get(so_id)
            if mesh_obj is None:
                continue
            arm_objs: list[bpy.types.Object] = []
            seen_arms: set[int] = set()
            for target_id, vg in vgroups:
                binding = skel_binding.get(target_id)
                if binding is None:
                    continue
                arm_obj, bname, _rest_local, _rv, _blen = binding
                if vg.name != bname:
                    vg.name = bname
                if id(arm_obj) not in seen_arms:
                    seen_arms.add(id(arm_obj))
                    arm_objs.append(arm_obj)
            for arm_obj in arm_objs:
                mod = mesh_obj.modifiers.new(name=f"Envelope_{arm_obj.name}", type="ARMATURE")
                mod.object = arm_obj
                mod.use_vertex_groups = True
                mod.use_bone_envelopes = False
        _apply_pose_constraints(collection, scene, made, skel_binding)
    native_materials.apply(
        scene,
        made,
        report,
        import_materials=import_materials,
        import_textures=import_textures,
        search_textures=search_textures,
    )
    if import_animation:
        _apply_native_animation(context, scene, made, skel_binding)
    for obj in objects:
        obj.select_set(True)
    if objects:
        context.view_layer.objects.active = objects[0]
    return objects


def _ensure_action_fcurves(target, clip_name: str):
    action = bpy.data.actions.new(clip_name)
    animation_data = target.animation_data_create()
    animation_data.action = action
    if hasattr(action, "slots"):
        slot = action.slots.new(target.id_type, target.name)
        animation_data.action_slot = slot
        layer = action.layers.new("Softimage")
        strip = layer.strips.new(type="KEYFRAME")
        return strip.channelbag(slot, ensure=True).fcurves
    return action.fcurves


def _sample_native_fcurves(source):
    by_chan = {}
    for fc in source.fcurves:
        if fc.keys:
            by_chan[(fc.channel, fc.axis)] = fc
    if not by_chan:
        return [], "LINEAR"
    times = sorted({k.time for fc in by_chan.values() for k in fc.keys})
    fps = scn_fcurve.DEFAULT_FPS
    parent_fix = source.parent is not None and source.parent.kind in FIXED_KINDS
    own_fix = source.kind in FIXED_KINDS
    samples = []
    for t in times:
        temp = ScnTransform()
        temp.pos = list(source.local.pos)
        temp.rot = list(source.local.rot)
        temp.scl = list(source.local.scl)
        temp.quat = [0.0, 0.0, 0.0, 0.0]
        for (chan, axis), fc in by_chan.items():
            getattr(temp, chan)[axis] = fc.evaluate(t)
        local_bl = _blender_matrix(
            temp,
            own_fix=own_fix,
            parent_fix=parent_fix,
            neutral=getattr(source, "neutral", None),
        )
        samples.append((t * fps, local_bl))

    interps = {fc.interpolation for fc in by_chan.values()}
    if interps == {scn_fcurve.INTERP_CONSTANT}:
        interpolation = "CONSTANT"
    elif scn_fcurve.INTERP_CUBIC in interps:
        interpolation = "BEZIER"
    else:
        interpolation = "LINEAR"
    return samples, interpolation


def _write_matrix_fcurves(
    target_fcurves,
    samples: list[tuple[float, Matrix]],
    interpolation: str,
    prefix: str = "",
) -> None:
    prev_euler: Euler | None = None
    decomposed = []
    for frame, matrix in samples:
        loc, quat, scl = matrix.decompose()
        rot = quat.to_euler("XYZ") if prev_euler is None else quat.to_euler("XYZ", prev_euler)
        prev_euler = rot
        decomposed.append((frame, (loc, rot, scl)))
    for prop_name, value_index in (("location", 0), ("rotation_euler", 1), ("scale", 2)):
        data_path = f"{prefix}.{prop_name}" if prefix else prop_name
        for component in range(3):
            _populate_fcurve(
                target_fcurves,
                data_path,
                component,
                [(frame, vals[value_index][component]) for frame, vals in decomposed],
                interpolation,
            )


def _apply_native_animation(context, scene, made, skel_binding) -> None:
    arm_entries: dict[int, tuple[bpy.types.Object, list[tuple]]] = {}
    all_frames: list[float] = []

    for so in scene.objects:
        if not so.fcurves:
            continue
        samples, interpolation = _sample_native_fcurves(so)
        if not samples:
            continue
        all_frames.extend(frame for frame, _mat in samples)

        if id(so) in skel_binding:
            arm_obj, bname, rest_local, rv, _blen = skel_binding[id(so)]
            rest_inv = rest_local.inverted()
            rv_inv = rv.inverted()
            delta_samples = [
                (frame, rv_inv @ (rest_inv @ local_bl) @ rv)
                for frame, local_bl in samples
            ]
            arm_entries.setdefault(id(arm_obj), (arm_obj, []))[1].append(
                (bname, delta_samples, interpolation)
            )
            continue

        obj = made.get(id(so))
        if obj is None:
            continue
        obj.rotation_mode = "XYZ"
        target_fcurves = _ensure_action_fcurves(obj, f"{obj.name} Action")
        _write_matrix_fcurves(target_fcurves, samples, interpolation)

    for arm_obj, bone_rows in arm_entries.values():
        target_fcurves = _ensure_action_fcurves(arm_obj, f"{arm_obj.name} Action")
        for bname, delta_samples, interpolation in bone_rows:
            escaped_name = bname.replace('"', '\\"')
            prefix = f'pose.bones["{escaped_name}"]'
            _write_matrix_fcurves(target_fcurves, delta_samples, interpolation, prefix=prefix)

    if all_frames:
        fmin = int(math.floor(min(all_frames)))
        fmax = int(math.ceil(max(all_frames)))
        if fmin < context.scene.frame_start:
            context.scene.frame_start = fmin
        if fmax > context.scene.frame_end:
            context.scene.frame_end = fmax


def _is_identity_matrix(matrix: Matrix, eps: float = 1e-5) -> bool:
    ident = Matrix.Identity(4)
    return all(
        abs(matrix[row][col] - ident[row][col]) <= eps
        for row in range(4)
        for col in range(4)
    )


def _apply_pose_constraints(collection, scene, made, skel_binding) -> None:
    for so in scene.objects:
        pc = getattr(so, "pose_constraint", None)
        if pc is None or not pc.active or pc.blend <= 0.0:
            continue
        if id(pc.target) in skel_binding:
            tgt_obj, tgt_bname, _tgt_rest_local, rv_tgt, tgt_blen = skel_binding[id(pc.target)]
        elif id(pc.target) in made:
            tgt_obj = made[id(pc.target)]
            tgt_bname = ""
            rv_tgt = C if pc.target.kind in FIXED_KINDS else Matrix.Identity(4)
            tgt_blen = 0.0
        else:
            continue

        if id(so) in skel_binding:
            own_arm, own_bname, _own_rest_local, rv_dst, _own_blen = skel_binding[id(so)]
            cns_owner = own_arm.pose.bones[own_bname]
        elif id(so) in made:
            cns_owner = made[id(so)]
            rv_dst = C if so.kind in FIXED_KINDS else Matrix.Identity(4)
        else:
            continue

        o_si = C @ _local_matrix(pc.offset) @ C_INV
        m_off = rv_tgt.inverted() @ o_si @ rv_dst
        influence = max(0.0, min(1.0, float(pc.blend)))
        cns_name = f"SI_PoseConstraint_{pc.target.name}"

        if _is_identity_matrix(m_off):
            cns = cns_owner.constraints.new(type="COPY_TRANSFORMS")
            cns.name = cns_name
            cns.target = tgt_obj
            if tgt_bname:
                cns.subtarget = tgt_bname
            cns.target_space = "WORLD"
            cns.owner_space = "WORLD"
            cns.mix_mode = "REPLACE"
            cns.influence = influence
            continue

        helper = bpy.data.objects.new(f"{so.name}_cns_offset", None)
        helper.empty_display_type = "PLAIN_AXES"
        helper.empty_display_size = 0.05
        helper.hide_viewport = True
        helper.hide_render = True
        collection.objects.link(helper)
        helper.parent = tgt_obj
        if tgt_bname:
            helper.parent_type = "BONE"
            helper.parent_bone = tgt_bname
            helper.matrix_parent_inverse = Matrix.Translation(Vector((0.0, -tgt_blen, 0.0)))
        helper.matrix_basis = m_off

        cns = cns_owner.constraints.new(type="COPY_TRANSFORMS")
        cns.name = cns_name
        cns.target = helper
        cns.target_space = "WORLD"
        cns.owner_space = "WORLD"
        cns.mix_mode = "REPLACE"
        cns.influence = influence


def _fallback_primitive(source):
    import bmesh

    generator = source.generator
    kind = generator["type"]
    params = generator["params"]
    mesh = bpy.data.meshes.new(source.name)
    bmesh_data = bmesh.new()
    freed = False
    try:
        if kind == "cube":
            bmesh.ops.create_cube(
                bmesh_data,
                size=float(params.get("length", 8.0)),
            )
        elif kind == "sphere":
            bmesh.ops.create_uvsphere(
                bmesh_data,
                u_segments=max(3, int(params.get("subdivu", 8))),
                v_segments=max(3, int(params.get("subdivv", 8))),
                radius=float(params.get("radius", 4.0)),
            )
        elif kind == "grid":
            u = max(1, int(params.get("subdivu", 8)))
            v = max(1, int(params.get("subdivv", 8)))
            bmesh.ops.create_grid(
                bmesh_data,
                x_segments=u,
                y_segments=v,
                size=1.0,
            )
            scale_x = float(params.get("ulength", 8.0)) / 2.0
            scale_y = float(params.get("vlength", 8.0)) / 2.0
            for vertex in bmesh_data.verts:
                vertex.co.x *= scale_x
                vertex.co.y *= scale_y
        elif kind in {"cylinder", "cone"}:
            radius = float(params.get("radius", 4.0))
            bmesh.ops.create_cone(
                bmesh_data,
                cap_ends=True,
                cap_tris=False,
                segments=max(3, int(params.get("subdivu", 8))),
                radius1=radius,
                radius2=radius if kind == "cylinder" else 0.0,
                depth=float(params.get("height", 8.0)),
            )
        elif kind == "disc":
            bmesh.ops.create_circle(
                bmesh_data,
                cap_ends=True,
                cap_tris=False,
                segments=max(3, int(params.get("subdivu", 8))),
                radius=float(params.get("outerradius", 4.0)),
            )
        elif kind == "icosahedron":
            bmesh.ops.create_icosphere(
                bmesh_data,
                subdivisions=1,
                radius=float(params.get("radius", 4.0)),
            )
        elif kind == "torus":
            _build_torus(bmesh_data, params)
        elif kind in {"tetrahedron", "octahedron", "dodecahedron"}:
            _build_platonic(bmesh_data, kind, float(params.get("radius", 4.0)))
        else:
            bmesh_data.free()
            freed = True
            bpy.data.meshes.remove(mesh)
            return None
        bmesh_data.to_mesh(mesh)
    finally:
        if not freed:
            bmesh_data.free()
    return bpy.data.objects.new(source.name, mesh)


def _build_torus(bm, params):
    major_r = float(params.get("radius", 8.0))
    minor_r = float(params.get("sectionradius", 2.0))
    u = max(3, int(params.get("subdivu", 24)))
    v = max(3, int(params.get("subdivv", 8)))
    su = radians(float(params.get("startuangle", 0.0)))
    eu = radians(float(params.get("enduangle", 360.0)))
    sv = radians(float(params.get("startvangle", 0.0)))
    ev = radians(float(params.get("endvangle", 360.0)))
    full_u = abs(abs(eu - su) - radians(360.0)) < 1e-6
    full_v = abs(abs(ev - sv) - radians(360.0)) < 1e-6
    ncols = u if full_u else u + 1
    nrings = v if full_v else v + 1
    grid = []
    for i in range(ncols):
        a = su + (eu - su) * i / u
        ca, sa = cos(a), sin(a)
        col = []
        for j in range(nrings):
            b = sv + (ev - sv) * j / v
            ring_r = major_r + minor_r * cos(b)
            col.append(bm.verts.new((ring_r * ca, ring_r * sa, minor_r * sin(b))))
        grid.append(col)
    for i in range(u):
        ni = (i + 1) % ncols
        for j in range(v):
            nj = (j + 1) % nrings
            bm.faces.new((grid[i][j], grid[ni][j], grid[ni][nj], grid[i][nj]))
    import bmesh
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)


def _build_platonic(bm, kind, radius):
    import bmesh

    if kind == "tetrahedron":
        scale = radius / sqrt(3.0)
        coords = [(1, 1, 1), (1, -1, -1), (-1, 1, -1), (-1, -1, 1)]
        faces = [(0, 1, 2), (0, 3, 1), (0, 2, 3), (1, 3, 2)]
    elif kind == "octahedron":
        scale = radius
        coords = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]
        faces = [
            (0, 2, 4), (2, 1, 4), (1, 3, 4), (3, 0, 4),
            (2, 0, 5), (1, 2, 5), (3, 1, 5), (0, 3, 5),
        ]
    else:
        phi = (1.0 + sqrt(5.0)) / 2.0
        inv = 1.0 / phi
        scale = radius / sqrt(3.0)
        coords = [
            (1, 1, 1), (1, 1, -1), (1, -1, 1), (1, -1, -1),
            (-1, 1, 1), (-1, 1, -1), (-1, -1, 1), (-1, -1, -1),
            (0, inv, phi), (0, -inv, phi), (0, inv, -phi), (0, -inv, -phi),
            (inv, phi, 0), (-inv, phi, 0), (inv, -phi, 0), (-inv, -phi, 0),
            (phi, 0, inv), (phi, 0, -inv), (-phi, 0, inv), (-phi, 0, -inv),
        ]
        faces = [
            (8, 9, 2, 16, 0), (9, 8, 4, 18, 6),
            (11, 10, 1, 17, 3), (10, 11, 7, 19, 5),
            (13, 12, 0, 8, 4), (12, 13, 5, 10, 1),
            (14, 15, 6, 9, 2), (15, 14, 3, 11, 7),
            (16, 17, 1, 12, 0), (17, 16, 2, 14, 3),
            (19, 18, 4, 13, 5), (18, 19, 7, 15, 6),
        ]
    verts = [bm.verts.new((x * scale, y * scale, z * scale)) for x, y, z in coords]
    for face in faces:
        bm.faces.new([verts[idx] for idx in face])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
