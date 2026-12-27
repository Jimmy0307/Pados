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
| Source checkout with `.env` | `PADOS_DB_NAME=pados_corpus_runtime python -m alembic upgrade 20261224_0022_library` |

Make a backup before you migrate (`python -m pados.install backup`): see "Going back".

| Setting | Meaning |
|---|---|
| `PADOS_KNOWLEDGE_MALWARE_SCANNER` | `clamav:/absolute/path/to/clamscan`. Empty: the scanner of the remote configuration is used, if there is one. Without any scanner, files are recorded as not scanned. A wrong value or a scan without a verdict stops the import. A ClamAV with its usual size limits may skip a very large file or archive part and still answer "clean"; set its limits to at least 128 MiB. |
| `PADOS_KNOWLEDGE_EMBEDDING_ENABLED` | Default `true`. `false` turns search by meaning off, also when its model is installed. See "Search by meaning". |
| `PADOS_KNOWLEDGE_TESSERACT_PATH`, `_TESSERACT_VERSION`, `_TESSDATA_DIR`, `_OCR_LANGUAGES` | A Tesseract that you installed. See "Scans and pictures". |

### Search by meaning

Keyword search always works. Search by meaning finds passages that say the same in other words, in Traditional Chinese and
English, also across the two. It needs a model that is **not part of the package**. Install it on the
**Knowledge** page (with the control token) or on the computer that runs PADOS:

```
pados model embedding status      what is installed, every file, its size, source and licence
pados model embedding install     shows the same, asks, then downloads and checks
pados model embedding remove      deletes engine and model; documents, vectors and keyword search stay
```

Stop PADOS before you remove them. Otherwise a running PADOS searches by keyword at once, but on Windows the files it has
loaded (about 54 MiB) stay in the folder until the next `remove` or `install`.

| | Windows x64 | Linux x64 (glibc 2.28 or later) |
|---|---|---|
| Engine: ONNX Runtime 1.32.0, Tokenizers 0.23.3, NumPy 2.5.5 | 31 MiB | 45 MiB |
| Model: `Snowflake/snowflake-arctic-embed-m-v2.0`, int8, Apache-2.0 | 313 MiB | 313 MiB |
| On disk | 409 MiB | 446 MiB |

- **Memory:** about 1 GiB from the first search or import until PADOS stops, 1.3 GiB at the peak. With less than 1.5 GiB
  free it is not loaded, and search goes on by keyword.
- **Network:** only `install` uses it, and only for the listed files: HTTPS to `files.pythonhosted.org`, `huggingface.co` and
  its download hosts (`*.hf.co`). A proxy in the environment is not used. Address, size and SHA-256 of every file are fixed
  in the source; anything else is refused. An interrupted download goes on when you run the command again.
- **Without a network:** `pados model embedding status --json` lists the addresses. Download the files on another
  computer, put them in one folder and run `pados model embedding install --from <folder>`. They pass the same check.
- **In a script:** `--accept-licenses` answers the question. It means that you accept the licences shown.
- **Place:** `PADOS_MODEL_ROOT`, otherwise `%LOCALAPPDATA%\pados\models` or `~/.local/share/pados/models`, with an inventory in
  `embedding.sbom.cdx.json`. Files are checked again before use; a changed file is not used.
- After an installation with the command restart PADOS; after one on the page that is not needed. Documents that were
  imported before then need **Reindex** once. Memories are read without a button.
- **On the Knowledge page:** it shows every file with its size, source, licence and SHA-256, and the free space. **Download and
  install** starts after you accept the licences. You see the progress and can cancel; what arrived is kept and used at the
  next start. One download runs at a time, also with model downloads. If PADOS stops meanwhile, the page says so. As with
  model downloads, only the control token starts or cancels one. A paired browser sees the state and gets the command.

**Changing the model.** Every vector is stored with the name of its model, and a search compares only vectors of the current
one, so models with different vector lengths can lie side by side and are never mixed. After a change, passages are found
by keyword until they are indexed again; the page counts them and offers it. The old vectors stay until the document is
removed. Versions before 2026-12-24 used `bge-small-en-v1.5-onnx-q` (English only); its folder can be deleted by hand.

