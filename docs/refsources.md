# Public sample files

The Half-Life 2 archive only contains dotXSI 3.0 and native scenes of XSI 3.01 to 5.0 (few after 4.0). These public
files were used to test the other versions. They belong to their projects and are **not** part of this repository. The
contents listed are what the importer reads from them.

## dotXSI 1.x

| File | Header | Contents | Source |
| --- | --- | --- | --- |
| `forckt01.xsi` | `0101txt` | `Frame` / `Mesh` templates, UVs, material with texture, camera | [FERemastered](https://github.com/BlackDragonN001/FERemastered/blob/master/FE_RM_Source/Weapons/forckt01.xsi) |

## dotXSI 3.0 and 3.5

| File | Header | Contents | Source |
| --- | --- | --- | --- |
| `Temp05a-Landscape.xsi` | `0300txt` | One mesh, 23 materials | [pronom-research](https://github.com/glepore70/pronom-research/blob/master/sample_files/x/xsi/Temp05a-Landscape.xsi) |
| `Temp08b-3D_Printing.xsi` | `0300txt` | 22 meshes | [pronom-research](https://github.com/glepore70/pronom-research/blob/master/sample_files/x/xsi/Temp08b-3D_Printing.xsi) |
| `m_Drill_XSI.xsi` | `0300txt` | One dense mesh with a texture | [pronom-research](https://github.com/glepore70/pronom-research/blob/master/sample_files/x/xsi/m_Drill_XSI.xsi) |
| `test2.xsi` | `0300txt` | One mesh, 23 materials | [pronom-research](https://github.com/glepore70/pronom-research/blob/master/sample_files/x/xsi/test2.xsi) |
| `flaghangingpack1.xsi` | `0350txt` | Two meshes; the material's connections stand in a block without a name | [pronom-research](https://github.com/glepore70/pronom-research/blob/master/sample_files/x/xsi/flaghangingpack1.xsi) |
| `jinyi.xsi` | `0300txt` | One mesh, written by SketchUp | [testup-2](https://github.com/SketchUp/testup-2/blob/main/tests/SketchUp%20Ruby%20API/TC_Sketchup_Model/jinyi.xsi) |
| `mt1.xsi` | `0300txt` | Several meshes, lights and a camera in one model, written by Blender; lights with a position only | [modelbase](https://github.com/spring/modelbase/blob/master/MidKnight/Missiletower/mt1.xsi) |

## dotXSI 3.6 and `.pic`

| File | Header | Contents | Source |
| --- | --- | --- | --- |
| `player.xsi` | `0360txt` | Skinned character with 55 deformers, world-space base poses, clips `Walk` and `Idle`, real-time shader chain with colour, normal and specular images | [Softimage 2015 SDK](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/XSIGame/Data/Models/player.xsi) |
| `skeleton.xsi` | `0360txt` | The character of `Samurai.scn` with 25 deformers, clips `walk` and `fire` | [Softimage 2015 SDK](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/XSIGame/Data/Models/skeleton.xsi) |
| `Train.xsi` | `0360txt` | One large mesh with 3 UV sets | [Softimage 2015 SDK](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/XSIGame/Data/Models/Train.xsi) |
| `bridge.xsi` | `0360txt` | 6 meshes, two of them with 2 UV sets; the material uses the second | [Softimage 2015 SDK](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/XSIGame/Data/Models/bridge.xsi) |
| `icebergs.xsi` | `0360txt` | Two meshes, one material with two images | [Softimage 2015 SDK](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/XSIGame/Data/Models/icebergs.xsi) |
| `powerup.xsi` | `0360txt` | One mesh, light and camera | [Softimage 2015 SDK](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/XSIGame/Data/Models/powerup.xsi) |
| `windmill.xsi`, `windmill2.xsi` | `0360txt` | Animated rotation, textures | [Softimage 2015 SDK](https://github.com/Acewell/Softimage-2015-SDK/tree/main/examples/workgroup/Addons/XSIGame/Data/Models) |
| `acid_low.xsi` | `0360txt` | One mesh with normals and UVs | [xNormal_App](https://github.com/loonaticx/xNormal_App/blob/main/examples/acid/acid_low.xsi) |
| `bonetest.xsi` | `0360txt` | IK chain with base poses, envelope and animation | [nebula2](https://github.com/Teivaz/nebula2/blob/master/nebula2/code/contrib/nxsi/work/meshes/examples/bonetest.xsi) |
| `EnemyAO.pic` | `PICT` | Run-length encoded `.pic` image, the texture of `skeleton.xsi` | [Softimage 2015 SDK](https://github.com/Acewell/Softimage-2015-SDK/blob/main/examples/workgroup/Addons/XSIGame/Data/Textures/EnemyAO.pic) |

## dotXSI 6.0 (Maya exporter)

All from the PlayStation Mobile SDK's converter tests:
[ModelConverter/testdata/basic](https://github.com/nekoharuyuki/PSM/tree/master/SCE/PSM/tools/ModelConverter/testdata/basic).

| File | Contents |
| --- | --- |
| `bone_basic.xsi` | Hierarchy with animated rotations |
| `bone_pivot.xsi`, `bone_skeleton.xsi` | Transform stacks (pivots, joint orientation), with F-curves on their steps |
| `bone_visibility.xsi` | Animated visibility |
| `poly_skin.xsi` | Envelope with base poses and transform stacks |
| `mat_blinn1.xsi`, `mat_lambert1.xsi`, `mat_phong1.xsi` | Shader parameters |
| `mat_polygrp.xsi` | Five materials on one mesh |
| `mot_hold.xsi`, `mot_repeat.xsi` | Animated location; the files do not say that the motion holds or repeats |
| `poly_tex.xsi`, `tex_scroll1.xsi` | Textures; the scrolling of the second is not in the file |
| `vcol_paint1.xsi` | Vertex colours |

## Native scenes

All from the [Softimage 2015 SDK](https://github.com/Acewell/Softimage-2015-SDK/tree/main/examples/workgroup/Addons)
examples.

| File | Contents |
| --- | --- |
| `XSIGame/Data/Project/Scenes/Samurai.scn` | Saved by XSI 4.2: frozen skinned mesh, skeleton in another model, IK chains, 42 F-curves; the deformers follow the rig by pose constraints |
| `XSIGame/Data/Project/Scenes/Player.scn` | Saved by XSI 5.0: the character of `player.xsi`, two rigs, lights and a camera; its skinning and UVs are not decoded |
| `CustomICENodes/Data/Project/Scenes/CustomGoalDeformer.scn` | Saved by Softimage 8.0: live primitive, 3 F-curves |
| `CustomICENodes/Data/Project/Scenes/BBoxGenerator.scn` | Saved by Softimage 8.0: live primitive with an ICE tree |
| `CustomICENodes/Data/Project/Scenes/GridWalker.scn` | Saved by Softimage 8.0: point cloud (imported as an empty) |
| `RealtimeShaders/Data/Project/Scenes/SimpleHWShader.scn` | Saved by Softimage 9.1: live primitive, hardware shader |
| `RealtimeShaders/Data/Project/Scenes/SimpleShader_CGFX.scn` | Saved by Softimage 9.0: frozen mesh, CgFX shader |
