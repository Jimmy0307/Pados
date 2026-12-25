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
| `QUOTE_REPORT` | up to 10 imported documents; words, one on each line | `quotes.md`, `.csv`, `.json` | tool |
| `DATA_SUMMARY` | a table; group by a column (optional); language | `summary.md`, `columns.csv`, `frequencies.csv`, `summary.json`; `groups.csv`, `correlation.csv` and `chart-01.svg` ... `chart-12.svg` when they apply | tool |
| `DEMATEL_ANALYSIS` | a square matrix; threshold (optional); language | `report.md`, `factors.csv`, `total-relation.csv`, `result.json` | tool |
| `DRSA_RULES` | a table of cases; the result column, its classes, the direction of the criteria; language | `report.md`, `rules.csv`, `result.json` | tool |
| `FCM_SIMULATION` | a square matrix of weights; the start values; the update rule; language | `report.md`, `states.csv`, `result.json` | tool |
| `TEXT_TO_WORD` | text or one imported document | `document.docx` | tool |
| `TEXT_TO_SLIDES` | text or one imported document | `slides.pptx` | tool |
| `TABLE_TO_EXCEL` | a pasted table or one imported document | `table.xlsx` | tool |
| `DRAWING_REPORT` | one imported DXF drawing; language | `report.md`, `parts.csv`, `texts.csv`, `dimensions.csv`, `result.json`; `preview.svg` when it can be drawn | tool |
| `DRAWING_COMPARE` | two imported DXF drawings, or two versions of one; language | `comparison.md`, `changes.csv`, `result.json` | tool |
| `PYTHON_SYMBOLS` | folders or files of the project (optional); language | `python-symbols.md`, `python-symbols.csv` | tool |
| `PROJECT_CHECK` | a command the owner registered for the project; language | `check-report.md`, `check-output.txt` | tool, in the sandbox |
| `CODE_NAME_PLACES` | an allowed language server; file, line, name; the character in the line (optional); language | `name-places.md`, `name-places.csv`, `result.json` | tool, in the sandbox |
| `CODE_PROBLEMS` | an allowed language server; folders or files (optional); language | `problems.md`, `problems.csv`, `result.json` | tool, in the sandbox |
| `EIGHT_D_REPORT` | facts, one row each; documents (optional); language | `8d-report.md`, `8d-report.json` | tool |
| `A3_REPORT` | facts, one row each; documents (optional); language | `a3-report.md`, `a3-report.json` | tool |
| `EVIDENCE_PACK` | up to 10 imported documents; facts, each with its quote; language | `evidence-pack.md`, `.csv`, `.json` | tool |
| `RESEARCH_FIND_PASSAGES` | hypotheses with search terms; documents; language | `passages.md`, `passages.json` | tool |
| `RESEARCH_EVIDENCE_TABLE` | question; hypotheses; documents; quotes with your judgement | `evidence.md`, `evidence.csv`, `evidence.json` | tool |
| `RESEARCH_COMPARISON` | the same, and how many quotes are enough | `comparison.md`, `comparison.json` | tool |
| `RESEARCH_REPORT` | the same; discussion and where it comes from (optional) | `research-report.md`, `research-report.json` | tool |

"A table" is one imported Excel or CSV document, or text pasted into the form: never both.

**What is not offered, and why**

- **PDF output.** A PDF needs a layout engine and an embedded Chinese font. Save the Word file as PDF in Word or LibreOffice.
- **DWG and STEP.** Reading them needs a program of another vendor. Save the drawing as DXF. What the drawing report does not read is in
  `docs/packs/drawings/DRAWINGS_CAPABILITY_PACK_V1.md`.
- **DANP, Choquet and ROV.** `packs/algorithms` declares their contracts but has no calculation, so there is nothing to run.
- **The evidence pack of `packs/intelligence`.** It describes one governed run from its ledger and receipts, not documents.
  `EVIDENCE_PACK` checks facts from documents and names conflicts; `QUOTE_REPORT` gives exact quotes from documents with their place and SHA-256, without a model.
  Both find whole words and whole numbers only: `able` is not found in `unable`, `12` is not found in `12.5`, `12,500` or `-12`. The
  evidence pack also refuses a quote when a negation stands directly before it (`not`, `不`, `未`, `無`, `非`) and shows the words
  around each quote. A quote that begins or ends where a line break divides a word or number (`un-` / `able`, `12,` / `500`) is
  refused with that reason: include both parts. A number is never joined over white space: `3.` / `5` is not `3.5`. It cannot tell whether the quote supports the fact; read the words around it.

