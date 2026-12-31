# Conversion to Blender

## Coordinates and units

Softimage is right-handed, Y up; Blender is right-handed, Z up. The conversion is the similarity
`A = s * P`, where `P` is a +90° rotation about X (`(x, y, z) -> (x, -z, y)`) and `s` the import scale
(option *Scale*, default 1). With *Source Up Axis = Z*, `P` is the identity.

* Points and directions: `p' = A p` (directions without `s`).
* Transforms: `M' = A M A^-1`. Because every transform is conjugated, nested transforms stay local to their
  parents and no conversion root object is needed.
* Because `P` is a signed axis permutation, the conjugated transform can be written component-wise:
  location `(x, -z, y) * s`, scale `(sx, sz, sy)`, and Euler rotation `(rx, -rz, ry)` in Blender order
  `XZY` for a Softimage `XYZ` order (each axis letter is mapped through `P`). Objects therefore keep
  editable Euler channels and their F-curves (including Bézier handles) are copied channel by channel.
* Cameras and lights look down their local -Z axis in both applications. Their own frame gets an extra
  `P` on the right (`M' = A M A^-1 P`) and their children a `P^-1` on the left. Such objects and objects
  with quaternion transforms are animated by sampling matrices (see below).
* SI_Camera / SI_Light with position + interest are placed with a look-at matrix in the parent's space.
* Transform stacks (`XSI_Polymatricks`) and plain matrices are sampled as matrices as well.

MAX2XSI exports (366 of the 429 dotXSI files) wrap the scene in `MAXSceneRoot` with a -90° X rotation
that turns 3ds Max's Z-up data into Y-up, so the default conversion gives upright characters. Their
`SI_CoordinateSystem` nevertheless declares Z up (`1,0,1,0,5,2`); the declaration is recorded but not
applied (see [unknowns.md](unknowns.md)).

## Objects

