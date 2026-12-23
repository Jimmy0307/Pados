# Project knowledge: formats, limits and operation

The Control Center page **知識庫 (Knowledge)** holds the documents of one project: import, search with evidence,
versions, relationships and removal. This document is for the person who uses it and the person who runs PADOS.
Code: `src/pados/project_knowledge/`. API: `/control/projects/{project_id}/knowledge`.

## Turning it on

Nothing has to be enabled. The page uses the corpus database `PADOS_CORPUS_DATABASE_NAME` (default
`pados_corpus_runtime`) on the same PostgreSQL server as the rest of PADOS, with the `vector` extension. When that
database is missing or older, the page shows the reason and the command; the browser never creates or migrates it.

| Installation | Command |
|---|---|
| Installed package (`pados init`) | `python -m pados.install migrate --create-databases` (new) or `python -m pados.install migrate` (older) |
| Source checkout with `.env` | `PADOS_DB_NAME=pados_corpus_runtime python -m alembic upgrade 20261223_0021` |

Make a backup before you migrate (`python -m pados.install backup`): see "Going back".

| Setting | Meaning |
|---|---|
| `PADOS_KNOWLEDGE_MALWARE_SCANNER` | `clamav:/absolute/path/to/clamscan`. Empty: the scanner of the remote configuration is used, if there is one. Without any scanner, files are recorded as not scanned. A wrong value or a scan without a verdict stops the import. A ClamAV with its usual size limits may skip a very large file or archive part and still answer "clean"; set its limits to at least 128 MiB. |
| `PADOS_KNOWLEDGE_EMBEDDING_ENABLED` | Default `true`. The local model `bge-small-en-v1.5-onnx-q` is used when its verified files are present. PADOS never downloads it. Without it, search works by keyword and says so. |
| `PADOS_KNOWLEDGE_TESSERACT_PATH`, `_TESSERACT_VERSION`, `_TESSDATA_DIR`, `_OCR_LANGUAGES` | A Tesseract that you installed. See "Scans and pictures". |

### Where the readers come from

PADOS Core does not import a capability pack. `src/pados/project_knowledge/tools.py` defines a port with three tools: OCR,
the reader for Word, Excel and CSV, and the local model. The packs implement it in `src/pados/packs/knowledge/provider.py`
and register it as the entry point `pados.knowledge_tools`; the separate reading process loads it for itself. Only the
`pados` package may provide it. If another installed package registers one, none is loaded (`KNOWLEDGE_TOOLS_REFUSED`).
Without it (`KNOWLEDGE_TOOLS_NOT_INSTALLED`), PDF text, Markdown, text, HTML, JSON and keyword search still work.

## Formats and limits

| Format | Extensions | Largest file | An evidence reference points at |
|---|---|---|---|
| PDF | `.pdf` | 50 MiB | page |
| Markdown | `.md` `.markdown` | 10 MiB | heading and line range |
| Text | `.txt` | 10 MiB | line range |
| HTML | `.html` `.htm` | 10 MiB | heading and line range of the source |
| Word | `.docx` | 50 MiB | heading and block range |
| PowerPoint | `.pptx` | 50 MiB | slide number; speaker notes are marked as such |
| Excel | `.xlsx` | 50 MiB | sheet and cell range |
| CSV | `.csv` `.tsv` | 20 MiB | cell range |
| JSON | `.json` | 10 MiB | JSON path |
| PNG, JPEG, TIFF | `.png` `.jpg` `.jpeg` `.tif` `.tiff` | 25 MiB | page (needs OCR) |

What is read, and what never happens:

- **Every file** is read in a separate process with limits: 60 s, 30 s of processor time, 1 GiB of memory, at most two at
  a time. On Windows the process is in a Job Object. A document gives at most 20,000 sections and 24 million characters.
- **Markdown, text, CSV, JSON:** UTF-8 (with or without a byte order mark) or UTF-16 with one. JSON nests at most
  100 levels.
- **HTML:** only visible text. Scripts, styles and embedded objects are dropped. Nothing is fetched: no picture, style
  sheet, frame or link.
- **Word, PowerPoint and Excel:** at most 10,000 parts, 64 MiB for one part and 128 MiB in total after unpacking. Document type
  declarations and entities in XML are refused. Macros are never run; the macro formats `.docm`, `.pptm` and `.xlsm` are not
  accepted. Formulas are not evaluated: the value saved in the file is shown, with a note. Hidden sheets and
  hidden slides are read and marked. The text of a slide and its speaker notes are separate passages, so a quotation
  shows which of the two it comes from. Slide numbers, dates and footers are left out; text inside pictures, charts and
  diagrams is not read, and the import says so.