## Checks of a project

`PROJECT_CHECK` runs a command of the project, such as its tests. The owner registers it at a terminal:

```bash
pados project check add PROJECT_ID --name tests --python /full/path/to/project/.venv/bin/python -- "{python}" -m pytest -q
pados project check list PROJECT_ID
pados project check remove PROJECT_ID tests
```

- The arguments are passed exactly as written; no shell reads them. `{python}` stands for the interpreter of `--python`,
  whose installed packages are made available read-only (on Windows a copy is kept under the PADOS home).
- `add` makes and tests the sandbox first and refuses when this computer cannot provide it. There is no way to run a check
  without the sandbox: AppContainer and Job Object on Windows, namespaces and a cgroup on Linux.
- The command sees a copy of the files of the **last commit**, no network and none of your other files. Changes that are not
  committed are not checked. The approval names the commit; when the project has another one at the start, the step is refused
  with `PROJECT_CHECK_CHANGED` and you ask again. A check that changes the files it tests does not pass. At most 420 seconds, 4 GiB of memory.
- The approval shows the exact arguments and covers them by digest. When the owner changes or removes the command afterwards,
  the step is refused.
- Nothing of the project is started outside the sandbox: PADOS reads `pyvenv.cfg` instead of asking the project's Python, starts no
  Python, Git or agent program that lies in the project folder, and overrides every Git setting of the repository that names a
  command. The environment itself may lie in the project (`.venv`), but it must be made from a Python installed elsewhere. The Python
  of the Microsoft Store (`PLAN_PYTHON_FROM_THE_STORE`) and the switchers of pyenv cannot be used; name an installed `python` itself.
- A check that fails gives a report and ends as "partly done". Text shaped like a credential hides the whole output.
- The commands are in `project-checks.json` (setting `PADOS_PROJECT_CHECKS`), which only the owner's account can write.

## Questions to a language server

`CODE_NAME_PLACES` and `CODE_PROBLEMS` use a language server that the owner installed and allowed with `pados language-server allow`. It runs only in
the sandbox, on a copy of the source files as they are now, committed or not. The approval shows the server, its version and its SHA-256. Which servers can be used, what
they never see and what "partly done" means is in `docs/packs/language_servers/LANGUAGE_SERVERS.md`.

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

**Inputs.** `TEXT`, `NUMBER` (a decimal from `minimum` to `maximum`, kept as text), `CHOICE`, `TABLE` (rows of text; a column may have choices), and `DOCUMENTS` (exact versions of
imported project documents, limited by `formats`; `exact` lists the formats whose stored cells or lines the tool needs). `maximum` counts characters, rows or documents. All inputs of
one step hold at most 20,000 characters. A `TEXT` of at most 200 characters is one line in the form.

**Check before approval.** `check` of a kind looks at the typed values when the request is made and raises `ToolRefused`,
so a person learns of a mistake before anything is stored or approved. It sees references to documents, not their text;
what is wrong in a document is found when the tool runs.

**Helpers.** `pados.work_kinds.tables` has the three table fields (`TABLE_INPUTS`) and reads them into cells.
See "Exact tables and lines". `pados.work_kinds.writing` writes CSV that starts no formula, JSON,
Markdown tables and XML text. A kind should use them instead of its own.

**Exact tables and lines.** The text of a document is made for search: white space is collapsed and cells are joined. An import
therefore also stores, next to that text, the cells of an Excel file (row, column, kind, text) and the lines of a CSV, text or
Markdown file. `tables.read_document` and `Passage.source` give exactly these, with their own SHA-256 in the request, which also covers
the names of the sheets and the places. A version that the project imported with an earlier parser (`PARSER_VERSION`) is refused with
`WORK_DOCUMENT_IMPORT_AGAIN`: importing the same file again adds what is missing, or a new version when the text is read
differently now.
Of a drawing the record that its reader made is stored in the same way (`Passage.source` of the first passage). Drawings have a parser version of their own (`DRAWING_PARSER_VERSION`): a new record asks for a new import of drawings only.
A table is never rebuilt from the text. Numbers follow one rule (`pados.work_kinds.cells`), which `number_rule` puts in a report:

| Written | Read as |
|---|---|
| `0.5`, `-3`, `1e3`, `1,234,567`, `1,234.5` | a number |
| `1,234` | 1234 when commas separate the cells or another cell settles it; otherwise `TABLE_NUMBER_AMBIGUOUS` with the cell |
| `1.234` | 1.234; `TABLE_NUMBER_AMBIGUOUS` when the table also has `0,5` or `1.234.567`, or when semicolons separate its cells and no other cell (`1.5`) shows that the point is the decimal sign |
| `0,5`, `007`, `１２`, `1'234`, `$100`, `5%`, more than 10 to the power 15 | text; the data summary says why |
| a length of time of Excel (`[h]:mm`) | text such as `36:00:00`, no number: Excel stores it in days |
| `TRUE`, a date of Excel | text, without a mean |
| a formula of Excel | its saved value; without one `TABLE_FORMULA_NOT_SAVED` with the cell |

**Merged cells.** Only the first cell of a merged area holds the value. An area that reaches the table is refused with its place
(`TABLE_CELLS_MERGED`): nothing says which of its rows and columns the value belongs to, and nothing is filled in. A title merged
across columns above the row of column names is left out, and the report says so. An area beside or below the table does not
matter. Merged cells of a Word or PowerPoint table are only counted in a warning of the import, because these are read as text.

A CSV file is kept as its lines, so what separates its cells is decided when the tool runs. A comma, semicolon or tab is certain
only when every line has it outside quotation marks and no other sign gives a plausible table. Otherwise the request is refused
(`TABLE_SEPARATOR_NOT_CERTAIN`) and the person names it in the input `separator` (`tables.SEPARATOR`, part of `TABLE_INPUTS`).
`writing.input_notes` puts the sign and who named it into a report, with the warnings of the import: formula values are as last
saved, and how many hidden rows and columns are included. `SPREADSHEET_TO_CSV` writes them into `notes.txt`.

A workbook that asks to be calculated when it is opened (`fullCalcOnLoad`, as XlsxWriter and openpyxl write it) holds only
placeholders: each of its formulas counts as one without a saved value.
LibreOffice saves such a file without calculating it and drops the mark, unless the person presses Ctrl+Shift+F9 first. PADOS can
not see that afterwards; the note "as last saved" is then all that a report can say.

**Outcome.** `COMPLETE` only when the whole request was met; only then can the person submit the result for acceptance.
`PARTIAL` and `UNRESOLVED` stop the run and wait for the person. Raise `ToolRefused("A_CLOSED_CODE")` for input the tool
cannot use; `ToolRefused("A_CLOSED_CODE", "B7")` also names the place in the person's own input. Add `error.<CODE>` to `web/src/i18n` for a readable message; without it the code itself is shown.

**Rules for a tool**

- It is a pure function: the same input gives the same bytes. No clock, network, database, model or project folder.
- It imports only `pados.work_kinds` (`contract`, `tables`, `writing`) and packs, never the core (`tests/capability/test_pack_boundaries.py`).
- It returns exactly the declared files, at most 8 MiB together. Other files are refused.
- Say what is missing. Never fill it in.
- Raise `version` when the same input would give another result.

## What PADOS does around it

1. The server checks the inputs against the schema. Of a document it keeps only id, version and SHA-256, never the text.
2. The request freezes them, and the approval shows them. A later version of a document changes nothing that was approved.
3. At execution the exact versions are read again. A changed or removed document stops the step (`WORK_DOCUMENT_CHANGED`,
   `WORK_DOCUMENT_NOT_FOUND`).
4. The tool runs in its own process with a time limit. It is trusted code installed with PADOS and is not a sandbox.
5. Each file is stored as a job artifact with its SHA-256, and is checked again before it is shown or saved. A file that
   looks as if it holds a secret is not given out; for this check Office files are stored without compression.
6. The run page shows Markdown, CSV, JSON and text. An SVG chart is shown as a picture, so nothing in it can run. Office files
   can only be saved.

A project has one unfinished run at a time. Starting another one is refused with `PROJECT_HAS_ACTIVE_RUN`. A run that waits
because its result is incomplete can be closed as seen (`POST /control/loops/{loop_id}/close`). This is the governed cancel with a
record of the files: the run ends as `CANCELLED`, its files stay, and nothing can be submitted for acceptance.

A kind grants nothing: plan, approval, governed loop step, receipt and result candidate stay as they are. Tool kinds use
the existing `RUN_STATIC_ANALYSIS` capability at LOW risk.

Tests to copy: `tests/work_kinds/test_work_kinds.py`. Its `document()` stores a file as an import does.
`tests/work_kinds/test_cells_exact.py` writes random tables as CSV, Excel and pasted text and compares every kind with the
true cells; add a new kind that reads tables there. `scripts/dogfood/kinds_e2e.py` runs the kinds above for real, from the import to the saved file.