The model runs in a process of its own that PADOS starts with the first search and ends after five minutes without one. It uses
about 1 GB while it runs. If it fails, or if too many searches wait, the page says so and the search uses words. Limits and
measurements: `docs/packs/document_intelligence/MODEL_WORKER_ISOLATION.md`.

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
| DXF drawing | `.dxf` | 50 MiB | layer and handles |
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
  accepted. Formulas are not evaluated: the value saved in the file is shown, with a note. A workbook that was
  never calculated has no such value, and the text says so. Hidden sheets, rows, columns and slides are read and marked, and merged cells are counted. A workbook
  with two sheets of the same name is refused. The text of a slide and its speaker notes are separate passages, so a quotation
  shows which of the two it comes from. Slide numbers, dates and footers are left out; text inside pictures, charts and
  diagrams is not read, and the import says so.
- **DXF:** texts, attributes, overridden dimensions and the names of layers and blocks, from text and binary DXF. The import says what was not read, such as
  3D solids and external references, and when the stated code page looks wrong. See `docs/packs/drawings/DRAWINGS_CAPABILITY_PACK_V1.md`.
- **PDF:** the text layer. A page without text needs OCR. Encrypted files are refused.
- **What is kept:** the text, not the file. Of Excel files also every cell with its row and column, and of CSV, text and
  Markdown the exact lines, so that a table or an Office file can be made without guessing. When an earlier PADOS imported the
  file, import it once more: that adds this to the same version. If the file is read differently now, a new version is added
  and the earlier one stays, because quotations point at it. The import says which of the two happened. Another project's import never changes
  what yours shows.
- A file whose content is plainly another format is refused.

Not supported: DWG and STEP (save the drawing as DXF), old Office files (`.doc`, `.ppt`, `.xls`), e-books, archives, audio and video.

### Scans and pictures

OCR uses Tesseract, which PADOS does not include. Until it is installed and configured, a picture answers
`OCR_ENGINE_NOT_INSTALLED`; the import stays in the list and can be tried again after the installation. PADOS
itself turns the pages of a scanned PDF into pictures (with PDFium). At most 200 pages are read, and all pages of one file
together have 30 minutes; then the import ends with `KNOWLEDGE_OCR_TOO_LONG` and stores nothing. `PADOS_KNOWLEDGE_OCR_MAX_SECONDS` (60 to 86400)
changes this. The list shows the page that is being read. `OCR_RASTER_ENGINE_NOT_INSTALLED`
means that this part of PADOS is missing: install PADOS again.

**Pages without text.** The import, the details of the document and an opened quotation from a page say which pages gave no text, for example
"No text found on 2 pages: 3, 7". That is a fact and no error: a page can be empty. When no page of a scan has text, nothing is added, and the
import says so. Text recognition runs only when no page of the PDF has a text layer. In a PDF of which some pages have one, the scanned pages are
therefore among the pages without text. Documents that an earlier PADOS imported show the number of such pages only, and for scans nothing.

**Fonts.** A page can name a font that is not in the file. PDFium then takes one of the computer. When there is none, it draws another font,
or nothing. If such a page gives no text, PADOS names that as the likely reason. On Linux only fonts in `/usr/share/fonts`,
`/usr/local/share/fonts`, `/usr/share/X11/fonts/Type1` and `/usr/share/X11/fonts/TTF` are used. Fonts that are installed for one user (`~/.fonts`,
`~/.local/share/fonts`), and links that lead out of these four folders, are not used: such a page can look different or be empty. For Chinese
characters install for example the package `fonts-noto-cjk`.

**Languages.** The Windows setup of Tesseract installs English only, unless you choose more. For Traditional Chinese put
`chi_tra.traineddata` (Apache-2.0, from the `tessdata_fast` or `tessdata` project of Tesseract) into the folder of the language data and
set `PADOS_KNOWLEDGE_OCR_LANGUAGES=chi_tra+eng`. When the data of a language that is set is missing, the import refuses with
`OCR_LANGUAGE_NOT_INSTALLED`; Tesseract alone would go on without it and read Chinese as Latin letters. (On
Linux PADOS can check this only when `PADOS_KNOWLEDGE_TESSDATA_DIR` is set.)

