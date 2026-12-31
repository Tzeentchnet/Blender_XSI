# Softimage Importer documentation

These notes describe how the importer reads Autodesk Softimage files and converts them to Blender data (5.2 and
later), and record what is still unknown about the formats.

| Document | Contents |
| --- | --- |
| [architecture.md](architecture.md) | Pipeline, modules, the shared scene model, performance design |
| [dotxsi.md](dotxsi.md) | dotXSI text format: parser, supported templates, template-by-template conversion |
| [native-format.md](native-format.md) | Native `.scn` / `.emdl` containers: object streams, XSI 3.x geometry, UVs, materials, envelopes, F-curves |
| [conversion.md](conversion.md) | Coordinate systems, transforms, skeleton/armature reconstruction, animation, materials, textures |
| [unknowns.md](unknowns.md) | What is not decoded or imported yet, with pointers to sample files |
| [testing.md](testing.md) | Unit tests, corpus surveys, Blender verification harness and their results |
| [refsources.md](refsources.md) | Public sample files for the versions that the archive does not contain |

The sample corpus used during development is the Half-Life 2 source archive (`hl2/hl2`). Paths in these notes are
relative to it. It holds:

* 6,500 native scenes. By the newest version in their save history: 826 of XSI 3.01, 3,180 of 3.5, 909 of 3.51,
  1,475 of 4.0, 6 of 4.2, 14 of 5.0, and 90 without a history;
* 10 native models (`.emdl`);
* 429 dotXSI 3.0 files: 366 by the 3ds Max exporter MAX2XSI, 62 by XSI 2.02 - 3.5 and one by a Maya exporter.

39 public samples cover dotXSI 1.x, 3.5, 3.6 and 6.0, and later native scenes.
