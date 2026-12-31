# Unknowns and things to investigate

Each item names what is known, what is not, and a sample to start from (paths relative to the HL2
archive root, `hl2/hl2`). Items are ordered roughly by expected value for the HL2 corpus.

## Native scenes (XSI 3.x)

### Animation

1. **Action sources and mixer clips.** `TLShell/Sources` holds Action sources (`handpose01`) with item
   names like `Bip01_L_Finger4.kine.local.sclx`, but no key data was found next to the names, and the
   per-item index pairs (`01 <cnum> e0 02`) are not understood. Clips in `TLShell/Clips` and mixer tracks
   are not imported, so scenes whose animation lives only in the mixer import without it.
   Start: `models/Alyx_XSI/Scenes/A_gesture16.scn` (Sources object 347).
2. **F-curve header.** The u32 "curve type" before the key count takes the values 3, 2, 61, 31, 6; its
   meaning (extrapolation? bit flags?) and the bytes between the `UC1010` chunk and the default value are
   not decoded. Curves without the ±DBL_MAX clamp pair (27 in a 1-in-25 sample) use a fallback search.
3. **Curves on other parameters.** Only local position / rotation / scale curves on kinematic states are
   connected. Curves on camera and light parameters, visibility, shape weights, custom parameters and
   global kinematics are not.
4. **Expressions** (class `12723eb2`) are stored as text on the objects. Simple ones (`X = 0.0`,
   `A.kine.local.roty = B.kine.local.rotz * k`) could become drivers.
5. **Constraints and IK.** Every kinematic state references objects of classes `a2c21f92-96e3-11d3-b8a0-
   00a0c92469be` and `90994bb1-d357-11d2-8b80-00a024ee586f` (probably constraint / chain solver links).
   IK is not solved: if a chain is driven only by an animated effector, its bones stay at their stored pose.
   `Samurai.scn` (see [refsources.md](refsources.md)) moves its skinned nulls with pose constraints, so they
   follow its rig in Softimage but not in Blender. The `audit-fixes` branch has a first reader for them (classes
   `d42bbf71-3c47-11d2-8b42-00a024ee586f` and `e432f6e1-8f4a-11d0-be4d-00a024ee478d`).
6. **Frame rate and range.** The rate is inferred from key times; the scene's PlayControl settings were not
   located in the container. Of 359 sampled scenes with animation, 85 fit 30 fps, 38 fit 29.97, 50 fit both and 129
   have keys between whole frames, so that no rate fits. 65 scenes get 59.94, 60 or 120 fps, probably a multiple of
   the real rate: they play at the right speed, but their frame numbers are not Softimage's.
7. **Undecoded F-curves**: 216, all in `models/Effects/Scenes/teleporttrail_Alyx.scn`.

### Geometry

8. **Blob sections before the node table**: runs starting `21 07 10 00 00 <nedges+1> ...` (bit-packed
   vertex/edge flags?) and `(cnum, f32)` pairs with value 10.0 (creases or hard-edge marks?).
9. **Polygon list header**: the k values after `<nnodes> <npolys>` (e.g. `8, 0, 3630, 2049, 63, 12, 2`).
10. **Edge table**: `(polygon cnum, side byte)` runs separated by `af 00`; not needed for polygons but
    likely holds hard edges. 5% of decoded meshes do not reproduce the stored edge count (reported as
    "not checked"); check whether those are non-manifold or have isolated edges.
    Start: run `tools`-style survey (see [testing.md](testing.md)) and list meshes with `edges_ok is None`.
11. **Normals, vertex colours and hard edges** of native meshes are not decoded (Blender computes normals).
12. **Live operator stacks.** Meshes stored as generator + operators (`movecomponentop` x hundreds on
    ValveBiped bone display cubes, `deletecompop`, `extrudecompaxisop`...) are rebuilt from the generator
    only. Operator `b11c01fa-e464-11d5-81b4-00a0c9ac19a9` (229 occurrences in a 1-in-20 sample) and
    `752fcb3d-43a2-434b-aa4d-ccfa626b0f05` (76) are unidentified.