OCR was run with a real Tesseract 5.3.4 on Linux: English and Traditional Chinese pictures (PNG, JPEG) and
scanned PDFs, all made for the test (`tests/project_knowledge/test_live_ocr.py`). On Windows it was run
with Tesseract 5 on English pictures (PNG, JPEG, TIFF) and an English scanned PDF, also made for the test. On 2026-12-25 the packaged
program read an English and a Traditional Chinese scanned PDF on Windows, the latter with `chi_tra` of `tessdata_fast` 4.1.0; one
of 42 Chinese characters was wrong. **With real scans it is NOT_LIVE_VALIDATED.**

### Cancelling an import

**Cancel** also works while an import runs. It takes effect at once: no document is added, and the uploaded copy is deleted. A page
or step that is running ends in the background. If the document was saved already and only the indexing is left, it
stays, and the list says so. A cancelled import can not be tried again; import the file again.

If PADOS ends in the middle of an upload, before the import is in the list, the next import or the next look at the list deletes the
copy. A copy that an earlier version left behind this way stays: nothing proves whose it is.

### Who reads a document

Every document is read by a process of its own with limits of memory and time. On Windows it also has no network, cannot open
your files and sees neither your screen nor your clipboard. It can still read settings that Windows opens to every program in such a container: the
environment variables of your account and settings of programs in the registry. So keep no password or access key in an
environment variable of your account. For this protection PADOS copies its own Python, and Tesseract if you use it, to
`cache/contained` in its home, or in `runtime/local` when it runs from its source (some 70 MB each); the first import after an installation or an update therefore takes a few seconds
longer. If Windows does not allow this protection, PADOS reads no document and the import says so. If this stays after a restart, close PADOS and
delete that folder; PADOS makes it again.

On Linux the process has no network and cannot open your files either; it can still find out whether a file with a name that it knows
exists, and its size, times and owner. This needs a kernel with Landlock (Linux 5.13 or later, switched on) and seccomp, on x86-64 or arm64. Older systems such as
Debian 11, Ubuntu 20.04 and RHEL 8 do not have it: PADOS reads no document there, the import says `KNOWLEDGE_LINUX_BOUNDARY_MISSING`, and `pados doctor` names
what is missing. Tesseract must be the program itself, in the usual layout (`bin`, `lib`, `share`): a script that starts
another program is refused, and one of Homebrew is not expected to start.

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
  ranking, if its model is installed ("Search by meaning"). The reranker is in SHADOW and does not change the order; it made the order worse when it
  was measured ("Measured search quality").
- **Long questions** are read to their end. Of many words, the 48 that occur in the fewest passages are used; words such
  as "please" or 「請問」 are dropped. The last sentence is also compared on its own, because people often tell the
  circumstances first. If words had to be left out, the page says so.
- In a large project the best 2,000 passages by keyword go into the ranking, not the first 2,000 found, and the page says
  when there were more.
- **Reindex** (one document or the project) adds only the missing embeddings. Running it again changes nothing, and a
  stopped run goes on where it was. A search during a long run waits for a few passages, not for the run.
- An import has at most three automatic attempts for passing problems. After that, the page shows the reason and
  **Retry** if a new attempt can help. A job whose program ended (the server, or the command below)
  becomes `KNOWLEDGE_INTERRUPTED` after three minutes; a job that only waits is kept alive by its program. A project has at most 20 open jobs.
- PADOS works on a private copy, which it deletes when the job ends or can no longer be retried. Your own file is never
  changed or deleted.

## A whole folder

**Import a whole folder** on the page takes a folder that you choose in the browser. PADOS compares names, sizes and SHA-256
digests with this project and shows a list before anything is sent:

| State | What happens |
|---|---|
| New, Changed | Imported. A changed file becomes a new version of the document it was before |
| Unchanged, Copy of another file | Left alone |
| An earlier version | Left alone: the file has the content of an older version of its own document |
| Known content under a new name | Only the new name is remembered, so a renamed file stays the same document |
| Refused | Named with its reason (format, size, empty, name) |
| No longer in the folder | Only listed. Its document stays |

