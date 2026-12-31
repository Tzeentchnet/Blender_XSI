# SPDX-License-Identifier: GPL-3.0-or-later
"""Create Blender data from the Blender-independent scene description (`model.Scene`).

Both importers (dotXSI and native .scn/.emdl) produce a `model.Scene`; this module turns it into
objects, meshes, cameras, lights, materials, armatures and actions.

Coordinates: points convert as A p and transforms as A M A^-1 (see `convert.AxisConversion`). Cameras
and lights look down -Z in both applications, so their own frame gets an extra P on the right, and
their children a P^-1 on the left.

Skeletons: nodes chosen by `skeleton.plan` become bones of one armature per skeleton. A bone's rest
matrix is the node's rest frame (in armature space) rotated so that the bone's Y axis follows the node's
X axis (Softimage chains point down X): B = normalize(N @ R); `skeleton.Plan.pose_basis` gives the pose
channels for a node's local matrices. Objects parented to a bone undo the same rest offset in
matrix_parent_inverse, so their basis stays the node-local matrix.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
from typing import Callable

import bpy
import numpy as np
from mathutils import Matrix

from . import blender_anim, blender_mesh, convert, skeleton
from .blender_materials import MaterialBuilder
from .convert import AxisConversion
from .images import ImageResolver
from .model import AnimationCurve, NameIndex, Scene, SceneObject, Transform, nearest

Report = Callable[[set[str], str], None]
LIGHT_POWER = {"POINT": 1000.0, "SPOT": 2000.0, "SUN": 3.0, "AREA": 1000.0}
FIXED_KINDS = {"CAMERA", "LIGHT"}
TRANSFORM_PROPS = {"location", "rotation", "scale", "stack"}
MAX_SAMPLES = 50_000


@dataclass
class ImportOptions:
    import_materials: bool = True
    import_textures: bool = True
    search_textures: bool = True
    import_animation: bool = True
    import_shape_animation: bool = True
    use_collection: bool = True
    skeleton_mode: str = "AUTO"          # AUTO, ALL, NONE
    up_axis: str = "Y"
    global_scale: float = 1.0
    set_scene_frames: bool = True


def to_matrix(array: np.ndarray) -> Matrix:
    return Matrix(np.asarray(array, dtype=np.float64).tolist())


# Kept for backwards compatibility with earlier versions of this module.
def convert_point(point):
    x, y, z = point
    return (x, -z, y)


class SceneBuilder:
    def __init__(self, context, scene: Scene, options: ImportOptions, report: Report,
                 material_lookup: Callable[[str], bpy.types.Material] | None = None):
        self.context = context
        self.scene = scene
        self.options = options
        self.report = report
        self.conv = AxisConversion.from_up_axis(options.up_axis, options.global_scale)
        self.P = self.conv.rotation4
        self.P_inv = self.P.T
        self.objects: list[bpy.types.Object] = []
        self.made: dict[int, bpy.types.Object] = {}          # id(node) -> object carrying its data
        self.world: dict[int, np.ndarray] = {}               # id(node) -> Blender world (rest) matrix
        self.material_lookup = material_lookup
        self.materials: MaterialBuilder | None = None
        self.plan: skeleton.Plan | None = None
        self.armatures: dict[int, bpy.types.Object] = {}     # id(group) -> armature object
        self.armature_groups: dict[int, skeleton.Group] = {}  # armature object pointer -> group
        self.bone_names: dict[int, str] = {}                 # id(node) -> Blender bone name
        self.bone_children: list[tuple[bpy.types.Object, SceneObject, np.ndarray]] = []
        self.shape_key_names: dict[int, list[str | None]] = {}
        self.enveloped: set[int] = set()                     # id(node) of meshes placed by their armature

    # .................................................................. entry
    def build(self) -> list[bpy.types.Object]:
        context = self.context
        if context.object is not None and context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        self.collection = context.collection
        if self.options.use_collection:
            name = Path(self.scene.source_path).stem or self.scene.name
            self.collection = bpy.data.collections.new(name)
            context.collection.children.link(self.collection)
        for obj in context.selected_objects:
            obj.select_set(False)
        if self.options.import_materials and self.material_lookup is None:
            resolver = ImageResolver(self.scene.source_path, self.options.search_textures)
            self.materials = MaterialBuilder(self.scene, resolver, self.options.import_textures, self.report)
        self.scene.link_parents()
        self.plan = skeleton.plan(self.scene, self.options.skeleton_mode, self.conv)
        for root in self.scene.objects:
            self._create(root, None, np.eye(4))
        for group in self.plan.groups:
            self._build_armature(group)
        self._parent_to_bones()
        self._deformers()
        if self.options.import_animation:
            self._animate()
        for obj in self.objects:
            if not obj.hide_get():
                obj.select_set(True)
        if self.objects:
            context.view_layer.objects.active = self.objects[0]
        return self.objects

    # .................................................................. objects
    def _local(self, node: SceneObject, transform: Transform | None = None) -> np.ndarray:
        """Converted local matrix including camera / light frame fixes."""
        matrix = self.conv.transform(convert.local_matrix(transform or node.transform))
        parent = node.parent
        if parent is not None and parent.kind in FIXED_KINDS:
            matrix = self.P_inv @ matrix
        if node.kind in FIXED_KINDS:
            matrix = matrix @ self.P
        return matrix

    def _create(self, node: SceneObject, parent_obj: bpy.types.Object | None, parent_world: np.ndarray) -> None:
        plan = self.plan
        assert plan is not None
        group = plan.group_of.get(id(node))
        if group is not None:
            arm = self._armature_object(group, parent_obj, parent_world)
            bone_parent = plan.bone_parent.get(id(node))
            above = self.world[id(group)] if bone_parent is None else self.world[id(bone_parent)]
            self.world[id(node)] = above @ self.conv.transform(convert.local_matrix(node.transform))
            if node.mesh is not None or node.camera is not None or node.light is not None:
                # The bone's own geometry (bone display boxes, deformer meshes) rides on the bone.
                obj = self._make_object(node)
                if obj.type == "MESH" and not obj.data.uv_layers and not node.mesh.envelope_weights:
                    # Bone display geometry (3ds Max bone boxes, helper shapes): keep, but out of renders.
                    obj.display_type = "WIRE"
                    obj.hide_render = True
                    obj["softimage_bone_display"] = True
                basis = self.P.copy() if node.kind in FIXED_KINDS else np.eye(4)
                obj.matrix_basis = to_matrix(basis)
                self.bone_children.append((obj, node, basis))
                self.made[id(node)] = obj
            for child in node.children:
                if id(child) in plan.group_of:
                    self._create(child, arm, parent_world)
                else:
                    self._create_bone_child(child, node)
            return
        obj = self._make_object(node)
        self.made[id(node)] = obj
        if parent_obj is not None:
            obj.parent = parent_obj
        basis = self._place(node, obj, parent_world)
        world = parent_world @ basis
        self.world[id(node)] = world
        for child in node.children:
            self._create(child, obj, world)

    def _create_bone_child(self, node: SceneObject, bone_node: SceneObject) -> None:
        """A non-bone node below a bone: an object parented to that bone."""
        obj = self._make_object(node)
        self.made[id(node)] = obj
        parent_world = self.world[id(bone_node)]
        basis = self._place(node, obj, parent_world)
        self.bone_children.append((obj, bone_node, basis))
        world = parent_world @ basis
        self.world[id(node)] = world
        for child in node.children:
            self._create(child, obj, world)

    def _basis_matrix(self, node: SceneObject, parent_world: np.ndarray) -> np.ndarray:
        look = self._look_at(node)
        if look is not None:
            return np.linalg.inv(parent_world) @ look
        return self._local(node)

    def _place(self, node: SceneObject, obj: bpy.types.Object, parent_world: np.ndarray) -> np.ndarray:
        basis = self._basis_matrix(node, parent_world)
        self._apply_basis(obj, node, basis)
        return basis

    def _apply_basis(self, obj: bpy.types.Object, node: SceneObject, basis: np.ndarray) -> None:
        simple = self._channel_compatible(node)
        if simple:
            transform = node.transform
            obj.location = self.conv.points(np.array([transform.position]))[0]
            if transform.quaternion is not None:
                obj.rotation_mode = "QUATERNION"
                w, x, y, z = transform.quaternion
                vector = self.conv.directions(np.array([[x, y, z]]))[0]
                obj.rotation_quaternion = (w, *vector)
            else:
                obj.rotation_mode = self.conv.euler_order(transform.rotation_order)
                rotation = [0.0, 0.0, 0.0]
                for source_axis, angle in enumerate(transform.rotation):
                    axis, sign = self.conv.axis_map()[source_axis]
                    rotation[axis] = math.radians(angle) * sign
                obj.rotation_euler = rotation
            scale = [1.0, 1.0, 1.0]
            for source_axis, value in enumerate(transform.scale):
                scale[self.conv.axis_map()[source_axis][0]] = value
            obj.scale = scale
        else:
            obj.rotation_mode = "QUATERNION"
            obj.matrix_basis = to_matrix(basis)

    def _channel_compatible(self, node: SceneObject) -> bool:
        """Whether the node's transform maps component-wise to Blender loc / rot / scale."""
        if node.kind in FIXED_KINDS or self._look_at(node) is not None:
            return False
        if node.transform.stack or node.transform.matrix is not None:
            return False
        parent = node.parent
        return parent is None or parent.kind not in FIXED_KINDS

    def _look_at(self, node: SceneObject) -> np.ndarray | None:
        """Blender world matrix for cameras / lights given by position and interest."""
        settings = node.camera if node.camera is not None else node.light
        if settings is None or settings.position is None or settings.target is None:
            return None
        parent_world = self.world.get(id(node.parent), np.eye(4)) if node.parent else np.eye(4)
        position = parent_world @ np.append(self.conv.points(np.array([settings.position]))[0], 1.0)
        target = parent_world @ np.append(self.conv.points(np.array([settings.target]))[0], 1.0)
        direction = target[:3] - position[:3]
        if np.linalg.norm(direction) < 1e-9:
            direction = np.array([0.0, 0.0, -1.0])
        forward = direction / np.linalg.norm(direction)
        up = np.array([0.0, 0.0, 1.0])
        if abs(np.dot(forward, up)) > 0.999:
            up = np.array([0.0, 1.0, 0.0])
        right = np.cross(forward, up)
        right /= np.linalg.norm(right)
        true_up = np.cross(right, forward)
        rotation = np.column_stack((right, true_up, -forward))
        roll = getattr(settings, "roll", 0.0)
        if roll:
            rotation = rotation @ convert.euler_matrices(np.array([[0.0, 0.0, roll]]))[0]
        out = np.eye(4)
        out[:3, :3] = rotation
        out[:3, 3] = position[:3]
        return out

    def _make_object(self, node: SceneObject) -> bpy.types.Object:
        data = None
        if node.mesh is not None and node.kind in {"MESH", "BONE", "EMPTY", "MODEL"} and len(node.mesh.points):
            data = self._make_mesh(node)
        elif node.camera is not None:
            data = self._make_camera(node)
        elif node.light is not None:
            data = self._make_light(node)
        obj = bpy.data.objects.new(node.name, data)
        self.collection.objects.link(obj)
        self.objects.append(obj)
        if data is None:
            obj.empty_display_size = max(0.05, 0.5 * self.conv.scale)
            if node.kind == "BONE":
                obj.empty_display_type = "SINGLE_ARROW"
                obj.empty_display_size = (node.bone_length or 1.0) * self.conv.scale
        if node.mesh is not None and data is not None:
            mesh = node.mesh
            if mesh.envelope_weights:
                blender_mesh.add_vertex_groups(obj, mesh.envelope_weights)
            for cluster_name, (kind, indices) in mesh.clusters.items():
                if kind == "POINT":
                    blender_mesh.add_vertex_groups(
                        obj, {cluster_name: (indices, np.ones(len(indices)))}
                    )
            if mesh.shape_keys:
                self.shape_key_names[id(node)] = blender_mesh.add_shape_keys(obj, mesh, self.conv)
        if not node.visible:
            obj.hide_set(True)
        if not node.visible or not node.render_visible:
            obj.hide_render = True
        obj["softimage_template"] = node.source_template
        for key, value in node.properties.items():
            if key.startswith("_"):
                continue
            try:
                obj[key[:63]] = value
            except (TypeError, ValueError, OverflowError):
                obj[key[:63]] = str(value)
        return obj

    def _make_mesh(self, node: SceneObject) -> bpy.types.Mesh:
        source = node.mesh
        assert source is not None
        mesh, _kept = blender_mesh.build_mesh(node.name, source, self.conv, self.report)
        names = list(source.material_names)
        if not names and node.material:
            names = [node.material]
        if self.options.import_materials:
            for name in names:
                material = self._material(name)
                if material is not None:
                    mesh.materials.append(material)
        return mesh

    def _material(self, name: str):
        if self.material_lookup is not None:
            return self.material_lookup(name)
        if self.materials is not None:
            return self.materials.get(name)
        return None

    def _make_camera(self, node: SceneObject) -> bpy.types.Camera:
        settings = node.camera
        assert settings is not None
        camera = bpy.data.cameras.new(node.name)
        camera.type = settings.projection
        camera.clip_start = max(1e-6, settings.near * self.conv.scale)
        camera.clip_end = max(camera.clip_start, settings.far * self.conv.scale)
        if settings.projection == "ORTHO":
            camera.ortho_scale = settings.ortho_height * self.conv.scale
        elif settings.field_of_view:
            fov = math.radians(max(0.01, min(179.0, settings.field_of_view)))
            if settings.fov_type == "VERTICAL":
                camera.sensor_fit = "VERTICAL"
                camera.angle_y = fov
            else:
                camera.sensor_fit = "HORIZONTAL"
                camera.angle_x = fov
        if settings.aspect:
            camera["softimage_aspect"] = settings.aspect
        return camera

    def _make_light(self, node: SceneObject) -> bpy.types.Light:
        settings = node.light
        assert settings is not None
        light = bpy.data.lights.new(node.name, settings.kind)
        light.color = settings.color
        light.energy = LIGHT_POWER.get(settings.kind, 1000.0) * settings.intensity
        if hasattr(light, "use_shadow"):
            light.use_shadow = settings.shadows
        if settings.kind == "SPOT":
            light.spot_size = math.radians(max(1.0, min(180.0, settings.cone_angle)))
            if settings.cone_angle:
                light.spot_blend = max(0.0, min(1.0, settings.spread_angle / settings.cone_angle))
        return light

    # .................................................................. armatures
    def _armature_object(self, group: skeleton.Group, parent_obj, parent_world: np.ndarray) -> bpy.types.Object:
        arm = self.armatures.get(id(group))
        if arm is not None:
            return arm
        data = bpy.data.armatures.new(group.name)
        data.display_type = "STICK" if len(group.nodes) > 60 else "OCTAHEDRAL"
        arm = bpy.data.objects.new(group.name, data)
        self.collection.objects.link(arm)
        self.objects.append(arm)
        if parent_obj is not None:
            arm.parent = parent_obj
        arm.show_in_front = True
        self.armatures[id(group)] = arm
        self.armature_groups[arm.as_pointer()] = group
        self.world[id(group)] = parent_world
        return arm

    def _build_armature(self, group: skeleton.Group) -> None:
        plan = self.plan
        assert plan is not None
        arm = self.armatures.get(id(group))
        if arm is None:
            return
        view_layer = self.context.view_layer
        view_layer.objects.active = arm
        arm.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        edit_bones = arm.data.edit_bones
        for node in group.nodes:
            bone = edit_bones.new(node.name[:63])
            length = plan.length[id(node)]
            bone.head = (0.0, 0.0, 0.0)
            bone.tail = (0.0, length, 0.0)
            bone.matrix = to_matrix(plan.bone_rest[id(node)])
            bone.use_deform = True
            self.bone_names[id(node)] = bone.name
        for node in group.nodes:
            parent = plan.bone_parent.get(id(node))
            if parent is not None:
                edit_bones[self.bone_names[id(node)]].parent = edit_bones[self.bone_names[id(parent)]]
        bpy.ops.object.mode_set(mode="OBJECT")
        arm.select_set(False)
        for node in group.nodes:
            bone = arm.data.bones.get(self.bone_names[id(node)])
            if bone is not None and node.bone_role:
                bone["softimage_role"] = node.bone_role
            pose_bone = arm.pose.bones.get(self.bone_names[id(node)])
            if pose_bone is not None:
                pose_bone.rotation_mode = "QUATERNION"
                static = plan.static_basis.get(id(node))
                if static is not None:
                    loc, quat, scale = convert.decompose(static[None])
                    pose_bone.location = loc[0]
                    pose_bone.rotation_quaternion = quat[0]
                    pose_bone.scale = scale[0]

    def _parent_to_bones(self) -> None:
        plan = self.plan
        assert plan is not None
        for obj, bone_node, basis in self.bone_children:
            group = plan.group_of[id(bone_node)]
            arm = self.armatures[id(group)]
            obj.parent = arm
            obj.parent_type = "BONE"
            obj.parent_bone = self.bone_names[id(bone_node)]
            offset = np.eye(4)
            offset[1, 3] = -plan.length[id(bone_node)]
            obj.matrix_parent_inverse = to_matrix(offset @ np.linalg.inv(plan.pose_right[id(bone_node)]))

    def _deformers(self) -> None:
        """Armature modifiers for enveloped meshes whose deformers became bones."""
        if not self.armatures:
            return
        plan = self.plan
        assert plan is not None
        bones = NameIndex((node.name, node) for node in plan.all_nodes if id(node) in self.bone_names)
        for node in self.scene.walk():
            if node.mesh is None or not node.mesh.envelope_weights:
                continue
            obj = self.made.get(id(node))
            if obj is None or obj.type != "MESH":
                continue
            deformers = {}
            for name in node.mesh.envelope_weights:
                bone = node.mesh.envelope_nodes.get(name)
                if bone is None or id(bone) not in self.bone_names:
                    bone = nearest(bones.find_all(name), node)
                deformers[name] = bone
            groups = {id(plan.group_of[id(bone)]): plan.group_of[id(bone)]
                      for bone in deformers.values() if bone is not None}
            for group in groups.values():
                modifier = obj.modifiers.new("Softimage Envelope", "ARMATURE")
                modifier.object = self.armatures[id(group)]
            if len(groups) == 1:
                self._place_enveloped(node, obj, next(iter(groups.values())))
            elif groups:
                self.report({"WARNING"}, f"{node.name}: its envelope uses bones of {len(groups)} armatures; vertices "
                                         "that follow more than one of them may be slightly off.")
            # Vertex group names must match Blender bone names (which may have been shortened).
            renamed = [(obj.vertex_groups.get(name[:63]), bone) for name, bone in deformers.items()]
            renamed = [(group, bone) for group, bone in renamed if group is not None and bone is not None]
            for index, (group, _bone) in enumerate(renamed):
                group.name = f"softimage_{index}"      # out of the way: one model's bone may have another's old name
            for group, bone in renamed:
                group.name = self.bone_names[id(bone)]

    def _place_enveloped(self, node: SceneObject, obj: bpy.types.Object, group: skeleton.Group) -> None:
        """Softimage envelopes start from the mesh's own base pose and ignore its motion and that of its
        parents. Where that matters, hold the mesh still relative to the armature."""
        world = self.world[id(node)]
        if node.base_pose is not None:
            world = self.conv.transform(convert.local_matrix(node.base_pose))
        moved = not np.allclose(world, self.world[id(node)], atol=1e-5 * max(1.0, self.conv.scale))
        if not moved and obj.parent_type != "BONE" and not self._moves_apart(node, group.parent):
            return
        arm = self.armatures[id(group)]
        old_world, basis = self.world[id(node)], np.linalg.inv(self.world[id(group)]) @ world
        obj.parent = arm
        obj.parent_type = "OBJECT"
        obj.matrix_parent_inverse = Matrix.Identity(4)
        obj.matrix_basis = to_matrix(basis)
        self.enveloped.add(id(node))
        if moved:
            for child in obj.children:      # keep the objects below the mesh where they are
                child.matrix_parent_inverse = to_matrix(np.linalg.inv(world) @ old_world)

    @staticmethod
    def _moves_apart(node: SceneObject, other: SceneObject | None) -> bool:
        """Whether an animated transform lies between the two nodes."""
        def path(item: SceneObject | None) -> dict[int, SceneObject]:
            out = {}
            while item is not None:
                out[id(item)] = item
                item = item.parent
            return out

        first, second = path(node), path(other)
        return any(
            curve.prop in TRANSFORM_PROPS
            for key in first.keys() ^ second.keys()
            for curve in (first.get(key) or second[key]).animation
        )

    # .................................................................. animation
    def _animate(self) -> None:
        """One action per mixer clip, plus one for the curves that belong to no clip. The first one is
        assigned; the others are kept for later use."""
        scene = self.scene
        stem = Path(scene.source_path).stem or scene.name
        clips = [clip for clip in scene.actions if clip.curves]
        own_range = (scene.frame_start, scene.frame_end)
        loose = any(c.action == "" and c.prop is not None for node in scene.walk() for c in node.animation) \
            or any(node.mesh is not None and node.mesh.shape_keys and self._shape_driver(node) is None
                   for node in scene.walk())

        def clip_range(clip):
            return (own_range[0] if clip.start is None else clip.start,
                    own_range[1] if clip.end is None else clip.end)

        parts: list[tuple[str, set[str], tuple[float, float]]] = []
        if len(clips) == 1 and not (loose and self._clip_replaces_loose_curves()):
            parts.append((f"{stem}|{clips[0].name}", {"", clips[0].name}, clip_range(clips[0])))
        else:
            parts.extend((f"{stem}|{clip.name}", {clip.name}, clip_range(clip)) for clip in clips)
            if loose or not clips:
                parts.append((stem, {""}, own_range))
        made = []
        for number, (name, included, frames) in enumerate(parts):
            writer = blender_anim.ActionWriter(name, "ALL" if number == 0 else "FREE" if "" in included else "NONE")
            self._write_part(writer, included)
            action = writer.finish(*frames)
            if action is not None:
                action["softimage_clips"] = ", ".join(sorted(included - {""}))
                made.append(action)
        if len(made) > 1:
            self.report({"INFO"}, f"{stem}: imported {len(made)} actions; {made[0].name!r} is active.")
        if made and self.options.set_scene_frames:
            self._set_scene_frames()

    def _clip_replaces_loose_curves(self) -> bool:
        """Whether a clip and the scene's own curves animate the same channel."""
        for node in self.scene.walk():
            channels: dict[tuple, str] = {}
            for curve in node.animation:
                if curve.prop is not None:
                    key = (curve.prop, curve.op, curve.index)
                    if channels.setdefault(key, curve.action) != curve.action:
                        return True
        return False

    def _write_part(self, writer, included: set[str]) -> None:
        """Write the curves of the given clips ("" stands for the curves outside clips)."""
        plan = self.plan
        assert plan is not None
        for node in self.scene.walk():
            curves = [c for c in node.animation if c.prop is not None and len(c.frames) and c.action in included]
            if not curves:
                continue
            if id(node) in plan.group_of:
                continue    # bones are sampled per armature below
            obj = self.made.get(id(node))
            if obj is None:
                continue
            self._animate_object(writer, node, obj, curves)
        for group in plan.groups:
            self._animate_armature(writer, group, included)
        if self.options.import_shape_animation:
            for node in self.scene.walk():
                if node.mesh is not None and node.mesh.shape_keys and id(node) in self.made:
                    driver = self._shape_driver(node)
                    if (driver.action if driver is not None else "") in included:
                        self._animate_shapes(writer, node, self.made[id(node)])

    @staticmethod
    def _shape_driver(node: SceneObject) -> AnimationCurve | None:
        return next((c for c in node.animation if c.prop == "shape_animation"), None)

    def _set_scene_frames(self) -> None:
        scene, target = self.scene, self.context.scene
        target.frame_start = int(math.floor(scene.frame_start))
        target.frame_end = max(target.frame_start, int(math.ceil(scene.frame_end)))
        if scene.frame_rate > 0:
            fps = round(scene.frame_rate)
            target.render.fps = max(1, fps)
            target.render.fps_base = fps / scene.frame_rate if fps else 1.0

    def _animate_object(self, writer, node: SceneObject, obj, curves: list[AnimationCurve]) -> None:
        transform_curves = [c for c in curves if c.prop in TRANSFORM_PROPS]
        if transform_curves and id(node) not in self.enveloped:
            if self._channel_compatible(node) and node.transform.quaternion is None:
                for curve in transform_curves:
                    self._write_remapped(writer, obj, curve)
            else:
                self._write_sampled_object(writer, node, obj, transform_curves)
        for curve in curves:
            if curve.prop == "visibility":
                hidden = (np.asarray(curve.values) < 0.5).astype(np.float64)
                for path in ("hide_viewport", "hide_render"):
                    writer.add_curve(obj, path, 0, curve.frames, hidden, "CONSTANT", group=obj.name)

    def _write_remapped(self, writer, obj, curve: AnimationCurve) -> None:
        axis, factor = self.conv.channel(curve.prop, curve.index)
        if curve.prop == "rotation":
            factor *= math.pi / 180.0
            path = "rotation_euler"
        else:
            path = curve.prop
        values = np.asarray(curve.values) * factor
        left = right = None
        if curve.handles_left is not None and curve.handles_right is not None:
            left = np.column_stack((curve.handles_left[:, 0], curve.handles_left[:, 1] * factor))
            right = np.column_stack((curve.handles_right[:, 0], curve.handles_right[:, 1] * factor))
        writer.add_curve(obj, path, axis, curve.frames, values, curve.interpolation, left, right,
                         group=obj.name)

    def _sample_frames(self, curves: list[AnimationCurve]) -> np.ndarray:
        # Between keys, Blender interpolates the sampled matrices, which only follows straight-line motion.
        # Curved interpolation and Euler rotations need a sample on every frame.
        curved = any(
            "CONSTANT" not in c.interpolation.upper()
            and (c.prop in {"rotation", "stack"} or c.handles_left is not None
                 or c.interpolation.upper() in {"CUBIC", "HERMITE", "BEZIER"})
            for c in curves
        )
        return self._frames(curves, curved)

    @staticmethod
    def _frames(curves: list[AnimationCurve], every: bool) -> np.ndarray:
        """The frames that have a key, with `every` also all whole frames between the first and the last key."""
        frames = np.unique(np.concatenate([np.asarray(c.frames, dtype=np.float64) for c in curves]))
        if every and len(frames) > 1:
            first, last = math.floor(frames[0]), math.ceil(frames[-1])
            step = max(1, math.ceil((last - first) / MAX_SAMPLES))
            frames = np.unique(np.concatenate((frames, np.arange(first, last + 1, step, dtype=np.float64))))
        return frames

    def _sample_local(self, node: SceneObject, curves: list[AnimationCurve], frames: np.ndarray) -> np.ndarray:
        """Node-local Softimage matrices (F, 4, 4) at the given frames."""
        transform = node.transform
        count = len(frames)
        if transform.stack:
            animated = {(c.op, c.index): c.evaluate(frames) for c in curves if c.prop == "stack"}
            return convert.stack_matrices(transform.stack, count, animated)
        if transform.matrix is not None:
            return np.tile(convert.local_matrix(transform), (count, 1, 1))
        channels = {
            "location": np.tile(np.asarray(transform.position, dtype=np.float64), (count, 1)),
            "rotation": np.tile(np.asarray(transform.rotation, dtype=np.float64), (count, 1)),
            "scale": np.tile(np.asarray(transform.scale, dtype=np.float64), (count, 1)),
        }
        rotation_animated = False
        for curve in curves:
            if curve.prop in channels and 0 <= curve.index < 3:
                channels[curve.prop][:, curve.index] = curve.evaluate(frames)
                rotation_animated |= curve.prop == "rotation"
        if transform.quaternion is not None and not rotation_animated:
            rotation = np.broadcast_to(convert.quaternion_matrices(np.asarray(transform.quaternion)[None]),
                                       (count, 3, 3))
        else:
            rotation = convert.euler_matrices(channels["rotation"], transform.rotation_order)
        return convert.compose(channels["location"], rotation, channels["scale"])

    def _write_sampled_object(self, writer, node: SceneObject, obj, curves) -> None:
        frames = self._sample_frames(curves)
        local = self.conv.transform(self._sample_local(node, curves, frames))
        parent = node.parent
        if parent is not None and parent.kind in FIXED_KINDS:
            local = self.P_inv @ local
        if node.kind in FIXED_KINDS:
            local = local @ self.P
        obj.rotation_mode = "QUATERNION"
        locations, quaternions, scales = convert.decompose(local)
        mode = "CONSTANT" if all("CONSTANT" in c.interpolation.upper() for c in curves) else "LINEAR"
        for index in range(3):
            writer.add_curve(obj, "location", index, frames, locations[:, index], mode, group=obj.name)
            writer.add_curve(obj, "scale", index, frames, scales[:, index], mode, group=obj.name)
        for index in range(4):
            writer.add_curve(obj, "rotation_quaternion", index, frames, quaternions[:, index], mode,
                             group=obj.name)

    def _animate_armature(self, writer, group: skeleton.Group, included: set[str]) -> None:
        plan = self.plan
        assert plan is not None
        arm = self.armatures.get(id(group))
        if arm is None:
            return
        animated = [
            (node, [c for c in node.animation
                    if c.prop in TRANSFORM_PROPS and len(c.frames) and c.action in included])
            for node in group.nodes
        ]
        animated = [(node, curves) for node, curves in animated if curves]
        if not animated:
            return
        frames = self._sample_frames([c for _, curves in animated for c in curves])
        mode = "CONSTANT" if all(
            "CONSTANT" in c.interpolation.upper() for _, curves in animated for c in curves
        ) else "LINEAR"
        for node, curves in animated:
            local = self.conv.transform(self._sample_local(node, curves, frames))
            basis = plan.pose_basis(node, local)
            locations, quaternions, scales = convert.decompose(basis)
            name = self.bone_names[id(node)]
            prefix = f'pose.bones["{bpy.utils.escape_identifier(name)}"]'
            for index in range(3):
                if not blender_anim.drop_constant_identity(locations[:, index], 0.0, 1e-5 * self.conv.scale):
                    writer.add_curve(arm, f"{prefix}.location", index, frames, locations[:, index], mode,
                                     group=name)
                if not blender_anim.drop_constant_identity(scales[:, index], 1.0):
                    writer.add_curve(arm, f"{prefix}.scale", index, frames, scales[:, index], mode,
                                     group=name)
            identity = (1.0, 0.0, 0.0, 0.0)
            if not all(blender_anim.drop_constant_identity(quaternions[:, i], identity[i]) for i in range(4)):
                for index in range(4):
                    writer.add_curve(arm, f"{prefix}.rotation_quaternion", index, frames,
                                     quaternions[:, index], mode, group=name)

    def _animate_shapes(self, writer, node: SceneObject, obj) -> None:
        mesh = node.mesh
        names = self.shape_key_names.get(id(node)) or []
        key = obj.data.shape_keys
        if key is None or not names:
            return
        driver = self._shape_driver(node)
        constant = "CONSTANT" in mesh.shape_interpolation
        if driver is not None:
            frames = self._frames([driver], every=True)
            values = driver.evaluate(frames)
            numbers = []
            for shape in mesh.shape_keys:
                digits = "".join(ch for ch in shape.name if ch.isdigit())
                numbers.append(float(digits) if digits else None)
        else:
            order = [s.frame for s in mesh.shape_keys]
            frames = np.asarray([f if f is not None else i for i, f in enumerate(order)], dtype=np.float64)
            values = np.arange(len(frames), dtype=np.float64)
            numbers = list(values)
        for number, name in zip(numbers, names):
            if name is None or number is None:
                continue
            weights = np.clip(1.0 - np.abs(values - number), 0.0, 1.0)
            if constant:
                weights = (weights > 0.5).astype(np.float64)
            used = weights > 0.0
            if not used.any():
                continue
            # A key on either side brings the shape in from 0 and back, however far the curve jumps.
            near = used.copy()
            near[:-1] |= used[1:]
            near[1:] |= used[:-1]
            path = f'key_blocks["{bpy.utils.escape_identifier(name)}"].value'
            writer.add_curve(key, path, 0, frames[near], weights[near], "CONSTANT" if constant else "LINEAR")


def build(context, scene: Scene, *, report: Report, options: ImportOptions | None = None,
          material_lookup=None, **legacy) -> list[bpy.types.Object]:
    """Build Blender data for a parsed scene. Keyword arguments of earlier versions
    (import_materials=..., use_collection=...) are accepted and mapped onto ImportOptions."""
    options = options or ImportOptions()
    for key, value in legacy.items():
        if hasattr(options, key):
            setattr(options, key, value)
    return SceneBuilder(context, scene, options, report, material_lookup).build()