| Softimage | Blender |
| --- | --- |
| Model, null, effector without geometry | Empty (plain axes; single arrow for chain nodes when not in an armature) |
| Polygon mesh | Mesh object; materials per polygon cluster; UV maps; colour attributes; custom normals |
| Camera | Camera (perspective / orthographic, horizontal or vertical FOV, clipping) |
| Light | Point / Sun (infinite) / Spot (cone, spread → blend); energy from intensity. In native scenes before Softimage 2011, colour and intensity are not decoded and get default values |
| Chain root / joint / effector, deformer, biped node | Bone (see below) |
| Custom parameter sets, expressions, unapplied operators, import notes | [Custom properties](#custom-properties) |

Invisible objects (`SI_Visibility 0`, native view visibility off) are hidden; render visibility off sets
`hide_render`.

## Skeletons and armatures

With *Skeletons = Armatures* (default), `skeleton.plan` chooses bones:

1. **Seeds**: IK chain parts (`SI_IK_*`, native `root` / `bone` / `eff`), envelope deformers, and nodes named
   like 3ds Max Biped / Valve skeletons (`Bip01...`, `ValveBiped...`). Model containers are never seeds.
2. **Promotion**: a node with a seed above and a seed below becomes a bone too, so bone chains are
   contiguous (e.g. `LLegRoot` between `Bip01_Pelvis` and `Bip01_L_Thigh`).
3. **Grouping**: bones sharing the same non-bone parent form one armature object, parented to that
   node's object (or the scene root).

Geometry:

* Armature space is the parent node's frame. A bone's rest matrix `N0` is its base pose, which files store
  in **world space**, or, without one, its stored transform below its parent's rest matrix.
* Softimage chains point down local X, Blender bones down local Y, so the bone's rest frame `B` is the
  rotation closest to `N0 R` with `R = Rz(-90°)`. A Blender bone cannot store the scale or mirroring of its
  node; the difference `K = N0^-1 B` is kept and used in the pose.
* Length, which only affects how a bone is drawn: the joint length when given; otherwise the largest
  projection of a child's offset onto the node's X axis; for the last joint of an IK chain, the distance to
  the chain's effector. Game exports list deformers without a hierarchy, but each still points at the next
  joint, so the nearest joint exactly on the X axis gives the length. Where nothing can be measured, it is the
  distance to the nearest joint, at most half the length of the bone before it or a tenth of the skeleton.
  Chain roots, effectors and nodes at the same place as the joint below them are drawn small.
* Blender derives a bone's direction from its two ends, stored as 32-bit floats, so no bone is shorter than
  1/500 of the skeleton's largest coordinate: a shorter one could lose its direction and turn everything
  below it.
* Armatures are drawn in front of the meshes, those with more than 60 bones as sticks and the others as octahedra.
* Meshes, cameras or lights carried by a bone node become objects parented to that bone; bone display
  meshes without UVs or weights are shown as wireframe and hidden from renders. Other nodes below a bone
  are objects parented to the bone with `matrix_parent_inverse = T(0, -length, 0) K^-1`, which cancels
  Blender's tail offset and the axis swap, so their basis stays their Softimage local transform.

Pose: for a bone with parent bone `p`, the pose basis is

```
basis(t) = B^-1 · N0_p · L(t) · K          (root bones: B^-1 · L(t) · K)
```

where `L(t)` is the node's converted local matrix at time `t`. The bone's frame is then `N(t) K` for the
node's matrix `N(t)`, and Blender's skinning matrix `N(t) K B^-1 = N(t) N0^-1` is Softimage's, also for
scaled and mirrored nodes. When the stored transforms differ from the base pose, the armature is posed.
See [testing.md](testing.md) for the checks.

Enveloped meshes get vertex groups named after their deformers and an Armature modifier. Softimage skins the mesh from
where it stood when the envelope was made and ignores its present transform, its F-curves and the motion of its
parents. Where that makes a difference, the mesh is placed at its base pose and parented to the armature object; its
own transform curves are then left out. If the deformers belong to several armatures, the mesh gets one modifier for
each and a warning: Blender applies them one after the other, so vertices that follow bones of more than one armature
may be slightly off.

Blender's weights lie between 0 and 1. Softimage allows single weights below 0 % or above 100 %; those are
limited, with an import note on the object in native scenes.

With *Skeletons = Empties*, every node stays an object and weights are kept as vertex groups.

## Animation

Each mixer clip becomes one layered action (`<file>|<clip>`), with one slot per animated datablock: objects,
armatures and shape-key blocks. The first one is assigned; the others are kept with a fake user, to be
assigned in the Action editor. Curves outside clips go into the action `<file>`, or into that of the only
clip if they drive other channels. The custom property `softimage_clips` names the clip. Keyframes are
inserted with `keyframe_points.add` + `foreach_set`.

* **Component-compatible objects**: each Softimage curve becomes one F-curve after the axis remap
  (values and handle values multiplied by the remap sign, scale and degrees → radians). CUBIC / HERMITE
  keys keep their Bézier handles (FREE handles); LINEAR and CONSTANT map to the same interpolation.
* **Bones and other objects**: sampled. Frames are the union of all key frames; when any curve has
  tangents or turns the node, every integer frame in the range is added (interpolating Euler angles is not
  the same as interpolating the resulting rotations). Local matrices are built for all frames at once,
  converted, combined with the rest matrices and decomposed into location / quaternion / scale
  (quaternion signs kept continuous). Channels that never leave their identity value are not written.
* **Visibility** curves key `hide_viewport` and `hide_render` (constant). Those of nodes that became bones are left
  out.
* **Shape animation** keys shape-key values (see [dotxsi.md](dotxsi.md)).
* Native curves: key times in seconds are multiplied by the detected frame rate; handles likewise.

With *Set Frame Range*, and if the file has animation, the scene frame range and rate come from `SI_Scene` (dotXSI)
or from the key range and detected rate (native). Non-integer rates (29.97) use `fps = 30, fps_base = 30 / 29.97`.

## Materials and textures

dotXSI materials: see [dotxsi.md](dotxsi.md). Native materials are converted by `native_materials`, depending on the
version that saved the scene:

* **XSI 3.x**: Principled BSDF materials with the diffuse / specular colours of their Phong or Material__N shader, the
  first image on the base colour and a UV Map node set to the texture's projection. XSI 1.x models give colours only.
* **XSI 4.0 – Softimage 2010**: the shaders are not decoded. Polygons get plain materials with the right names.
* **Softimage 2011 and later**: the surface shader of the render tree (Phong, Blinn, Lambert, Architectural,
  Arnold/Softimage Standard, Standard Surface → Principled BSDF; Constant, Incandescent → Emission) with its values and
  an image connected directly to its main colour. Other nodes are listed in `si_import_notes`.

Image lookup (`images.ImageResolver`), in order:

1. the stored path (with `[Project Path]` substituted);
2. **re-rooting**: every trailing part of the stored path (`materialsrc/Models/Alyx/alyxboot.tga`,
   `Models/Alyx/alyxboot.tga`, ...) below the scene folder, its Softimage project, and each ancestor folder (up to six
   levels) with its `Pictures` and `Source` folders — this finds `U:\hl2\hl2\materialsrc\...` inside the archive;
3. the same with other image extensions (`.tga` → `.png`, `.psd`, ...);
4. with *Search for Missing Images*, a file-name index of the nearest ancestor that contains a content
   folder (`materialsrc`, `Pictures`, `textures`, ...), ranked by how many trailing folder names match. The
   index never starts at a drive, the user's home folder or anything above it, and stops after 200,000
   folder entries, nearest folders first; a warning about a missing image says so when that happened.

Softimage `.pic` images, which Blender cannot open, are decoded by `pic_image` (uncompressed and both
run-length forms, 8 or 16 bits per channel) and packed into the `.blend` file. The custom property
`softimage_source_file` keeps their path.

Images that the importer loads are set to *Channel Packed* alpha. Game textures often keep a mask in the alpha
channel, and Blender's default (*Straight*) shows black wherever that mask is 0.

Missing or unreadable images are created as placeholder images that point at the stored path, so they can be
relinked in Blender.

## Custom properties

What has no counterpart in Blender is kept in custom properties:

| On | Property | Contents |
| --- | --- | --- |
| Objects | `softimage_template` | The template the object came from (`SI_Model`, ...), or `native:<kind>` |
| | `softimage_import_notes` | What was changed or left out |
| | `softimage_unapplied_operators`, `softimage_expressions` | Native scenes: operators without effect in Blender, expressions as text |
| | `softimage_kind`, `softimage_model` | Native scenes: the kind of an object without a counterpart (such as `crvlist`); a model |
| | `softimage_global_material`, `softimage_material_propagation` | `SI_GlobalMaterial` |
| | `softimage_ik_chain`, `softimage_light_type`, `softimage_instance_of`, `softimage_shape_animation_curve` | Values of `SI_IK_Root`, `SI_Light`, `SI_Instance` and the name of the shape curve |
| | `softimage_bone_display` | Marks a mesh that only shows a bone |
| | `<set>.<parameter>` | Custom parameter sets |
| Bones | `softimage_role` | `IK_ROOT`, `IK_JOINT`, `IK_EFFECTOR` or `DEFORMER` |
| Actions | `softimage_clips` | The mixer clip |
| Cameras | `softimage_aspect` | Aspect ratio |
| Materials (dotXSI) | `softimage_shader`, `softimage_texture`, `softimage_ambient`, `softimage_specular_power` | Shader, image path and values without a Principled BSDF input |
| | `softimage_import_notes`, `softimage_missing_definition` | What was left out; the name of a material the file does not define |
| Materials (native) | `si_shader`, `si_library`, `si_import_notes` | Shader, material library, what was left out |
| Images | `softimage_source_file` | The `.pic` file an image was decoded from |

A node that becomes a bone has no object, so its other properties, such as expressions, are only kept when it carries
a mesh, camera or light, or with *Skeletons = Empties*.