- **PDF:** the text layer. A page without text needs OCR. Encrypted files are refused.
- A file whose content is plainly another format is refused.

Not supported: old Office files (`.doc`, `.ppt`, `.xls`), e-books, archives, audio and video.

### Scans and pictures

OCR uses Tesseract, which PADOS does not include. Until it is installed and configured, a picture answers
`OCR_ENGINE_NOT_INSTALLED`; the import stays in the list and can be tried again after the installation. Pages of a
scanned PDF also need a page renderer (`OCR_RASTER_ENGINE_NOT_INSTALLED`). At most 200 pages are read.

OCR was run with a real Tesseract 5.3.4 on Linux: an English picture, an English scanned PDF and a page of Traditional
Chinese, all made for the test (`tests/project_knowledge/test_live_ocr.py`). **On Windows, and with real scans, it is
NOT_LIVE_VALIDATED.**

## Who sees what

- A document's content is stored once, however many projects import it. Each project has its own entry with its own
  title, tags, notes, level, versions and relationships.
- A project never learns that another project has the same content. The import takes the same steps and gives the same
  answer; an identifier of another project answers `KNOWLEDGE_NOT_FOUND`, the same as one that does not exist.
- Ids of documents, versions and evidence belong to one project, also when two projects hold the same content.
- **Known limit:** a careful timing measurement can still differ. Content that is already stored does not have to be
  written again, and a removal is quicker while another project keeps the content. Do not rely on this separation
  between people who must not trust each other on the same computer.
- Every read goes through the entry of the project that asks. An old address without a project
  (`/api/corpus/documents/{id}`, `/api/corpus/evidence/{id}`) now needs `project_id`.
- The level that counts is the stricter one of the document and its project. Two projects may give the same content
  different levels; neither changes the other. Search takes a highest level and says how many documents it left out.
- A paired browser may import, search, edit details, reindex and decide about relationships. Changing a level, removing a document
  and deleting a relationship need the control token each time.

## Versions, index and jobs

- The same bytes twice in one project: `KNOWLEDGE_ALREADY_IN_PROJECT`. New bytes for a document make a new version; old
  evidence keeps pointing at the old version and says that it is not the latest. Search reads the latest version.
- **Search** joins a keyword ranking (BM25; two-character pairs for Chinese, Japanese and Korean) with a similarity
  ranking. The model knows English only, so text that is mostly Chinese, Japanese or Korean is searched by its keywords
  alone, and the page says so. The reranker is in SHADOW and does not change the order.
- **Long questions** are read to their end. Of many words, the 48 that occur in the fewest passages are used; words such
  as "please" or 「請問」 are dropped. The last sentence is also compared on its own, because people often tell the
  circumstances first. If words had to be left out, the page says so.
- In a large project the best 2,000 passages by keyword go into the ranking, not the first 2,000 found, and the page says
  when there were more.
- **Reindex** (one document or the project) adds only the missing embeddings. Running it again changes nothing, and a
  stopped run goes on where it was.
- An import has at most three automatic attempts for passing problems. After that, the page shows the reason and
  **Retry** if a new attempt can help. A job that stopped with the server becomes `KNOWLEDGE_INTERRUPTED` after three
  minutes. A project has at most 20 open jobs.
- PADOS works on a private copy, which it deletes when the job ends or can no longer be retried. Your own file is never
  changed or deleted.

## Relationships

A person's own statement is stored as confirmed, with their name. **Find suggestions** looks for a shared DOI, a cited
DOI and identical text. It covers documents imported on this page; one that came only through the older operator page has
no recorded DOI or text hash. A suggestion is `PROPOSED`, names its signal and its evidence, and is not a fact until a person
confirms it. A rejected suggestion does not come back.

## Removing a document

The preview counts what goes. The removal is refused if anything changed since (`KNOWLEDGE_PREVIEW_STALE`). It deletes this
project's entry, versions, relationships and evidence references. The stored content is deleted when no project uses it
any more, and a tombstone keeps its hash and counts, no text. The answer does not say whether another project still uses
it. Copies in backups go when those backups expire. Files that were imported through the older operator page also keep
their staged copy under the artifact root.

## Error codes