- At most 2,000 files and 4 GiB at a time. Files and folders whose name begins with a dot are left out.
- A file that an earlier version of PADOS read counts as unchanged, so the folder does not send it. To add its exact cells and
  lines, import that one file again on this page. Its level, its place in the folder and the rules for kept files stay the same.
- PADOS does not watch the folder. Choose it again when files have changed; only new and changed files are sent.
- Every file has its own result. If the connection is lost, choose **Continue**. If the page was closed, choose the folder again.
- A folder is remembered by its name, for each project. Two different folders with one name need two names: change the name
  in the preview.
- The level applies to new documents. A changed file keeps the level of its document. If you choose a level that is stricter
  than such a document has, the page names those files and asks: raise the documents (with all their versions), or keep their
  level. Nothing is sent before you decide. Raising needs the control token; a paired browser asks for it once.
- Each file is sent with the digest of the comparison. A file that changed since then is refused for itself
  (`KNOWLEDGE_FILE_CHANGED`) and the others go on; choose the folder again for it.

At a terminal, for a path that you type (it asks after the preview; `--yes` does not ask, `--json` prints one object):

```
pados knowledge import-folder <path> --project <project id> [--name NAME] [--level INTERNAL]
    [--lower-documents refuse|keep|raise]
```

It does not follow links or junctions. A folder that was imported on the page under the same name is recognised.
`--lower-documents` is the same decision as on the page; without it such a file is refused
(`KNOWLEDGE_CLASSIFICATION_CONFLICT`). A file that changes between the preview and its import is refused too
(`KNOWLEDGE_FILE_CHANGED`); run the command again. The command and the server can work at the same time.

## Original files

PADOS always keeps the text of a document. The file itself is kept only when you turn it on for the project
(**Originals and old versions**, control token). It is off by default, and turning it on changes nothing for documents that
are already there.

- With a kept file, **Open the original at this place** opens a PDF at the page with the quotation marked, or a text file at the
  marked line. Word, Excel and other formats are offered as a download with the place named. Without a kept file, you can choose
  the file on your computer; it is opened the same way and is sent nowhere.
- The files lie in the corpus database, once for each content. So they are in every backup and restore, and the level and
  project checks of the document apply. Expect the database and its backups to grow by the size of the files.
- The limit is what the storage budget of the project leaves, or 2 GiB if no budget is set. When it is reached, the text is
  still imported and the import says that the file was not kept.
- A file goes with the last version that refers to it, in any project. **Delete the kept files** removes them all for this
  project at once; text and evidence stay. The storage page shows their size for each project.

## Keeping documents up to date

- **Look at it again on:** an optional date for a document. From that day it is listed under **Needs review**. Nothing else
  happens on that day.
- **Remove old versions** shows versions beyond the newest ones you want to keep and older than the days you choose, and
  removes them after a confirmation with the control token. The newest version always stays. So does a version that anything
  names: a relationship (also a rejected one), a citation of an answer, the input of a task, a result, a schedule, a
  memory. PADOS searches all text of its own databases, the stored results and the evidence of jobs for the evidence ids, the
  file digest and the document with its version number. If that search fails or takes longer than a minute, nothing is removed (`KNOWLEDGE_REFERENCES_UNKNOWN`).
  The same happens when a link lies among the stored results: PADOS puts none there and does not follow it.
  That includes the folder `worker_jobs` itself. To keep it on another disk, set `PADOS_ARTIFACT_ROOT` instead of using a link.
  A mention that exists only outside PADOS, for example in a file you exported, is not found.
  - The file digest counts only in records and files of this project. Another project that holds the same file is not shown
    here, and it loses nothing: its versions, text and kept files stay until its own last reference goes. A digest in a
    record that belongs to no project, such as the audit log, does not keep a version either.
  - PADOS searches again when the versions are locked. If anything changed since the preview, nothing is removed
    (`KNOWLEDGE_PREVIEW_STALE`). If an import holds the same content for more than 15 seconds, it answers
    `KNOWLEDGE_DOCUMENT_BUSY`.
  - One gap stays: answers and results are in another database than the documents, and in files. The second search reads one
    place after another, so a reference that is written to a place it has already read, at any time until the removal is
    stored, is not seen and can then name a version that is gone. With much stored data this can take minutes. To exclude
    it, remove old versions while no chat or task runs.