13. **Cluster shapes.** `ShapeWeights` (class `76332571`, on Alyx's body) and `clustershapecombiner`
    operators (facial shapes) are not decoded.
14. **Implicit objects** (`cube`, `sphere` kinds used as display shapes), NURBS curves (`crvlist`, 1,732 in
    a 1-in-20 sample), lattices and texture supports import as empties.

### UVs

15. **UV sets of XSI 4.0 and 5.0.** A third of the meshes in 4.0 scenes and all meshes in 5.0 scenes come without their
    UVs, and 4 % of those in 3.x scenes; the importer does not say so. The projection objects are found (class
    `6630d811`), but their values and indices are not stored in the known layouts.
    Start: `models/Editor/Scenes/axis_helper_thick_reference.scn` (5.0, one projection, 312 nodes),
    `models/props_docks/Scenes/dock_broken01a_256_lod1.scn` (4.0) and
    `models/props_wasteland/Scenes/wood_fence02a_reference.scn` (3.5).

### Materials and lights

16. **Materials of XSI 4.0 - Softimage 2010** come without colours and images, only with their names and polygons.
    This affects the 1,495 scenes of 4.0 and later in the archive. In 4.0, the materials stand in `TLShell/Sources`,
    but there is no `Sources_GUIDS` stream next to it. From 4.2 on, the libraries are read, but without
    `TLShell/Shader Definitions` the shaders are not identified; a built-in table of the common ones may be enough.
    Start: `models/props_docks/Scenes/dock_broken01a_256_lod1.scn` (4.0), `Samurai.scn` (4.2), `Player.scn` (5.0),
    whose materials are known from `skeleton.xsi` and `player.xsi`.
17. **Light colour and intensity** are only decoded from `Softimage.soft_light` shaders (Softimage 2011 and later). The
    lights of older scenes refer to a shader of class `7e5bfb91-455d-11d1-864b-00a0c91412d9`, whose values are not read.
18. **Phong parameters** beyond ambient / diffuse / specular: parameter objects `65020830`, `6512d740`,
    `652fdfd0`, `653da080`, `072c1742` (probably reflectivity, transparency, refraction, shininess...).
19. **Texture layering**: `ambient_blend` / `diffuse_blend` objects (class `3a3bd020`) with 14 colour
    children each; how they mix textures is unknown. Only the first image of a material is connected.
20. **Object-level materials**: the material of polygons outside every cluster comes from the largest
    cluster; the object's own material link (if any) was not found.
21. **Projection definitions**: each UV property has children `e6f26e87` and `c27897e0` (`_Def`), probably
    the projection type and transform. Not needed for stored UVs.

### Envelopes

22. **Weight map header**: the number after the deformer count and the point-sized block of zeros have no
    known meaning.
23. Of the 757 envelope operators in the test scenes, 14 give no skinning: 5 meshes were edited after they were
    skinned, so the weights are for another number of points (a warning names them); 5 belong to meshes that are not
    decoded; 4 deform curves. The only scene with an envelope saved by a version after 4.2 is `Player.scn` (XSI 5.0,
    see [refsources.md](refsources.md)); the 5.0 scenes in the archive have none. Its weights are not decoded, and a
    warning says so. `player.xsi` holds the same character with its weights, so the two can be compared.
24. **Envelopes over several armatures.** Bones without a common bone parent form several armatures. Blender
    applies one modifier after the other, which is only right for vertices that follow one armature. 4 of the 743
    skinned test meshes have two; the visible case is `Lowidle_to_idle.scn`, where 35 of the crossbow's 2,242
    vertices are off by up to 3.6 units.
25. **Center operators with a scaling orientation** are not applied (see [native-format.md](native-format.md));
    the only sample is `Proto_1.scn`.

### Container

26. `.scntoc` files (37 in the archive) are XML tables of contents (model references, external files);
    referenced models are not loaded. Referenced/external models (`.emdl` references) are not followed.
27. Scenes with only a legacy `Contents` stream (very old saves) import hierarchy and transforms only.
    The HL2 `.emdl` models use this legacy embedded-definition stream: in the 10 models, 457 of 1,568
    objects have unidentified kinds and 50 polygon meshes have no recognized geometry blob, so they import
    as empties. Start: `models/Humans/Female/Models/Female_Rig/ValveBiped.emdl`.

## dotXSI

28. **SI_CoordinateSystem**: MAX2XSI files declare `1,0,1,0,5,2` (Z up, Y out) but store Y-up data under a
    -90° X `MAXSceneRoot`. The declaration is ignored; files without that root but with a Z-up
    declaration may need *Source Up Axis = Z*. No such file is in the corpus.
29. **SI_Texture2D**: the projection matrix (16 values) and the UV swap are ignored; non-UV mapping types are
    approximated with UVs; blending types 2 and 3 (both seen) are treated the same.
30. **SI_Light type 3 orientation**: interpreted as Euler XYZ degrees of the light frame (light looking down
    local -Z). All 195 corpus lights are XSI's default infinite light; verify against Softimage.
31. **SI_IK_Joint** values beyond the length (resolution `2D` / `DEFAULT`, preferred angles, joint limits)
    and **SI_IK_Root** chain lists are kept but not turned into IK constraints.
32. **XSI_Mixer** values (`0,1,0,0,0,0`) and the third **XSI_Action** value are not interpreted.
33. **SI_Cluster** has no element-type field in 3.0; the type is guessed from the name (Point / Polygon /
    Edge), and only point clusters become vertex groups.
34. **dotXSI 6.0** was tested with 14 files from the Maya exporter, **1.x** with one file. No 5.0 file was
    available, nor 6.0 files with mixer clips, several UV sets or shape animation.
35. **Binary dotXSI**: only text compressed with zlib is read, and no real `bin` file was available to test
    with. Any such file would help.
36. **XSI_Extrapolation** (repeat or hold beyond a curve's keys) is reported as unsupported. No sample contains it,
    not even `mot_repeat.xsi`, despite its name.
37. **SI_Fog** and other scene effects are skipped.
38. **Instances** (`SI_Instance`) become empties that name their original; no sample contains one.
39. **Curves on cameras, lights, materials and custom parameters** are skipped with a warning.
40. `models/props_borealis/iceberg01a.XSI` is an empty file (0 bytes).
