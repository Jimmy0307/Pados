# Files Capability Pack V1

Status: implemented as an additive pack (`src/pados/packs/files/`, pack id `pados.files`), lifecycle EXPERIMENTAL.
Python standard library only; no process is started, no network is used, and nothing is written but the output
artifact. There is no product or web entry point yet: a task reaches it through the existing capability executor.

| Capability | Input | Output contract | What it reports |
| --- | --- | --- | --- |
| `OFFICE_DOCUMENT_READ` | docx, pptx, xlsx or csv bytes | `files.office/v1` | Text and cells, and in `not_read` the parts it did not read |
| `PYTHON_SYMBOLS` | one Python file | `files.python_symbols/v1` | Definitions, imports and calls, from the syntax tree; the file is never run |
| `GIT_DIFF_FACTS` | the text of a Git diff | `files.git_diff/v1` | Changed files, line counts and ranges; Git is never started |

- **Authority.** Output is a candidate (`semantic_authority = NONE`). Installing the pack authorizes nothing: a task
  needs a grant for the capability, and runs through the existing planner, executor, receipts and verification.
- **Failure.** Every refusal is one of the closed codes in `src/pados/packs/files/errors.py`. Input is limited to 64 MiB
  and output to 32 MiB. Fallback is NONE.
- **Resources.** One processor core, in process, 120 s. The time limit of an in-process adapter is not enforced by the
  operating system.
- **Known limits.** Formulas are not calculated: an xlsx cell shows the value the last program saved, or an empty value
  if none was saved. Old binary formats (doc, xls, ppt) and macros are not read.

Evidence: `tests/packs/files/`, `tests/capability/test_op009_pack_operability.py`,
`tests/capability/test_pack_boundaries.py`. Checked on real files as well (2026-12-23): documents written by openpyxl,
python-docx and python-pptx were read correctly, all 496 Python files of `src` were parsed, and the diff facts matched
`git diff --shortstat` for an 87-file change.