## The older import page

**Corpus** imports PDF batches into the same store: its documents belong to the project that was chosen and are found by
search and chat. It now leads to the Knowledge page. Early installations may hold documents that were stored without any
project; no page, search or chat shows them. **Documents without a project** lists them (control token). You add one to a
project and choose its level, which cannot be below the project's. A document that was recorded for another project is not
handed over. Nothing is copied, merged or deleted.

## Relationships

Choose the two documents by the words of their title; all documents of the project are searched.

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
| `KNOWLEDGE_DWG_NOT_READ`, `KNOWLEDGE_STEP_NOT_READ` | Save the drawing as DXF in the CAD program and import that file |
| `KNOWLEDGE_DRAWING_TOO_COMPLEX` | Save the needed part of the drawing as a DXF of its own |
| `KNOWLEDGE_FILE_TOO_LARGE`, `KNOWLEDGE_EXPANSION_LIMIT` | Split the file |
| `KNOWLEDGE_FILE_MALFORMED`, `KNOWLEDGE_XML_REFUSED`, `KNOWLEDGE_ENCODING_UNSUPPORTED` | Open it in its program and save it again |
| `KNOWLEDGE_FILE_CHANGED` | The file is not the one of the preview any more: compare the folder again |
| `KNOWLEDGE_CLASSIFICATION_CONFLICT` | Raise the level of the document first, or import with the document's level |
| `KNOWLEDGE_FOLDER_TOO_LARGE`, `KNOWLEDGE_FOLDER_NAME_INVALID` | Choose a folder inside it, or another name |
| `KNOWLEDGE_ORIGINAL_NOT_KEPT` | See "Original files" |
| `KNOWLEDGE_NO_TEXT`, `KNOWLEDGE_PDF_ENCRYPTED` | Use a file with text, or remove the encryption |
| `KNOWLEDGE_PAGES_EMPTY` | No page of the scan has text that could be read. Look at the file; scan it again if it is not empty |
| `KNOWLEDGE_PAGE_FONTS_MISSING` | As above, and a page names a font that this computer has not. Install the font (see "Fonts") and retry, or save the PDF with its fonts |
| `KNOWLEDGE_MALWARE_FOUND`, `KNOWLEDGE_MALWARE_SCAN_UNAVAILABLE` | Do not use the file; check the scanner |
| `KNOWLEDGE_RUNS_AS_ADMINISTRATOR` | PADOS runs as administrator and then reads no files. End it, start it normally, then retry |
| `KNOWLEDGE_DESKTOP_UNAVAILABLE` | Sign out of Windows and in again, start PADOS before other programs, then retry |
| `KNOWLEDGE_LINUX_BOUNDARY_MISSING` | Use a Linux kernel with Landlock and seccomp (`pados doctor` names the missing one). In a container, let its rules allow them. Then retry |
| `KNOWLEDGE_DISK_FULL` | Less than 1 GB was free and the disk got much fuller during the reading, perhaps through another program. Make room, then retry |
| `KNOWLEDGE_OCR_TOO_LONG` | Split the scan, or raise `PADOS_KNOWLEDGE_OCR_MAX_SECONDS`, restart PADOS and retry |
| `KNOWLEDGE_PARSE_TIMEOUT`, `KNOWLEDGE_PARSE_RESOURCE_LIMIT`, `KNOWLEDGE_PARSE_BUSY`, `KNOWLEDGE_INTERRUPTED` | Retry |
| `KNOWLEDGE_TOOLS_NOT_INSTALLED` | Install PADOS again (source checkout: `pip install -e .`) and restart it |
| `KNOWLEDGE_TOOLS_REFUSED` | Another package registers itself as `pados.knowledge_tools`. Remove it and restart PADOS |
| `ENGINE_NOT_INSTALLED`, `MODEL_DIR_MISSING` | Search is by keyword. See "Search by meaning" |
| `ENGINE_FILES_CHANGED`, `MODEL_FILE_DIGEST_MISMATCH` | Run `pados model embedding install` again: it replaces the changed files |
| `ENGINE_NEEDS_VC_RUNTIME` | A part of the PADOS program is missing: run the setup program again. Only with a Python of your own: install the Microsoft Visual C++ Redistributable (x64) and restart PADOS |
| `LOCAL_MODEL_MEMORY_LOW` | Close other programs, then retry |
| `OCR_ENGINE_NOT_INSTALLED`, `OCR_LANGUAGE_NOT_INSTALLED`, `OCR_RASTER_ENGINE_NOT_INSTALLED`, `OCR_FAILED` | See "Scans and pictures" |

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

