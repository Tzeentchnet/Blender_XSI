# Softimage Importer (`io_scene_softimage`) Roadmap

## 1. Armature Reconstruction & Skinning (`.xsi`)
- [x] Reconstruct Blender `Armature` objects from `SI_IK_Root` / `SI_IK_Joint` / `SI_IK_Effector` and enveloped bone hierarchies
- [x] Apply `XSI_BasePose` / rest-pose transforms to armature edit bones and bind skinned meshes with `Armature` modifiers
- [x] Retarget bone transform F-curves onto `pose.bones[...]` channels when imported as an armature

## 2. Full Animation Support
- [x] Import all `XSI_Action` clips inside `XSI_Mixer` as separate Blender `Action` datablocks (keeping additional clips via fake user)
- [x] Evaluate `CUBIC` / `HERMITE` F-curve tangents and map to smooth `BEZIER` keyframes in Blender
- [x] Support visibility F-curves (`NODEVIS` / `VISIBILITY`) mapped to `hide_viewport` and `hide_render`
- [x] Evaluate `XSI_Polymatricks` pivot transforms (`rotatePivot`, `scalePivot`) and F-curve extrapolation modes (`HOLD`, `CYCLE`, `OSCILLATE`)

## 3. Built-in Softimage `.pic` Texture Decoder
- [x] Implement pure-Python Softimage `.pic` decoder (`pic_image.py`) supporting uncompressed, pure RLE, and mixed RLE 8-bit/16-bit RGBA streams
- [x] Integrate `.pic` loading into both dotXSI (`blender_scene.py`) and native `.scn` (`native_materials.py`) importers with packed `bpy.data.images`

## 4. Richer dotXSI Material Wiring
- [x] Extract `uv_map` (`tspace_id` / `tspace_id1`), `normal_image`, and `specular_image` from `XSI_Material` shader graphs
- [x] Wire `ShaderNodeUVMap`, `ShaderNodeNormalMap` (`Non-Color`), and specular map inputs on `Principled BSDF`

## 5. Native `.scn` / `.emdl` Enhancements
- [x] Implement remaining fallback live primitives (`torus`, `tetrahedron`, `octahedron`, `dodecahedron`) in `native_import.py`
- [x] Reverse-engineer older Softimage frozen mesh layouts (e.g., `Samurai.scn` `polymsh1`)
- [x] Add fallback shader ProgID / parameter heuristics for `.scn` files lacking `TLShell/Shader Definitions`
- [x] Import native `.scn` skeleton chains (`root`, `bone`, `eff`) and `FCURVE` animation tracks
- [x] Import native `.scn` envelope skinning (`envelopop`, `StaticKineState`, `Envelope_Weights`) and `PoseConstraint` rig driving

## 6. Blender 5.2 UX & Drag-and-Drop
- [x] Register `bpy.types.FileHandler` (`SOFTIMAGE_FH_import`) for `.xsi`, `.scn`, and `.emdl` drag-and-drop into the 3D Viewport / Outliner

## 7. Automated Testing, CI & Release Hygiene
- [x] Add unit tests for `.pic` decoding, richer dotXSI material fields, multi-`XSI_Action` clips, and `NODEVIS` curves
- [x] Add Blender headless integration test suite (`tests/test_blender_integration.py`, auto-skipped when `bpy` is absent)
- [x] Add GitHub Actions CI workflow (`.github/workflows/ci.yml`) running unit tests, `compileall`, and extension build
- [ ] Merge `audit-fixes` branch and tag next release (`0.2.0`)

## 8. Binary dotXSI (`bin`) Reader
- [x] Research and implement binary dotXSI zlib/chunked decoding (`xsi ...bin ...`, supporting raw, size-prefixed, and `CBINFilter`-chunked streams)
