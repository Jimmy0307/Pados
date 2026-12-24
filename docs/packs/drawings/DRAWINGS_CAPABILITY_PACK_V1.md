# Drawings Capability Pack V1

Status: implemented as an additive pack (`src/pados/packs/drawings/`, pack id `pados.drawings`), lifecycle EXPERIMENTAL.
It reads DXF drawings with a reader of its own. Python standard library only; no AI, no CAD program, no converter, no network.

## What a person can do

1. Import a `.dxf` on the Knowledge page, like any document. Its texts, attributes, overridden dimensions, layer names and
   block names are found by the search and can be quoted. The place is named, such as `model space, layer NOTES, handle 2F`.
2. Ask for one of two kinds of work, with the usual approval:

| Kind | Files |
|---|---|
| `DRAWING_REPORT` | `report.md` (Traditional Chinese or English), `parts.csv`, `texts.csv`, `dimensions.csv`, `result.json`, and `preview.svg` when one can be drawn |
| `DRAWING_COMPARE` | `comparison.md`, `changes.csv`, `result.json` |

To compare two versions of one document, choose it in both fields and pick the version below it.

## What is read

Text and binary DXF from AutoCAD R12 to 2018 and later: the version, the unit, the stated extents, layers and their state, objects by type, blocks, attributes,
TEXT, MTEXT, tolerance frames and the text of leaders, dimensions, and the outline of lines, arcs, circles, ellipses, polylines, splines and solids in 2D.

- **Unit.** Only `$INSUNITS` states the unit. If it is missing the report says so, and PADOS does not guess.
- **Dimensions.** The measured value stands beside the overridden text. A value that the file does not store is calculated from
  the points of the dimension and marked with `*`. The length factor of the dimension style is shown and not applied.
- **Quantities.** "References" are the insertions in the file. "Really" counts blocks inside blocks. The variants of a dynamic block count for that block.
- **Texts before DXF 2007** depend on the code page that the file states. Big5 (`ANSI_950`) and GBK (`ANSI_936`) are read. A page that is
  probably wrong is reported, never changed: PADOS names what the bytes look like.
- **Extents** are calculated in model space, hidden layers included. A text counts with its insertion point only.

## What is not read

Each of these is counted by type and layer in the report, or named:

3D solids, surfaces and meshes; hatches and wipeouts; pictures, PDF underlays and point clouds; OLE objects; proxy objects of other
programs; viewports; multilines, shapes and construction lines; types that PADOS does not know; and the content of external references, with their path. Line types, text styles, plot settings,
the names of layouts and custom data are never read, and the report says that as well.

`DRAWING_COMPARE` does not compare shapes and positions, and says so.

**DWG and STEP are refused** (`KNOWLEDGE_DWG_NOT_READ`, `KNOWLEDGE_STEP_NOT_READ`), also a DWG that was renamed to `.dxf`. Save the drawing as DXF in the CAD
program. For STEP, make a 2D drawing of the model first.

## A drawing is a hostile file

The file is parsed only during the import, in the separate process that reads every document (60 s, 30 s of processor time, 1 GiB,
50 MiB of input; on Windows in a Job Object). The kinds of work get the stored record, never the file.

| Limit | Value | Beyond it |
|---|---|---|
| Group codes | 12,000,000 | refused |
| Objects; points | 500,000; 2,000,000 | refused |
| Blocks; layers | 5,000 each | refused |
| Texts; dimensions; blocks with attributes | 30,000; 10,000; 10,000 | refused |
| Attributes of one block reference | 200 | refused |
| Length of a text | 20,000 characters | cut, and counted in the report |
| Stored record | 2.5 MB | the preview is dropped first, then the drawing is refused |
| Preview | 1,500,000 steps, 100,000 points, 10,000 texts, 32 levels of blocks | no preview, or marked as incomplete |
| Coordinates | 10 to the power 15 | NaN, infinity and larger values are left out and counted |

A refusal is `KNOWLEDGE_DRAWING_TOO_COMPLEX`. A block that contains itself is named and not counted. Nested blocks are counted without unfolding
them, so nesting that doubles at every level costs nothing; a count stops at 10 to the power 12.

A drawing that is cut off, has damaged text, unusable coordinates, endless blocks or no usable code page gives a `PARTIAL` result, which cannot be
submitted for acceptance.

The preview holds only paths and texts: no script, style sheet, link or outside reference. The web shows it as a picture.

## Capability

`DRAWING_READ` (adapter `drawings.dxf`) gives the same record to a governed task. Installing the pack authorizes nothing: a task needs a
grant, and the output is a candidate (`semantic_authority = NONE`). Fallback is NONE.

## Why no library

ezdxf 1.4.5 is MIT, but it needs numpy, fonttools, pyparsing and typing_extensions: about 100 MB in the installed runtime. This pack needs only a
part of DXF, in about 2,400 lines. ezdxf was used once, outside the product, to check the reader: for 12 made-up drawings (R12, 2000,
2004, 2007, 2010 and 2018, each as text and binary) the objects per type and the calculated extents agreed.

## Known limits

- **NOT_LIVE_VALIDATED with files of a CAD program.** Every drawing in the tests was made by a script. How AutoCAD stores the value of an angle (radians) and the link of a
  dynamic block follows the DXF reference and ezdxf, and was not seen in a real file.
- Objects on a plane that is tilted in space are shown as seen from above.
- Only text that the drawing holds as text is found. Letters drawn as lines are lines.

Evidence: `tests/packs/drawings/`, `tests/integration/test_project_knowledge_postgres.py`, `scripts/dogfood/kinds_e2e.py`.
