# Kinds of work: how to add one

A **kind of work** is something a person can ask for on the web, for one request or for a task of a goal. The server
describes each kind; the web draws the form from that description. Adding a kind needs one Python module and no change to
the web, the routes, the worker or any core file.

## What is installed

| Kind | Input | Output | Runs |
| --- | --- | --- | --- |
| `CHECK_LINKS` | none | report on stderr | fixed check |
| `SUMMARIZE` | text, or up to 5 imported documents | a draft; never a result to accept | local model |
| `DESCRIBE_PICTURE` | up to 4 PNG or JPEG files of the project folder | a draft; never a result to accept | local model that sees pictures |
| `DOCUMENT_TO_MARKDOWN` | up to 5 imported documents | `documents.md` | tool |
| `SPREADSHEET_TO_CSV` | one imported spreadsheet or CSV | `table.csv` | tool |
| `EIGHT_D_REPORT` | facts, one row each; documents (optional); language | `8d-report.md`, `8d-report.json` | tool |
| `RESEARCH_FIND_PASSAGES` | hypotheses with search terms; documents; language | `passages.md`, `passages.json` | tool |
| `RESEARCH_EVIDENCE_TABLE` | question; hypotheses; documents; quotes with your judgement | `evidence.md`, `evidence.csv`, `evidence.json` | tool |
| `RESEARCH_COMPARISON` | the same, and how many quotes are enough | `comparison.md`, `comparison.json` | tool |
| `RESEARCH_REPORT` | the same; discussion and where it comes from (optional) | `research-report.md`, `research-report.json` | tool |

## Add a kind

Create `src/pados/packs/<your_pack>/work_kinds.py`. The registry looks at every `pados/<area>/<package>/work_kinds.py`.

```python
from pados.work_kinds.contract import (
    FieldKind, InputField, Label, Outcome, OutputFile, Runs, ToolInput, ToolRefused, ToolResult, WorkKind,
)


def count_words(given: ToolInput) -> ToolResult:
    text = str(given.values.get("words") or "")
    if not text.strip():
        raise ToolRefused("WORK_INPUT_MISSING")
    total = len(text.split())
    return ToolResult(Outcome.COMPLETE, {"count.txt": f"{total}\n".encode()}, {"words": total})


WORK_KINDS = (
    WorkKind("COUNT_WORDS", "1", Label("計算字數", "Count words"), Label("計算文字的字數。", "Counts the words of a text."),
             Runs.TOOL,
             inputs=(InputField("words", FieldKind.TEXT, Label("文字", "Text"), 1500),),
             outputs=(OutputFile("count.txt", "text/plain", Label("字數", "Word count")),),
             tool=count_words),
)
```

Restart PADOS. A module that does not load, or that repeats an id, is left out and named in `problems` of
`GET /control/work-kinds`; the server still starts.

**Inputs.** `TEXT`, `CHOICE`, `TABLE` (rows of text; a column may have choices), and `DOCUMENTS` (exact versions of
imported project documents, limited by `formats`). `maximum` counts characters, rows or documents.

**Outcome.** `COMPLETE` only when the whole request was met; only then can the person submit the result for acceptance.
`PARTIAL` and `UNRESOLVED` stop the run and wait for the person. Raise `ToolRefused("A_CLOSED_CODE")` for input the tool
cannot use. Add `error.<CODE>` to `web/src/i18n` for a readable message; without it the code itself is shown.

**Rules for a tool**

- It is a pure function: the same input gives the same bytes. No clock, network, database, model or project folder.
- It imports only `pados.work_kinds.contract` and its own pack (`tests/capability/test_pack_boundaries.py`).
- It returns exactly the declared files, at most 8 MiB together. Other files are refused.
- Say what is missing. Never fill it in.
- Raise `version` when the same input would give another result.

## What PADOS does around it

1. The server checks the inputs against the schema. Of a document it keeps only id, version and SHA-256, never the text.
2. The request freezes them, and the approval shows them. A later version of a document changes nothing that was approved.
3. At execution the exact versions are read again. A changed or removed document stops the step (`WORK_DOCUMENT_CHANGED`,
   `WORK_DOCUMENT_NOT_FOUND`).
4. The tool runs in its own process with a time limit. It is trusted code installed with PADOS and is not a sandbox.
5. Each file is stored as a job artifact with its SHA-256, and is checked again before it is shown or saved.

A kind grants nothing: plan, approval, governed loop step, receipt and result candidate stay as they are. Tool kinds use
the existing `RUN_STATIC_ANALYSIS` capability at LOW risk.

Tests to copy: `tests/work_kinds/test_work_kinds.py`.
