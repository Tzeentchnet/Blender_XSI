# Testing and validation

## Unit tests (no Blender needed)

```sh
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

| File | Covers |
| --- | --- |
| `tests/test_dotxsi.py` | Original fixture: hierarchy, mesh attributes, envelopes, cameras, lights, error messages |
| `tests/test_dotxsi_templates.py` | 3.0 production templates: `SI_Material` + `SI_Texture2D`, `kine.local` channels, CUBIC tangents, mixer actions, `SI_Angle`, indexed shapes, shape animation, dropped invalid polygons, clusters, custom parameter sets, infinite lights, parser edge cases |
| `tests/test_dotxsi_versions.py` | The other generations: 1.x frames, 3.5 unnamed blocks, 3.6 game exports (numbered curve targets, world-space base poses, repeated names, several lights), 6.0 Crosswalk (named attribute lists, transform stacks, cameras), texture roles, UV set names, compressed bodies |
| `tests/test_conversion.py` | Euler / quaternion / matrix math, component remap = matrix conjugation, transform stacks, name lookup, skeleton planning, bone lengths, image re-rooting, search and its limits, primitives |
| `tests/test_native_legacy.py` | XSI 3.x geometry layout (incl. non-minimal compact numbers), F-curve objects, frame-rate detection, envelope runs, bind matrices — on synthetic bytes |
| `tests/test_native_scn.py` | Whole synthetic scenes: container, references between models, envelopes, center operators, damaged files |
| `tests/test_pic_image.py` | `.pic` decoding |
| `tests/test_package.py` | Manifest, entry points, version numbers |

No Softimage file may be put in the repository, so `tests/native_files.py` builds small native scenes byte by byte.

## Tests in Blender

```sh
blender --background --factory-startup --python-exit-code 1 --python tests/test_blender_integration.py
```

They import through the operator and check the evaluated scene: options, several files with a damaged one among
them, skinning (native, across models, posed, two characters with the same bone names), one action per clip,
shape animation, `.pic` textures and lights. The unit test command above skips them. They pass in Blender 5.2.2 and
5.3.0.

`.github/workflows/ci.yml` runs the unit tests and builds the extension on Linux and Windows, without Blender.

## Corpus

Development used the Half-Life 2 source archive: 6,500 `.scn`, 429 non-empty `.xsi`, 10 `.emdl` (see
[README.md](README.md) for the versions).

### Parsing without Blender (`tools/survey.py`)

| Measure | Before | After |
| --- | --- | --- |
| dotXSI files parsed | 428 / 430 | 429 / 429 non-empty (one file is 0 bytes) |
| dotXSI parse time, whole corpus | 451 s | 37 s |
| dotXSI F-curves attached to a transform channel | 0 (channel names not recognized) | 96,042 |
| Native objects of unknown kind (`--step 20`) | 29,133 of ~30,000 | 89 of 31,341 |
| Native frozen meshes decoded (`--step 20`) | 1 | 3,729 of 3,733 |

"Before" is the first version of the native reader, measured on a slightly different 1-in-20 sample.

UV sets, in the 813 scenes of every 8th file. "Lost" are meshes with stored UV values of which none was decoded;
the importer does not report them.

| Newest version | Meshes with projections | Lost |
| --- | ---: | ---: |
| 3.01 | 645 | 28 (4 %) |
| 3.5 | 1,594 | 79 (5 %) |
| 3.51 | 1,011 | 23 (2 %) |
| 4.0 | 691 | 235 (34 %) |
| 5.0 | 3 | 3 (the same in all 14 scenes of the archive) |

### Importing in Blender (`tools/blender_batch.py`)

All 429 dotXSI files:

| Result | Value |
| --- | --- |
| Files imported / failed / crashed | 429 / 0 / 0 |
| Total time (parse + Blender data) | 62 s, slowest 6.3 s (`female_02.XSI`, 46 per-frame shape caches) |
| Armatures / bones | 281 / 15,279 |
| Files with animation | 354 |
| Images referenced / missing | 182 / 0 |
| Warnings about the data | 2 polygon lists with missing points (Advisor); 177 files with an animated Biped but no skinning data for its mesh; 188 files with references to undefined materials |

Native scenes, every 8th file (813 files) and the 10 `.emdl` models: see the table at the end of this document.
All 39 samples of [refsources.md](refsources.md) that hold scenes import as well.

### World-matrix verification (`tools/verify_animation.py`)

For each node and frame, the Blender world matrix (object `matrix_world`, or for bones
`armature.matrix_world @ pose_bone.matrix @ K^-1`, see [conversion.md](conversion.md)) is compared with
`A · Π L_i(t) · A^-1` computed directly from the parsed file. Enveloped meshes are left out, because Softimage
ignores their own transform.

| File (frames 0, 10, 20) | Node/frame pairs | Worst position error | Worst rotation error |
| --- | ---: | ---: | ---: |
| `models/Alyx_XSI/dotXSI/MaxAnims/Walk.xsi` | 213 | 3.5e-5 | 3.5e-6 |
| `models/Humans/Female/dotXSI/female_01.XSI` | 330 | 1.4e-5 | 3.3e-6 |
| `models/Barney_XSI/dotXSI/MaxAnims/Run_turn90_right.xsi` | 207 | 9.9e-5 | 2.0e-6 |
| `player.xsi` (sample) | 168 | 3.1e-6 | 2.2e-6 |
| `skeleton.xsi` (sample) | 78 | 9.6e-7 | 7.3e-7 |
| `bone_skeleton.xsi`, `bone_pivot.xsi` (samples, transform stacks) | 48 | 1.0e-6 | 1.5e-7 |

(Units are scene units; the characters are ~70 units tall, so errors are float32 rounding.)

### Vertex verification

Matrices do not show whether a mesh is skinned correctly, so two scripts calculated the world position of every
vertex from the file (for skinned meshes with the formula in [native-format.md](native-format.md)) and compared it with
the evaluated mesh in Blender. "Wrong" means that a vertex is off by more than rounding.

| Meshes | Version 0.3.0 | Version 0.4.0 |
| --- | --- | --- |
| dotXSI: 1,756 meshes in 289 files (archive and samples), static pose | 23 wrong, 31 not imported | all correct |
| Native: 743 skinned meshes in 433 files, stored pose | 302 wrong | 1 wrong |

The remaining one is `Crossbow` in `Lowidle_to_idle.scn` (35 of 2,242 vertices, see
[unknowns.md](unknowns.md)). `Samurai.scn` and `skeleton.xsi` hold the same character in both formats: weights
agree to 3.3e-8 and points to 6e-7.

### Damaged files

The readers were given 7,500 randomly cut or changed copies of real files. Each was read or rejected with an
error message; none hung. A smaller version of this test is in `tests/test_native_scn.py`.

### Visual checks

Rendered with Workbench from background Blender: `female_01.XSI` (textured, upright, shape animation
posing the mesh at frame 25), `Advisor.XSI` (armature + 22 envelope deformers), and the native
`models/Alyx_XSI/Scenes/A_gesture16.scn` (XSI 3.5): geometry, all textures (face/hair via sample-cluster
UV ordering, body via a renamed clip), 53-deformer skinning from bind matrices, and the gesture animation
at 29.97 fps.

## Native batch results

Every 8th native scene (813 files, XSI 3.0 – 3.51) and the 10 `.emdl` models, imported in Blender with default
options:

| Result | Value |
| --- | --- |
| Files imported / failed / crashed | 823 / 0 / 0 |
| Total time | 327 s, slowest 6.5 s |
| Objects | 9,791 meshes, 31,624 empties, 954 cameras, 761 lights |
| Armatures / bones | 562 / 37,116 |
| Skinned meshes (Armature modifier from decoded envelopes) | 742, plus one in `Samurai.scn` |
| Files with animation | 344 |
| Images referenced / missing | 1,311 / 42 (the missing files, e.g. `materialsrc\Models\fassassin\foot.TGA`, are not in the archive) |

Remaining warnings: 382 files have no decodable materials (among them nearly all files of XSI 4.0); 73 files have meshes
with more than Blender's 8 UV maps (the extra projections are skipped, the merged map is kept); 5 envelopes
belong to an earlier version of their mesh; 216 F-curves could not be decoded, all in `teleporttrail_Alyx.scn`;
14 files, among them the `.emdl` models, contain legacy object streams (91 streams, 40 of them with no decodable
objects); 54 meshes were not decoded, 50 of them in the `.emdl` models (see [unknowns.md](unknowns.md)).

The first run took 727 s, with one scene at 168 s: the UV reader tested every byte after each of ~13,500
candidate value blocks. Searching only for the encodings of the node count brought the 23 slowest scenes
from 444 s to 42.5 s (worst 3.9 s) with identical UVs.