Migration `20261224_0022_library` adds the folder list, review dates and original files. Its downgrade stops in the same way
while one of them holds something. The operational migration `20261224_0029_library` holds only a cache.

To go back in that case:

1. Stop PADOS.
2. Make a backup of the corpus database as it is now, so nothing is lost.
3. Restore the backup from before the migration into the corpus database.
4. Start the older PADOS. Documents imported since then have to be imported again.

## Measured search quality

Measured on 2026-12-24 on Windows 11, processor only, while other programs were running, with the installed multilingual
model. The set has 37 English Markdown documents of this repository (355 passages) and 16 synthetic Traditional Chinese ones
(16 passages, `scripts/benchmarks/knowledge_multilingual_set.py`), together in one project.

**What a search returns** (real import, index and search; MRR@10, in brackets the share of questions with the right document in
the first five):

| Questions | Keyword only | Similarity only | Joined (used) |
|---|---|---|---|
| 24 English | 0.818 (0.875) | 0.924 (1.000) | 0.931 (1.000) |
| 16 Chinese about Chinese documents | 0.266 (0.312) | 0.797 (0.875) | 0.794 (0.875) |
| 6 mixed | 1.000 (1.000) | 0.833 (0.833) | 0.875 (1.000) |
| 10 Chinese about English documents | 0.033 (0.100) | 0.525 (0.700) | 0.396 (0.600) |
| 8 long, English | 0.408 (0.375) | 1.000 (1.000) | 0.812 (1.000) |
| 12 long, Chinese, about the Chinese guides | 1.000 (1.000) | 0.692 (0.750) | 0.917 (1.000) |

The first four rows come from `knowledge_multilingual_benchmark.py`, the long ones from `knowledge_retrieval_benchmark.py`,
which imports only the documents that each set needs. The long Chinese questions are judged by the section of the found
passage, the others by the document. A search took 45 to 92 ms (median of each group, two runs), a long one 121 to 276 ms.
Importing and embedding all documents took 243 s and 233 s.

- **Joining is not better everywhere.** For long questions the better of the two rankings alone would win: similarity in
  English, keywords in Chinese. The joined ranking is used because neither is good on every row.
- **Equal scores have a fixed order that means nothing.** Two passages that are first in one ranking each get the same
  score. A hash of their text then decides, so it favours neither ranking and no language. Two separate imports gave the same
  ten passages in the same order for all 72 questions of the short set. The figures still contain this luck: twelve random
  orders gave 0.794 to 0.825 for the Chinese row and 0.346 to 0.548 for Chinese about English documents; the other two short
  rows did not change.

**Which model** (`embedding_model_benchmark.py`: similarity only, MRR@10; every model on the same 370 passages):

| Model | Licence | Download | English | Chinese | Mixed | Chinese about English | Passages/s, 2 threads | Peak memory |
|---|---|---|---|---|---|---|---|---|
| bge-small-en-v1.5 (before) | MIT | 64 MiB | 0.948 | 0.469 | 0.857 | 0.056 | 1.7 | 494 MiB |
| multilingual-e5-small, int8 | MIT | 129 MiB | 0.727 | 0.833 | 0.806 | 0.283 | 1.9 | 953 MiB |
| multilingual-e5-small, uint8 | MIT | 129 MiB | 0.790 | 0.825 | 0.778 | 0.300 | 2.3 | 928 MiB |
| paraphrase-multilingual-MiniLM-L12-v2, uint8 | Apache-2.0 | 122 MiB | 0.658 | 0.771 | 0.694 | 0.883 | 2.1 | 628 MiB |
| **snowflake-arctic-embed-m-v2.0, int8** | Apache-2.0 | 313 MiB | 0.938 | 0.841 | 0.857 | 0.683 | 0.7 | 2146 MiB |

