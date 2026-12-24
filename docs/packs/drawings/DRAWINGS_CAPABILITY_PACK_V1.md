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
TEXT, MTEXT, tolerance frames, the text or block of leaders, dimensions, and the outline of lines, arcs, circles, ellipses, polylines, splines and solids in 2D.

- **Unit.** Only `$INSUNITS` states the unit. If it is missing the report says so, and PADOS does not guess.
- **Dimensions.** The measured value stands beside the overridden text. A value that the file does not store is calculated from
  the points of the dimension and marked with `*`. The length factor, tolerance, limits, rounding, prefix, suffix and converted value of the style (or of the one dimension) are said and not applied.
  "Text in the drawing" is the text in the picture of the dimension, which is what a person sees.
- **Stacked text.** `3\S1/2;` is `3 1/2`, `\S+0.1^-0.2;` is `+0.1/-0.2`, `10\S2^ ;` is `10^2` and a lowered text is `_2`. A stack never joins the number beside it.
- **Quantities.** "References" are the insertions in the file. "Really" counts blocks inside blocks. The variants of a dynamic block count for that block. 
  - The block that a leader shows (often a balloon) points at a part and is none. It is in no quantity and not in `parts.csv`; it has its own column in the table of
    blocks and its own table with its attributes.
  - Objects that the file switches off one by one (group code 60, such as the other states of a dynamic block) are in no quantity, list, extents or preview. The
    report lists them by type and block, with count, layer and handles.
  - How many of a quantity stand on layers that are off or frozen is a number of its own. Something on layer 0 of a block takes the layer of the reference, and
    everything in a frozen block is frozen.
- **Attributes.** Constant attributes belong to every copy of their block. An attribute that is set not to be shown is kept and marked. An attribute of several lines is read in full.
  When a tag has a constant in the definition of the block and another value in the insertion, both are shown, each with its origin.
- **Signs that nobody sees**, such as U+202E, which turns the order of what follows, are written as `[U+202E]` in every file, and the report counts them.
- **Texts before DXF 2007** depend on the code page that the file states. Big5 (`ANSI_950`) and GBK (`ANSI_936`) are read. A page that is
  probably wrong is reported, never changed: PADOS names what the bytes look like.
- **Extents** are calculated in model space, hidden layers included. A text counts with its insertion point only.

## What is not read

Each of these is counted by type and layer in the report, or named:

3D solids, surfaces and meshes; hatches and wipeouts; pictures, PDF underlays and point clouds; OLE objects; proxy objects of other
programs; viewports; multilines, shapes and construction lines; types that PADOS does not know; and the content of external references, with their path. Colours, line weights, line types, text styles, plot settings,
the names of layouts and custom data are never read, and the report says that as well.

Not evaluated, and named in every report: layers that are frozen in one viewport, clipped blocks, masks, annotation scales, transparency, hidden edges of 3D faces, the
scale of an inserted block for the dimensions inside it, and the settings for decimals, zeros and the format of units.

`DRAWING_COMPARE` compares everything that the report says. Each section names its fields, and "no difference" is only said about those. A list names what is not compared:
shapes and positions, handles, the preview, digits after the tenth, capital and small letters in names, colours, line types and line weights, which copy of a
block stands where and on which layer a single copy is, and the content of what is not read.

Values that changed places are found by the handles. The handles are trusted when at least half of those in the smaller version are in the other one, for the same type of
object; how many values changed does not matter. Then two values that changed places are two changes. An object without attributes that moved to another line of the parts
list is a change too. A record over the size limit keeps only 20 handles of a line; the comparison then says that it cannot tell. A program may give the handle of a
deleted object to a new one; the two then show as one changed item, and the report says so. When the handles are not trusted, or an item says the same under another handle, or a file has no handles and
its order changed, the section says "cannot tell whether values changed places" and never "no difference". The summary has a column for it, `result.json` and the
evidence have the number, and an item whose own handle now says something else is listed as `UNCLEAR`.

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
| Texts; dimensions; different parts (with the blocks that leaders show) | 30,000; 10,000; 10,000 | refused |
| Attributes of one block reference, constant attributes of one block | 200 each | refused |
| Length of a text | 20,000 characters | cut, and counted in the report |
| Stored record | 2.5 MB | handles beyond 20 of a line are dropped first, then the preview, then the drawing is refused |
| Preview | 1,500,000 steps, 100,000 points, 10,000 texts, 32 levels of blocks | no preview, or marked as incomplete |
| Coordinates | 10 to the power 15 | NaN, infinity and larger values are left out and counted |

A kind of work checks the stored record value for value (`shape.py`). A damaged record, or one of another version of the reader, is refused with
`WORK_DOCUMENT_IMPORT_AGAIN`. Drawings have a parser version of their own, `DRAWING_PARSER_VERSION`, with the number of the record: importing the same file again then stores a new record.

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
part of DXF, in about 3,200 lines. ezdxf was used outside the product to check the reader: for 12 made-up drawings (R12, 2000,
2004, 2007, 2010 and 2018, each as text and binary) the objects per type and the calculated extents agreed. For 300 random drawings with nested, hidden, off and frozen blocks all 7,200 quantities agreed, and for 5,000 random
paragraphs the text agreed apart from the signs between the two sides of a stack.

## Known limits

- **NOT_LIVE_VALIDATED with files of a CAD program.** Every drawing in the tests was made by a script. How AutoCAD stores the value of an angle (radians) and the link of a
  dynamic block follows the DXF reference and ezdxf, and was not seen in a real file.
- Objects on a plane that is tilted in space are shown as seen from above.
- Only text that the drawing holds as text is found. Letters drawn as lines are lines.

Evidence: `tests/packs/drawings/`, `tests/integration/test_project_knowledge_postgres.py`, `scripts/dogfood/kinds_e2e.py`.
