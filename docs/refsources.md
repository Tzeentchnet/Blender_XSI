# Reference Test Data Sources

This document catalogs the external Softimage `.xsi` (dotXSI), `.scn` (native scene), and `.pic` (Softimage image) sample assets used to audit, benchmark, and regression-test `io_scene_softimage` against Blender 5.2 LTS.

> [!NOTE]
> Third-party sample files listed below are owned and licensed by their respective upstream projects and are **not** vendored into this repository (downloaded temporarily outside git for testing). The repository also includes the small synthetic fixture [`tests/fixtures/basic.xsi`](../tests/fixtures/basic.xsi) for offline unit and integration tests.

---

## In-Repo Test Fixture

| File | Header | Features Covered | Link |
| :--- | :--- | :--- | :--- |
| `basic.xsi` | `xsi 0360txt 0032` | Synthetic mesh (`SI_Mesh`), hierarchy transforms, `SI_MaterialLibrary`, animation tracks | [`tests/fixtures/basic.xsi`](../tests/fixtures/basic.xsi) |

---

## dotXSI 1.01

| File | Header | Size | Features Tested | Source Links |
| :--- | :--- | ---: | :--- | :--- |
| `forckt01.xsi` | `xsi 0101txt 0032` | 14,949 B | Legacy dotXSI `1.01` text parsing, `SI_Frame`, `SI_Mesh`, polygon winding & material tokens | [GitHub](https://github.com/BlackDragonN001/FERemastered/blob/master/FE_RM_Source/Weapons/forckt01.xsi) · [Raw](https://raw.githubusercontent.com/BlackDragonN001/FERemastered/master/FE_RM_Source/Weapons/forckt01.xsi) |

---

## dotXSI 3.00 & 3.50

| File | Header | Size | Features Tested | Source Links |
| :--- | :--- | ---: | :--- | :--- |
| `Temp05a-Landscape.xsi` | `xsi 0300txt 0032` | 75,324 B | `0300` multi-mesh terrain scene, hierarchy & camera/light framing | [GitHub](https://github.com/glepore70/pronom-research/blob/master/sample_files/x/xsi/Temp05a-Landscape.xsi) · [Raw](https://raw.githubusercontent.com/glepore70/pronom-research/master/sample_files/x/xsi/Temp05a-Landscape.xsi) |
| `Temp08b-3D_Printing.xsi` | `xsi 0300txt 0032` | 103,532 B | `0300` multi-object scene hierarchy and transforms | [GitHub](https://github.com/glepore70/pronom-research/blob/master/sample_files/x/xsi/Temp08b-3D_Printing.xsi) · [Raw](https://raw.githubusercontent.com/glepore70/pronom-research/master/sample_files/x/xsi/Temp08b-3D_Printing.xsi) |
| `flaghangingpack1.xsi` | `xsi 0350txt 0032` | 255,253 B | `0350` multi-mesh scene, NURBS/mesh groups, materials | [GitHub](https://github.com/glepore70/pronom-research/blob/master/sample_files/x/xsi/flaghangingpack1.xsi) · [Raw](https://raw.githubusercontent.com/glepore70/pronom-research/master/sample_files/x/xsi/flaghangingpack1.xsi) |
| `m_Drill_XSI.xsi` | `xsi 0300txt 0032` | 1,877,987 B | Dense `0300` hard-surface asset, normals, UVs, material clusters | [GitHub](https://github.com/glepore70/pronom-research/blob/master/sample_files/x/xsi/m_Drill_XSI.xsi) · [Raw](https://raw.githubusercontent.com/glepore70/pronom-research/master/sample_files/x/xsi/m_Drill_XSI.xsi) |
| `test2.xsi` | `xsi 0300txt 0032` | 75,346 B | `0300` geometry & transforms | [GitHub](https://github.com/glepore70/pronom-research/blob/master/sample_files/x/xsi/test2.xsi) · [Raw](https://raw.githubusercontent.com/glepore70/pronom-research/master/sample_files/x/xsi/test2.xsi) |
| `jinyi.xsi` | `xsi 0300txt 0032` | 16,703 B | Unicode/CRLF edge cases, `OGL13Texture` material params, `SI_Mesh` | [GitHub](https://github.com/SketchUp/testup-2/blob/main/tests/SketchUp%20Ruby%20API/TC_Sketchup_Model/jinyi.xsi) · [Raw](https://raw.githubusercontent.com/SketchUp/testup-2/main/tests/SketchUp%20Ruby%20API/TC_Sketchup_Model/jinyi.xsi) |
| `mt1.xsi` | `xsi 0300txt 0032` | 106,586 B | Game turret hierarchy, animated parts, missing external textures | [GitHub](https://github.com/spring/modelbase/blob/master/MidKnight/Missiletower/mt1.xsi) · [Raw](https://raw.githubusercontent.com/spring/modelbase/master/MidKnight/Missiletower/mt1.xsi) |

---

## dotXSI 3.60 & Softimage `.pic`

| File | Header | Size | Features Tested | Source Links |
| :--- | :--- | ---: | :--- | :--- |
| `Train.xsi` | `xsi 0360txt 0032` | 2,084,382 B | Large multi-part XSIGame vehicle scene & materials | [GitHub](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/XSIGame/Data/Models/Train.xsi) · [Raw](https://raw.githubusercontent.com/Acewell/Softimage-2015-SDK/main/examples/workgroup/Addons/XSIGame/Data/Models/Train.xsi) |
| `bridge.xsi` | `xsi 0360txt 0032` | 751,896 B | Environment architecture, UV wrapping, polygon groups | [GitHub](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/XSIGame/Data/Models/bridge.xsi) · [Raw](https://raw.githubusercontent.com/Acewell/Softimage-2015-SDK/main/examples/workgroup/Addons/XSIGame/Data/Models/bridge.xsi) |
| `icebergs.xsi` | `xsi 0360txt 0032` | 240,092 B | Multi-mesh level geometry & lighting | [GitHub](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/XSIGame/Data/Models/icebergs.xsi) · [Raw](https://raw.githubusercontent.com/Acewell/Softimage-2015-SDK/main/examples/workgroup/Addons/XSIGame/Data/Models/icebergs.xsi) |
| `player.xsi` | `xsi 0360txt 0032` | 4,645,254 B | Skinned character mesh, envelopes, base pose, `.pic` texture link (`EnemyAO.pic`) | [GitHub](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/XSIGame/Data/Models/player.xsi) · [Raw](https://raw.githubusercontent.com/Acewell/Softimage-2015-SDK/main/examples/workgroup/Addons/XSIGame/Data/Models/player.xsi) |
| `powerup.xsi` | `xsi 0360txt 0032` | 207,492 B | Game prop geometry, materials, UVs | [GitHub](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/XSIGame/Data/Models/powerup.xsi) · [Raw](https://raw.githubusercontent.com/Acewell/Softimage-2015-SDK/main/examples/workgroup/Addons/XSIGame/Data/Models/powerup.xsi) |
| `skeleton.xsi` | `xsi 0360txt 0032` | 1,311,026 B | Skinned Samurai character (`XSI_BasePose`, `SI_EnvelopeList`, 26 deformers, reference ground-truth for `Samurai.scn`) | [GitHub](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/XSIGame/Data/Models/skeleton.xsi) · [Raw](https://raw.githubusercontent.com/Acewell/Softimage-2015-SDK/main/examples/workgroup/Addons/XSIGame/Data/Models/skeleton.xsi) |
| `windmill.xsi` | `xsi 0360txt 0032` | 216,818 B | Animated architectural prop & materials | [GitHub](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/XSIGame/Data/Models/windmill.xsi) · [Raw](https://raw.githubusercontent.com/Acewell/Softimage-2015-SDK/main/examples/workgroup/Addons/XSIGame/Data/Models/windmill.xsi) |
| `windmill2.xsi` | `xsi 0360txt 0032` | 66,770 B | Animated variant prop | [GitHub](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/XSIGame/Data/Models/windmill2.xsi) · [Raw](https://raw.githubusercontent.com/Acewell/Softimage-2015-SDK/main/examples/workgroup/Addons/XSIGame/Data/Models/windmill2.xsi) |
| `EnemyAO.pic` | Softimage `PICT` | 238,936 B | Real-world RLE-compressed Softimage `.pic` RGBA texture decoding | [GitHub](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/XSIGame/Data/Textures/EnemyAO.pic) · [Raw](https://raw.githubusercontent.com/Acewell/Softimage-2015-SDK/main/examples/workgroup/Addons/XSIGame/Data/Textures/EnemyAO.pic) |
| `acid_low.xsi` | `xsi 0360txt 0032` | 63,416 B | Low-poly xNormal organic mesh, vertex normals & UVs | [GitHub](https://github.com/loonaticx/xNormal_App/blob/main/examples/acid/acid_low.xsi) · [Raw](https://raw.githubusercontent.com/loonaticx/xNormal_App/main/examples/acid/acid_low.xsi) |
| `bonetest.xsi` | `xsi 0360txt 0032` | 13,408 B | Skeleton bone hierarchy, bind pose, and envelope weights | [GitHub](https://github.com/Teivaz/nebula2/blob/master/nebula2/code/contrib/nxsi/work/meshes/examples/bonetest.xsi) · [Raw](https://raw.githubusercontent.com/Teivaz/nebula2/master/nebula2/code/contrib/nxsi/work/meshes/examples/bonetest.xsi) |

---

## dotXSI 6.00 (PlayStation Mobile `ModelConverter` Suite)

| File | Header | Size | Features Tested | Source Links |
| :--- | :--- | ---: | :--- | :--- |
| `bone_basic.xsi` | `xsi 0600txt 0032` | 24,458 B | Crosswalk `XSI_Mesh`, `XSI_BasePose`, single-chain armature & envelope | [GitHub](https://github.com/nekoharuyuki/PSM/blob/master/SCE/PSM/tools/ModelConverter/testdata/basic/bone_basic.xsi) · [Raw](https://raw.githubusercontent.com/nekoharuyuki/PSM/master/SCE/PSM/tools/ModelConverter/testdata/basic/bone_basic.xsi) |
| `bone_pivot.xsi` | `xsi 0600txt 0032` | 27,397 B | Transform pivots / neutral poses & armature hierarchy | [GitHub](https://github.com/nekoharuyuki/PSM/blob/master/SCE/PSM/tools/ModelConverter/testdata/basic/bone_pivot.xsi) · [Raw](https://raw.githubusercontent.com/nekoharuyuki/PSM/master/SCE/PSM/tools/ModelConverter/testdata/basic/bone_pivot.xsi) |
| `bone_skeleton.xsi` | `xsi 0600txt 0032` | 37,661 B | Multi-branching bone skeleton & visual bone axis alignment | [GitHub](https://github.com/nekoharuyuki/PSM/blob/master/SCE/PSM/tools/ModelConverter/testdata/basic/bone_skeleton.xsi) · [Raw](https://raw.githubusercontent.com/nekoharuyuki/PSM/master/SCE/PSM/tools/ModelConverter/testdata/basic/bone_skeleton.xsi) |
| `bone_visibility.xsi` | `xsi 0600txt 0032` | 159,966 B | Animated visibility FCurves on rigged meshes | [GitHub](https://github.com/nekoharuyuki/PSM/blob/master/SCE/PSM/tools/ModelConverter/testdata/basic/bone_visibility.xsi) · [Raw](https://raw.githubusercontent.com/nekoharuyuki/PSM/master/SCE/PSM/tools/ModelConverter/testdata/basic/bone_visibility.xsi) |
| `mat_blinn1.xsi` | `xsi 0600txt 0032` | 80,744 B | `XSI_Material` Blinn shader parameters & colors | [GitHub](https://github.com/nekoharuyuki/PSM/blob/master/SCE/PSM/tools/ModelConverter/testdata/basic/mat_blinn1.xsi) · [Raw](https://raw.githubusercontent.com/nekoharuyuki/PSM/master/SCE/PSM/tools/ModelConverter/testdata/basic/mat_blinn1.xsi) |
| `mat_lambert1.xsi` | `xsi 0600txt 0032` | 77,921 B | `XSI_Material` Lambert shader parameters & diffuse values | [GitHub](https://github.com/nekoharuyuki/PSM/blob/master/SCE/PSM/tools/ModelConverter/testdata/basic/mat_lambert1.xsi) · [Raw](https://raw.githubusercontent.com/nekoharuyuki/PSM/master/SCE/PSM/tools/ModelConverter/testdata/basic/mat_lambert1.xsi) |
| `mat_phong1.xsi` | `xsi 0600txt 0032` | 80,804 B | `XSI_Material` Phong shader parameters & specular color/shininess | [GitHub](https://github.com/nekoharuyuki/PSM/blob/master/SCE/PSM/tools/ModelConverter/testdata/basic/mat_phong1.xsi) · [Raw](https://raw.githubusercontent.com/nekoharuyuki/PSM/master/SCE/PSM/tools/ModelConverter/testdata/basic/mat_phong1.xsi) |
| `mat_polygrp.xsi` | `xsi 0600txt 0032` | 92,821 B | Multi-material polygon groups (`XSI_PolygonList`) on single mesh | [GitHub](https://github.com/nekoharuyuki/PSM/blob/master/SCE/PSM/tools/ModelConverter/testdata/basic/mat_polygrp.xsi) · [Raw](https://raw.githubusercontent.com/nekoharuyuki/PSM/master/SCE/PSM/tools/ModelConverter/testdata/basic/mat_polygrp.xsi) |
| `mot_hold.xsi` | `xsi 0600txt 0032` | 147,464 B | Action mixer clips with constant/hold extrapolation | [GitHub](https://github.com/nekoharuyuki/PSM/blob/master/SCE/PSM/tools/ModelConverter/testdata/basic/mot_hold.xsi) · [Raw](https://raw.githubusercontent.com/nekoharuyuki/PSM/master/SCE/PSM/tools/ModelConverter/testdata/basic/mot_hold.xsi) |
| `mot_repeat.xsi` | `xsi 0600txt 0032` | 147,470 B | Action mixer clips with repeat/cycle extrapolation & `CYCLES` modifier | [GitHub](https://github.com/nekoharuyuki/PSM/blob/master/SCE/PSM/tools/ModelConverter/testdata/basic/mot_repeat.xsi) · [Raw](https://raw.githubusercontent.com/nekoharuyuki/PSM/master/SCE/PSM/tools/ModelConverter/testdata/basic/mot_repeat.xsi) |
| `poly_skin.xsi` | `xsi 0600txt 0032` | 30,989 B | `XSI_Envelope` vertex weight binding in dotXSI 6.0 | [GitHub](https://github.com/nekoharuyuki/PSM/blob/master/SCE/PSM/tools/ModelConverter/testdata/basic/poly_skin.xsi) · [Raw](https://raw.githubusercontent.com/nekoharuyuki/PSM/master/SCE/PSM/tools/ModelConverter/testdata/basic/poly_skin.xsi) |
| `poly_tex.xsi` | `xsi 0600txt 0032` | 161,117 B | UV coordinates (`TEX_COORD_UV`), missing texture fallback, textured shader | [GitHub](https://github.com/nekoharuyuki/PSM/blob/master/SCE/PSM/tools/ModelConverter/testdata/basic/poly_tex.xsi) · [Raw](https://raw.githubusercontent.com/nekoharuyuki/PSM/master/SCE/PSM/tools/ModelConverter/testdata/basic/poly_tex.xsi) |
| `tex_scroll1.xsi` | `xsi 0600txt 0032` | 13,814 B | UV offset/repeat (`Texture2D` transforms & animated UV scroll) | [GitHub](https://github.com/nekoharuyuki/PSM/blob/master/SCE/PSM/tools/ModelConverter/testdata/basic/tex_scroll1.xsi) · [Raw](https://raw.githubusercontent.com/nekoharuyuki/PSM/master/SCE/PSM/tools/ModelConverter/testdata/basic/tex_scroll1.xsi) |
| `vcol_paint1.xsi` | `xsi 0600txt 0032` | 48,916 B | Vertex colors (`COLOR` / `FLOAT4` attribute list & Blender Color Attribute wiring) | [GitHub](https://github.com/nekoharuyuki/PSM/blob/master/SCE/PSM/tools/ModelConverter/testdata/basic/vcol_paint1.xsi) · [Raw](https://raw.githubusercontent.com/nekoharuyuki/PSM/master/SCE/PSM/tools/ModelConverter/testdata/basic/vcol_paint1.xsi) |

---

## Native Softimage `.scn` (OLE Compound File Binary)

| File | Header | Size | Features Tested | Source Links |
| :--- | :--- | ---: | :--- | :--- |
| `BBoxGenerator.scn` | Native CFB `.scn` | 236,544 B | Live primitives, ICE/generator stacks, standard materials | [GitHub](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/CustomICENodes/Data/Project/Scenes/BBoxGenerator.scn) · [Raw](https://raw.githubusercontent.com/Acewell/Softimage-2015-SDK/main/examples/workgroup/Addons/CustomICENodes/Data/Project/Scenes/BBoxGenerator.scn) |
| `CustomGoalDeformer.scn` | Native CFB `.scn` | 302,080 B | Native skeleton chains (`root`, `bone`, `eff`), `FCURVE` (`UC1010`/`UC3010`) animation, `KINE_NEUTRAL` | [GitHub](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/CustomICENodes/Data/Project/Scenes/CustomGoalDeformer.scn) · [Raw](https://raw.githubusercontent.com/Acewell/Softimage-2015-SDK/main/examples/workgroup/Addons/CustomICENodes/Data/Project/Scenes/CustomGoalDeformer.scn) |
| `GridWalker.scn` | Native CFB `.scn` | 239,104 B | Live grid generator & ICE evaluation stack | [GitHub](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/CustomICENodes/Data/Project/Scenes/GridWalker.scn) · [Raw](https://raw.githubusercontent.com/Acewell/Softimage-2015-SDK/main/examples/workgroup/Addons/CustomICENodes/Data/Project/Scenes/GridWalker.scn) |
| `Samurai.scn` | Native CFB `.scn` | 4,153,344 B | Older `.scn` frozen mesh (`_read_legacy_polymsh`), legacy Phong/Lambert/Image shaders, multi-model hierarchy, `envelopop`, `StaticKineState`, `Envelope_Weights`, and `PoseConstraint` | [GitHub](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/XSIGame/Data/Project/Scenes/Samurai.scn) · [Raw](https://raw.githubusercontent.com/Acewell/Softimage-2015-SDK/main/examples/workgroup/Addons/XSIGame/Data/Project/Scenes/Samurai.scn) |
| `SimpleHWShader.scn` | Native CFB `.scn` | 295,424 B | Hardware shader materials & frozen geometry | [GitHub](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/RealtimeShaders/Data/Project/Scenes/SimpleHWShader.scn) · [Raw](https://raw.githubusercontent.com/Acewell/Softimage-2015-SDK/main/examples/workgroup/Addons/RealtimeShaders/Data/Project/Scenes/SimpleHWShader.scn) |
| `SimpleShader_CGFX.scn` | Native CFB `.scn` | 354,304 B | CgFX shader definitions, texture fallback, frozen mesh | [GitHub](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/RealtimeShaders/Data/Project/Scenes/SimpleShader_CGFX.scn) · [Raw](https://raw.githubusercontent.com/Acewell/Softimage-2015-SDK/main/examples/workgroup/Addons/RealtimeShaders/Data/Project/Scenes/SimpleShader_CGFX.scn) |