Arctic was chosen: it is the best over all questions, does not lose English, and separates unrelated questions best. It is
also the largest and slowest. PADOS therefore runs it with 4 passages at a time instead of the 16 of this table, which
needs 1280 MiB at the peak, and with up to 4 threads (1.6 passages per second).

**The similarity limit of 0.28** keeps the right document for 51 of the 56 short questions and refuses 14 of 16 short questions
that nothing answers. **It does not protect a long question that tells the circumstances first:** the same 16 questions after
such an introduction found passages above the limit in 11 cases (English) and in all 16 (Chinese). Those passages are near to the
circumstances, not to the question. A result is a passage to read, not a sign that the documents answer the question.

**Search by meaning misses many questions in quite other words** (`knowledge_similarity_limit_benchmark.py`, 2026-12-26): 72 short
made passages with one question each in other words, and 72 questions that no passage answers; a third each in Chinese, in English, and with question
and passage in different languages or mixed. Half was for choosing a limit, the other half for this table. "Found": the right passage is
above the limit and among the first five. "False": a question without an answer that gets a passage.

| Limit, other half | Found | Chinese | English | Across or mixed | False |
|---|---|---|---|---|---|
| **0.28** (in use) | 21 of 36 | 9 of 12 | 6 of 12 | 6 of 12 | 16 of 36 |
| 0.24 | 27 of 36 | | | | 18 of 36 |
| none | 31 of 36 | 9 of 12 | 12 of 12 | 10 of 12 | 36 of 36 |

The limit stays: on the choosing half every lower one gave more false results. 12 of the 16 false ones at 0.28 were questions about the subject of a
passage that ask for something it does not say. So if a search finds nothing, that does not mean that the documents do not say it: ask again with
words that they probably use. The keyword ranking, which is not in this table, can find those. The set has one author and short passages,
and 12 questions per group are few; it does not show that one language is found better than another.

Read these numbers with care. One author wrote the questions and chose the right documents, the Chinese documents are short
and synthetic, and the groups are small: with 16 questions, one question is 0.06. Model and limit were chosen on the short
sets, and the rule for the last sentence after the first result of the long ones, so the table is not an independent test
of them.

**Ordering the results again** (`knowledge_rerank_benchmark.py`, 2026-12-24): the first 20 results, ordered again by similarity to
the question with the installed model (arctic, int8). The set is public: the development part of
[DRCD](https://github.com/DRCKnowledgeTeam/DRCD) (CC BY-SA 3.0, commit `b944790`), Traditional Chinese Wikipedia with questions that
people wrote. 300 paragraphs, evenly over the file, each a document with its first question.

| Order | Right document first | In the first 3 | In the first 5 | MRR@10 |
|---|---|---|---|---|
| Joined (what people get) | 0.947 | 0.993 | 0.993 | 0.968 |
| Ordered again by similarity | 0.893 | 0.950 | 0.970 | 0.925 |

Ordering again was better for 1 question, worse for 30 and the same for 269 (sign test: p < 0.001). **The reranker therefore stays in
SHADOW**; only the owner can decide otherwise. What this does not show: the questions share words with their paragraph, which
favours keywords; they are only Chinese; and the same model already made half of the joined order. A cross-encoder, a model made
for ordering, was not measured, because PADOS cannot install one. To repeat it, download `DRCD_dev.json` yourself (the script
checks its SHA-256; it is not part of PADOS), use an empty database, and run
`python scripts/benchmarks/knowledge_rerank_benchmark.py --database-url <url> --set DRCD_dev.json --out <file.json>`.

## Checks

- `python scripts/dogfood/knowledge_e2e.py --out <dir> --pg-bin <PostgreSQL bin> --playwright`: a real server, database and
  browser with synthetic files.
- `python scripts/dogfood/library_e2e.py --out <dir> --pg-bin <PostgreSQL bin>`: a folder of more than 200 synthetic files,
  imported twice with changes in between, in a real browser.
- `tests/integration/test_project_knowledge_isolation_postgres.py`: what a second project must not learn.