| Code | What to do |
|---|---|
| `KNOWLEDGE_NOT_CONFIGURED`, `KNOWLEDGE_UNAVAILABLE` | Migrate or start the database |
| `KNOWLEDGE_FORMAT_UNSUPPORTED`, `KNOWLEDGE_CONTENT_MISMATCH` | Save the file in a supported format, with the right extension |
| `KNOWLEDGE_FILE_TOO_LARGE`, `KNOWLEDGE_EXPANSION_LIMIT` | Split the file |
| `KNOWLEDGE_FILE_MALFORMED`, `KNOWLEDGE_XML_REFUSED`, `KNOWLEDGE_ENCODING_UNSUPPORTED` | Open it in its program and save it again |
| `KNOWLEDGE_NO_TEXT`, `KNOWLEDGE_PDF_ENCRYPTED` | Use a file with text, or remove the encryption |
| `KNOWLEDGE_MALWARE_FOUND`, `KNOWLEDGE_MALWARE_SCAN_UNAVAILABLE` | Do not use the file; check the scanner |
| `KNOWLEDGE_PARSE_TIMEOUT`, `KNOWLEDGE_PARSE_RESOURCE_LIMIT`, `KNOWLEDGE_PARSE_BUSY`, `KNOWLEDGE_INTERRUPTED` | Retry |
| `KNOWLEDGE_TOOLS_NOT_INSTALLED` | Install PADOS again (source checkout: `pip install -e .`) and restart it |
| `KNOWLEDGE_TOOLS_REFUSED` | Another package registers itself as `pados.knowledge_tools`. Remove it and restart PADOS |
| `OCR_ENGINE_NOT_INSTALLED`, `OCR_RASTER_ENGINE_NOT_INSTALLED`, `OCR_FAILED` | See "Scans and pictures" |

The complete list is `src/pados/project_knowledge/errors.py`.

## Removing a document

Removing takes the document out of this project. Content that no project uses any more is deleted. Two records stay: a
tombstone without project, title or text, and for this project the hash of the content with its level. The second one is
there because the same file may also lie in the project folder: without it, removing a confidential document would let AI
Chat send that file to a model of a lower level. Importing the document again replaces the record.

## Going back

Migration `20261223_0021` adds tables and columns and keeps every existing row. `alembic downgrade 20260730_0011`
works while the new tables hold nothing that the old schema cannot hold. Otherwise it stops with
`KNOWLEDGE_DOWNGRADE_REFUSED` and changes nothing, because one document could then belong to one project only, without
its title, tags and level.

To go back in that case:

1. Stop PADOS.
2. Make a backup of the corpus database as it is now, so nothing is lost.
3. Restore the backup from before the migration into the corpus database.
4. Start the older PADOS. Documents imported since then have to be imported again.

## Measured search quality

`scripts/benchmarks/knowledge_retrieval_benchmark.py` imports 37 Markdown documents of this repository (354 passages)
and asks three sets of questions. Measured on 2026-12-24, Windows 11, processor only, with the pinned English model,
before and after the change to long questions:

| Questions | Ranking | First before | First after | In the first 5 before | after | MRR@10 before | after |
|---|---|---|---|---|---|---|---|
| 24 short, English | Keyword | 0.708 | 0.750 | 0.875 | 0.875 | 0.786 | 0.818 |
| | Similarity | 0.917 | 0.917 | 1.000 | 1.000 | 0.948 | 0.948 |
| | Joined (used) | 0.833 | 0.875 | 0.958 | 0.958 | 0.891 | 0.916 |
| 8 long, English | Joined (used) | 0.125 | 0.375 | 0.500 | 0.875 | 0.273 | 0.573 |
| 12 long, Chinese | Used | 0.167 | 0.917 | 0.500 | 1.000 | 0.312 | 0.933 |

A short search took 78 ms (median, before: 126 ms), a long English one about 300 ms. The Chinese questions are judged by
the section of the found passage in the Chinese guides, the others by the document.

Read these numbers with care. The rule for the last sentence and the one for Chinese text were added after the first
result of the long sets, so those rows are not an independent test. One author wrote the questions and chose the right documents, the text is technical
English, and the set is small. On this set similarity alone was better than the joined ranking. The joined one is used
because exact words, numbers and languages that the model does not know need the keyword part. That reason was not
measured here.

The same run set the similarity limit of 0.6: eight questions that no document answers reached at most 0.586, and the
weakest right document 0.659. The limit was chosen on this set, so the joined rows above are not an independent test of
it. The reranker was not measured and stays in SHADOW.

## Checks

- `python scripts/dogfood/knowledge_e2e.py --out <dir> --pg-bin <PostgreSQL bin> --playwright`: a real server, database and
  browser with synthetic files.
- `tests/integration/test_project_knowledge_isolation_postgres.py`: what a second project must not learn.
