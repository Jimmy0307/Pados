# CHANGELOG

## Unreleased

### Checks of a project, Python outline, long plans

- New kind of work **Run this project's own checks**: a request names a command that the owner registered at the terminal with
  `pados project check add` (exact arguments, no shell). It runs only in the sandbox of the development factory, on a copy of
  the files of the last commit, without a network. The approval shows the exact command and the commit; when either changed
  afterwards, the step is refused. Without a working sandbox nothing runs and the reason is shown.
- **Keys of cloud models in the Windows Credential Manager**: `pados provider-key set NAME --for ADDRESS`, `rotate`, `list`, `delete`.
  A saved key goes only to the address it was saved for. The key is typed
  at the terminal, is not shown, and is in no file, page, log, backup or export. A provider still names its key; an environment
  variable with that name comes first. On Linux the commands refuse and the environment variable is the way.
- `pados abilities`: one list of what PADOS can do now (kinds of work, skills, MCP tools, models), read from the registries that decide it.
- `pados goal list | show | add`, `pados schedule list | show | pause | resume`, `pados research list | show`. Confirming, approving and
  accepting stay in the Control Center.
- `pados connectivity configure | show`, and one default place for the connectivity file and the list of machines. `pados machine list`
  no longer stops with `PADOS_MACHINES_CONFIG_REQUIRED`.
- The settings `PADOS_EMBED_PROVIDER` and `PADOS_EMBED_MODEL` are gone: they were shown and changed nothing. PADOS now shows the
  installed model of the search by meaning. A line with the old names in a configuration file is ignored.
- `pados storage records` and `pados storage delete-records KIND`: old records of the connection history, of the last checks of compute
  nodes and of Herdr can be deleted after their retention window, with a preview and the typed name. Each deletion is recorded in a file
  that no command deletes, before it happens; a file that PADOS did not write is refused. Evidence, receipts, approvals and
  audit records are refused.
- Ordering search results again with the installed model was measured on a public set of 300 Chinese questions. It made the order
  worse (right document first: 0.893 instead of 0.947), so the reranker stays in SHADOW.
- `docs/architecture/UNREACHED_MODULES.md` lists the code that no page, command or work reaches, and a test keeps the list true. README
  and ROADMAP no longer present Capability Pack V1 as the way to add abilities.
- New kind of work **A3 problem solving report**: like the 8D report, from facts a person enters; what is missing stays open.
- New kind of work **Evidence pack**: facts with a quote whose place in the exact document version is checked, and facts that
  say different things about one topic. A quote counts only as whole words and whole numbers, and not when a negation stands directly
  before it; the report shows the words around it. It uses no AI and never decides which source is right.
- **Security, programs of this computer:** on Windows, PADOS looked for `codex`, `claude`, `nvidia-smi`, `docker`, `git`, `ssh` and the
  PostgreSQL programs in the current folder first, so a file of that name in a project ran when PADOS was used inside it (for example
  by `pados worker list`). Only absolute entries of the PATH count now, and a test reads the source for new places. Agents get a PATH
  without the project's folders.
- The commands `ruff_check` and `pytest_targeted` no longer run directly on this computer, where they ran code of the project. The
  kind of work "Run this project's own checks" does that in the sandbox.
- New kind of work **List the classes and functions of Python files**: reads the project folder, runs nothing.
- **Changed:** the report of exact quotes finds whole words and numbers only: `part` no longer finds `parts`. It has version 3; a
  request approved for the earlier version has to be asked again.
- **Security, development factory:** PADOS started the Python of the project's environment outside the sandbox to ask where it lies.
  A `.pth` file, `sitecustomize.py` or a prepared interpreter in the project could run code there. It is no longer started: PADOS
  reads `pyvenv.cfg`. Programs that lie in the project folder are not started outside the sandbox either, and settings of the
  repository that name commands (merge drivers, filters, hooks, fsmonitor, `core.sshCommand`) are overridden. **Changed:** the Python
  of the Microsoft Store and pyenv switchers are refused with `PLAN_PYTHON_UNUSABLE`; name an installed Python.
- **Changed:** a plan with up to 40 steps no longer has to fit 2,000 characters. A long plan is kept whole with its goal; the
  request names it by id and digest, the approval still covers the complete content, and the page shows all of it.
- **Changed:** the address of another computer is refused when a model connection is added or enabled, with the way that works
  (a compute node on that computer). Before, it could be saved and every call was refused.
- **Changed:** Codex and Claude Code are no longer listed as workers of work requests, which always refused them. They are
  listed as programs of the development factory.

### Development factory, suggested tasks and memories in work

- New page **Development factory**: write a plan from words with the local model or by hand, edit it, ask for approval; follow a
  run with its checks, review findings, receipts and change; start an approved run, stop it, discard it. Approvals and
  decisions stay at a terminal and the page shows the command: `pados factory approve` is new.
- A run started from the page works in its own process, survives the page and goes on after a restart of the server.
- `pados factory pr RUN` opens a **draft** pull request through the installed `gh` after a typed confirmation. It never merges,
  forces or writes to the default branch.
- The factory reads the project's level and state again before every call of a worker or reviewer and before a push. A project
  that was raised, archived or deleted, or a database that does not answer, stops the run without sending anything; it can go
  on later. **Changed:** `pados factory start`, `run` and `pr` therefore need the database.
- **Suggest tasks** on a goal: the local model proposes tasks, kinds and dependencies. Only the rows that you choose are saved.
- **Changed:** steps that use a model get the confirmed memories that fit the task instead of only the 12 newest, and memories
  of the kind "procedure" too. The run lists what its model was given and offers the memory candidate of an accepted result.
- **Changed:** plan and agent text is shown with every invisible or reordering character as an escape, in the terminal and on
  the page.

### Search by meaning

- An installed PADOS can now search project knowledge by meaning, in Traditional Chinese and English:
  `pados model embedding status | install | remove`. The engine and the model are an optional download of 344 MiB on Windows
  (358 MiB on Linux), not part of the package. The command shows files, sizes, sources and licences and asks first. It
  downloads only pinned files, checks their SHA-256, goes on after an interruption, and also installs from a folder.
- The model is now `snowflake-arctic-embed-m-v2.0` (Apache-2.0) instead of an English-only one. **Existing vectors are not
  used any more:** install the new model and choose Reindex. The Knowledge page offers it. No database migration.
- A model that fails during a search no longer ends it with an error; the search goes on by keyword and says why. A search
  no longer waits for a whole import that is being indexed.
### Schedules and research

- **Schedules** page: ask for the same work again at a time (once, daily, weekly, with a time zone) or when a document gets a
  new version. A schedule only asks; every request needs its own approval and then starts by itself. At most one request of
  a schedule waits; an unanswered one closes after the chosen hours. Migration `20261224_0027_schedules` (additive), setting
  `PADOS_SCHEDULES_ENABLED` (default `true`). Today, Live runs and Waiting for me show scheduled requests.
- **Research** page: a question with hypotheses, exact document versions, a step budget and stop rules. Four work kinds find
  passages, check quotes word for word, compare hypotheses and write a report. A citation without a checked source never
  reaches the report. Experiments are not run. See `docs/product/SCHEDULES_AND_RESEARCH.md`.
- **Changed:** starting a request while another run of the project is unfinished answers `PROJECT_HAS_ACTIVE_RUN` (409)
  instead of an internal error.

### Analysis, charts and Office files

- New kinds of work, each with approval and real files: **DEMATEL**, **DRSA** decision rules, **fuzzy cognitive map**, **data
  summary with charts**, **quotes from documents**, and text or tables as **Word, PowerPoint and Excel** files. A table is an
  imported Excel or CSV document, or pasted from a spreadsheet. A missing or unreadable value is named by its cell, for a
  pasted table before the approval; nothing is filled in. No PDF: see `docs/product/WORK_KINDS.md`.
- **PowerPoint import** into the project knowledge, with the slide number as the place and speaker notes labelled.
- Files of a run open in the file viewer: reports, tables and charts. Office files can be saved.
- **Fixed:** an imported CSV with empty cells was refused or read as uncertain when it was turned into a table.
- **Fixed:** starting work while another run of the project was unfinished gave an internal error. It says now that the
  other run must be finished or cancelled first.
- **Tables are read exactly.** An import now also keeps the cells of Excel and CSV files and the lines of text and Markdown,
  next to the search text. Import a file from before this version once more before you use it for a table or an Office file;
  PADOS asks for it. `0,5` is not a number, and a `1,234` that can be read in two ways is refused with its cell.
- A run that made files but has a remark can be closed as seen. Its files stay, it does not count as completed, and the next run
  of the project can start.
- **Fixed:** a fuzzy cognitive map that settles in ever smaller swings was called a cycle (method version 4).
- `markdown-it-py` (MIT, already installed through another package) is now a direct dependency.

### Memory and Obsidian

- An accepted result proposes one memory with its evidence (result, run, receipts). It is a candidate: a person confirms it. A
  failure does not affect the acceptance; the result is listed on the memory page and can be proposed again.
- **Memory** page (zh-TW and English): filter, search, evidence and history, notes, replacements, decisions, decline. Confirming,
  retiring and answering a decision need the control token.
- Memory search finds Chinese text, for people and for the context of workers.
- A memory whose source file, evidence file or accepted result changed is marked STALE when it is read or checked.
- **Obsidian** page: a project as linked notes, as a ZIP or in the folder `PADOS_OBSIDIAN_VAULT`
  (`PADOS_OBSIDIAN_MAX_CLASSIFICATION`, default `INTERNAL`). Edits come back as proposals only, with a preview and conflict detection.
- **Fixed:** the Obsidian plugin could not load: its built file contained TypeScript. It now refreshes the notes, lists open
  decisions and submits work requests. See `docs/product/MEMORY_AND_OBSIDIAN_GUIDE_zh-TW.md`.

### Knowledge search and AI Chat

- **Fixed:** knowledge search read only the first 24 terms of a question, so a long question lost its end; in Chinese that
  was after about 25 characters. The rarest words are used now, and a large project ranks before it cuts to 2,000
  passages. For 12 long Chinese questions the right section is now always in the first three results, and first for 0.83 of
  them with the new model (before: 0.17). Passages with equal scores keep the same order after a new import.
- A follow-up question in AI Chat is searched together with the question before it. Sources from the knowledge base open
  their passage, and documents of the knowledge base can be chosen as context.
- A long or full conversation can go on in a new one with a summary by the selected local model, which you read and change
  first, or with the last questions and answers without a model. New routes:
  `POST /control/chat/conversations/{id}/continue` and `.../summary`.
- **Fixed:** the local-model step of a worker cut its input in the middle of JSON. It leaves out whole items now, by the
  window of the model, and says how many. Graph context shortens a text that is too long instead of dropping it.

### Planning

- Tasks have a start date, a due date, a priority, a milestone and an owner name; goals have dates. Migration
  `20261224_0025_planning` (additive). "Overdue" is computed and never stored.
- New pages: **Today** (all projects, with a suggested order by fixed, stated rules), **Board** (columns are the real task
  states; only a move the service makes is offered, any other says why), **Timeline** (chart and table, with dates that
  contradict each other) and **Search** (names of projects, goals, tasks, documents, results and memories).
- Goals and tasks can wait for, or be related to, those of another goal or project. Circles are refused across projects. A
  project of a higher classification shows no name on the other side.
- Projects can be renamed, archived and restored. An archived project refuses changes to its goals, tasks and plans.
- A project's plan can be exported as JSON and imported after a preview, as drafts and without execution state. Tasks can
  be exported as CSV that runs no formulas.

### AI runtimes, cost and cloud

- **Exclusive Inference Mode can be used.** While a session runs, its model is the connection `exclusive-session`; it can be
  measured, registered and authorized like every local model and then used in AI Chat and governed tasks. Every other model
  call stays refused. The Models page shows the check, what would be paused and the exact command; it cannot start a session.
- **Monthly spending limit** per gateway, checked before each call and shared by all PADOS processes. A gateway with a limit
  but no price gets no calls.
- **Model suggestion** in AI Chat with its reasons. Governed tasks choose the most suitable authorized model instead of the
  first, and change once to another local one when the first fails before it answers.
- **Cloud offer** in AI Chat when no local model can answer: address, what leaves, level, cost and limit. Each question needs
  your approval and leaves an audit record.
- **Add a cloud API** in the OpenAI format without writing a contract file. PADOS takes the name of the key's variable only.
- **Changed:** AI Chat never preselects a gateway. Claude Code and Codex are shown as found but without work requests. The
  unused adapters `providers/claude_adapter.py` and `providers/codex_adapter.py` were removed.
### Control Center

- It opens on **goals and tasks** instead of the document workspace, which is now a page of the **Advanced** group.
- **Every page has an address** (`#/goals?project=…&goal=…`): reload, back and forward keep the page, and a link can point to a
  project, goal, run or document. Text that was not sent is not lost without a question.
- **Navigation by task**: planning, decisions and runs, knowledge, AI, settings and state. Overviews and single-step pages that
  repeat a function of another page are folded under Advanced; none was removed.
- **First steps**: a checklist computed from the server's state (paired, project, document, measured model, goal). It can be hidden.
- **States in words**, in both languages, with the code in the tooltip, and dates in the language of the page.
- **File viewer** for run evidence, project Markdown and staged PDFs: text, Markdown, JSON, CSV, images and PDF (drawn by the bundled
  `pdfjs-dist`; links and scripts do nothing), other types as a download. Two new read routes, which a paired browser may call:
  `GET /control/jobs/{job_id}/artifacts/{artifact_type}/file` and `GET /api/corpus/batches/{batch_id}/file`. Both check the
  recorded SHA-256; a worker's handoff and artifacts that look like they hold a secret are refused.
- **Pair another browser** from the page with the control token, typed for that one request. A paired session still cannot
  create pairing codes.
- **Accessibility**: skip link, focus and title follow the page, dialogs keep and return the focus and close with Escape, search
  boxes keep the focus while results load. Light and dark colours are checked for WCAG AA contrast; the light theme is no
  longer an inverted dark theme. New development dependency `axe-core` checks every page.
### Runs without an open page, and more kinds of work (branch `inc3/execution-path`)

- A run that you approved and started goes on in the server when the browser is closed, and after a restart. The page only
  shows it. The server approves nothing and stops for a decision, a pause, a cancel or a limit. The monitor and
  `/health/ready` show its state. `PADOS_STEP_DRIVER_ENABLED=false` turns it off.
- Cancel ends a running command or model call. Temporary failures of a plan's steps are retried within a limit.
- **Fixed:** an approved work request was lost when its page was closed. It can now be opened, started or asked for again
  from the project, the decisions and Problems & recovery.
- New kinds of work for requests and tasks: documents to Markdown, spreadsheet to CSV, 8D report. Each makes files with a
  SHA-256 that can be read and saved on the run's page. Packs can register more: `docs/product/WORK_KINDS.md`.
- A summary can use imported project documents, bound to the approved version.
- A goal shows its progress, and you can mark it achieved or partly achieved. PADOS never does.
- **Fixed:** "New work request" made a request that nothing could run. It now opens the working path.
- Work requests: the web no longer builds the plan. `POST /control/projects/{id}/work-requests` does, on the server.
- Migration `20261224_0026` (one column with a default).

### Installed package

- **Fixed:** an installation had no proof database, so no plan could be submitted, approved or run. `pados init` now makes
  and migrates `<name>_proof` as well. For an earlier installation see `PROOF_DB_UNCONFIGURED` in
  `docs/install/TROUBLESHOOTING.md`.
- `pados device | model | runtime | memory | project | exclusive | factory | ...` now work in an installation.
- **Fixed:** an installation wrote artifacts, pairings, model connections and saved settings into the program directory of
  its version. They were out of reach after an update, and `pados uninstall --apply` removed them. They are in
  `PADOS_HOME/data` now, and `uninstall` refuses while such files of an earlier version exist (`OWNER_FILES_IN_RUNTIME`).
- **Fixed:** the settings page could not change the log level of an installation.
- **Security review, second round.** Content of a removed document keeps its level in the project folder until it is
  imported again. A chat question that waited is checked again right before it is sent (`CHAT_SOURCES_CHANGED`). A model
  server counts as ready only if the program that answers is the one PADOS started, and stopping it also ends programs
  that it starts at the last moment.
- **External integrations** (外部整合) page and `GET /control/integrations`, read only: what is configured, missing or refused
  for Entra ID, Google, the enterprise gateway, WebAuthn, ClamAV, private documents and model APIs, what each was tested
  with, and configuration templates.
- `scripts/acceptance/external_acceptance.py` and `docs/operations/EXTERNAL_ACCEPTANCE_RUNBOOK.md`: your own acceptance of a
  real service, with an evidence file. A stand-in can only end as `SIMULATED_PASS`.
- **Security review, third round.** A restored database never goes on naming a folder of the original installation, also
  when that folder was empty. Places in a backup manifest cannot leave the restored files. Installations with a very long
  database name can be restored. A gateway call is checked before every retry, and an answer that is kept in the history
  still depends on the sources of answers that were dropped. Staged uploads belong to this account only.
- **Security review, fourth round.** A backup that could not be restored is never called created; folder names with unusual
  spaces work. PADOS starts model servers at `127.0.0.1` only. A conversation takes about 200 questions, then a new one starts.
- **Fixed (Linux):** a program that a model server started just before it was stopped could stay running, and the launcher
  said "stopped" before the programs had ended.
- **Fixed:** Mission Control showed WARNING for "degraded" and "blocked" when neither was the case, the dashboard said "no events"
  while it was loading them, and events without a status were called UNKNOWN. Two pages were too wide on a phone.
- The Control Center has its own title instead of the title of the document workspace.
- The package builder refuses web pages that were built for another address (they would be blank).
- A proposed project decision can be answered in the terminal: `pados memory decision-answer`.
- **Fixed:** a form that was sent again after a change was refused as a conflict for as long as the page was open.
- **Fixed:** backups did not contain the project folders that PADOS makes, and a restored installation looked for evidence
  and projects at the paths of the old computer. Both are restored now, the databases name the new places, and
  `pados restore` prints the settings to use.
- Core no longer imports capability packs. Project knowledge gets OCR, Office reading and the local model through a typed
  port that the packs register as an entry point (`pados.knowledge_tools`). **In a source checkout, run `pip install -e .`
  again**; until then Word, Excel, CSV and scans answer `KNOWLEDGE_TOOLS_NOT_INSTALLED` and search works by keyword.
- `pados init --browser-pairing`. A `.env` in the current directory no longer affects an installation.

### MCP, skills and external runtimes

- `pados mcp serve` lets Claude Code, Codex or an IDE read projects, goals, tasks, open decisions and knowledge with evidence ids,
  and submit task drafts that a person reviews. Each program gets its own token (`pados mcp client add, list, revoke`) for named
  projects, up to a data level (default `PUBLIC`, never `RESTRICTED`), with an end date. Every call is in the event log.
- `pados mcp server | tool | step`: PADOS can call one tool of an MCP server that you registered. The tool is approved with its
  exact description and schemas, each call needs its own approval in the Control Center, and the server runs in a container.
  PADOS cannot keep a server from reading your files or using the network.
- `pados skill`: reviewed Markdown instructions that a development factory plan may choose by digest.
- `pados external`: turns on the REA and OpenMAIC adapters. They were tested with stand-ins only (`NOT_LIVE_VALIDATED`).
- New page **Extensions** (擴充功能) and `GET /control/extensions`, read only. Guide: `docs/capability/MCP_SKILLS_AND_RUNTIMES.md`.
- **Security review.** Skills with any character that draws nothing are refused (variation selectors, fillers), and the terminal
  shows such characters escaped. MCP clients get a fixed title for an open approval, never its text. Compressed answers of MCP
  servers and of OpenMAIC are refused. A step stops when the project's data level changed after it was proposed. Network paths in
  a server's command are refused, and files named as `--name=file` are pinned. `mcp server enable`, `external enable` and
  `external learn` need a person at the terminal. The browser's approval dialog says when it shows only part of the text.
- No new dependency and no database change. Backups do not contain the new settings (`PADOS_EXTENSIONS_DIR`) yet.

### Security review fixes

- Document text of the corpus routes needs the control token or a paired browser; pages without a credential answer only to
  a loopback `Host`. The table explorer no longer shows conversations or sign-in records.
- AI Chat checks again whether the sources of earlier answers may still be sent.
- **Fixed:** loggers created while PADOS starts did not redact secrets and ignored the log level.
- Development factory and model servers: see `docs/security/DEVELOPMENT_FACTORY_SECURITY_REVIEW_2026-12-23.md`.

### Review fixes (branch `inc2/review-fixes`)

- AI Chat: a call that never reached a model leaves no usage record, and a call without an answer has unknown tokens and
  no cost. Saved conversations stay readable while the models cannot be listed.
- Problems & recovery: an unfinished factory run is "not finished, state unknown" and is not counted as a problem; failed
  jobs leave the list after 14 days; a shortened list says so.
- Stopping PADOS no longer waits for document imports; unfinished ones are reported as interrupted and can be retried.
- Backups include the settings saved on the settings page (`owner-settings/settings.json`). Older backups still restore.
- Restore gives PostgreSQL only bytes that were checked, also when the backup is exchanged while it runs. A readable backup
  needs space for a second copy of its largest dump during the restore.
- Moving a backup to cold storage makes the copy durable, checks the original again and deletes only the files of the
  preview. `COPIED_ORIGINAL_KEPT` now has a `reason`. Junctions are no longer taken for backups.
- `python -m pados.install backup` refuses while the PADOS API answers (`SERVICES_RUNNING`), also in a checkout. Passphrase
  changes and moves of one backup exclude each other (`BACKUP_BUSY`).
- On Windows the recovery key file is readable by your account only, whatever the folder allows.
- Sign-in records: a new spool file and batch survive a power loss, a link in their place is refused, and only the short hash
  of a session is ever written.
- The traceback of a server that fails is redacted in the launcher's file as well. Storage cleanup no longer removes the empty
  folder of a restore that is just starting.

### Project knowledge

- New page "Knowledge" for a project: import PDF, Markdown, text, HTML, Word, Excel, CSV and JSON, search with evidence that
  opens the page, lines, cells or JSON path, versions, relationships, reindex, and removal with a preview. Pictures and
  scans need a Tesseract that you install; OCR ran live on Linux only.
- One document may belong to several projects. Content is stored once; each project has its own title, tags, notes,
  level and versions, and cannot learn that another project has the same content.
- **Migration `20261223_0021` on the corpus database.** Run `python -m pados.install migrate` and make a backup first.
  The downgrade refuses when it would lose data.
- **Changed API:** `/api/corpus/documents/{id}`, its `/versions` and `/pages/{n}`, and `/api/corpus/evidence/{id}` need
  `project_id`.
- New settings `PADOS_KNOWLEDGE_*`. Formats, limits, error codes and measured search quality:
  `docs/product/KNOWLEDGE_BASE.md`.

### Operational management (branch `inc2/ops`)

- `pados backup --encrypt [--recovery-key]`: one file that only the owner's passphrase or recovery key opens (Argon2id,
  AES-256-GCM). `--change-passphrase`; old unencrypted backups still restore. New dependency: `cryptography`.
- 維運 (Operations) page and `/control/operations/*`: health, storage per project, cleanup preview, backups, logs, metrics
  and sign-in records. Deleting needs the control token; a paired browser sees the command.
- `pados storage cleanup | move-backup`; `pados doctor` names interrupted updates, restores and backups, full disks and
  damaged files.
- Sign-ins, refusals and revocations are recorded in the append-only table `identity_audit_events` (migration
  `20261223_0023`).
- Every log is limited in size and number (`PADOS_LOG_DIR`, `PADOS_LOG_MAX_BYTES`, `PADOS_LOG_FILES`). Secrets are removed
  in one place for logs, errors, metrics and diagnostics.
- `GET /remote/v1/health`, checks of the learning files, a Grafana dashboard, and
  `scripts/release/observability_check.py`, which runs the real promtool and Prometheus.
- Fixed: a database password with URL characters such as `@` or `/` did not work. Metric counters above a million were
  rounded. `scripts/start.ps1` started the API without the start-up refusals
  of `pados serve`. Removed: `scripts/package_release.ps1`, which nothing called.

### AI runtimes, model management and AI Chat (branch `inc2/runtime`)

- **AI Chat** in the Control Center: conversations about a project with a model authorized for it, streamed, with stop,
  reload, ask again, project documents as context, checked references and a usage record per answer. Answers are
  unverified model output; the chat cannot start work. "Create a work request" opens a draft for the person.
- **Models** page and `pados model measure`: any discovered local model can be measured; the page shows the exact next
  step. Authorizing still needs a person at the terminal. New `pados model authorize-gateway`.
- llama.cpp and OpenAI-compatible servers are governed runtimes. `pados runtime configure | start | stop | status` runs
  a llama.cpp server; PADOS stops only what it started.
- Connections can be added and removed in the Control Center (control token only; removal is refused while in use).
- Model calls reserve the GPU across processes, with a bounded queue. New settings `PADOS_MODEL_QUEUE_LENGTH`,
  `PADOS_MODEL_QUEUE_WAIT_SECONDS`, `PADOS_CHAT_TIMEOUT_SECONDS`.
- **AI capacity & usage** page. A cost appears only for a price that you entered.
- Exclusive Inference Mode accepts split GGUF files, verifies every part, and refuses a model that does not fit into the
  available memory (`MODEL_DOES_NOT_FIT`).
- Operational database migration `20261223_0022` (additive). Back up that database, then run
  `alembic upgrade 20261223_0022` on it before the first start.

### Final convergence sprint 2026-12-23 (branch `feat/final-convergence-sprint-20261223`)

- The daily work loop in the Control Center: goals, tasks, subtasks and dependencies, plan and run, an interactive work
  map, live runs, one queue for every waiting decision, recovery, and settings, with grouped navigation (a menu button
  on a phone). Migration `20261223_0024` adds the task drafts. New setting `PADOS_SETTINGS_FILE`: a file for five
  settings the owner may change on the page; it ranks below the environment and above `.env`. The page language and a
  dark or light theme are now kept in the browser. Guide: `docs/product/WORK_MANAGEMENT_GUIDE_zh-TW.md`.
- Development factory (`pados factory draft | show | start | run | status | decide`): a local model drafts a plan, a
  person approves it, Codex and Claude Code work and review each other, checks run in a sandbox, HIGH risk results wait
  for a person. Never merges or pushes. Two independent security reviews; all findings above "low" are fixed.
- Local AI in the Control Center: "Summarize a text" runs the authorized local model and shows an unverified draft that
  cannot be submitted for acceptance. New `pados model list | register | authorize | revoke`; authorizing needs a person
  at a terminal. The model prompt now carries the text of the approved request (it only had the step title).
- Files capability pack: governed reading of Office, spreadsheet, code and Git data (`docs/packs/files/`).
- Local runtime: a circuit breaker per Ollama endpoint (`LOCAL_RUNTIME_CIRCUIT_OPEN`), and answers to a constrained JSON
  request are validated against their schema.
- Remote: the `malware_scanner` setting was accepted and ignored. It now runs ClamAV, and an unsupported value or a scan
  without a verdict is refused.
- Restoring a backup set works when the PostgreSQL client programs are 17 or newer and the server is older (found by
  the hosted CI: client 18, server 16).
- `/health/ready` reports whether each configured optional projection loads (component C17). Prometheus alert rules in
  `deploy/observability/pados-alerts.yml`, not yet loaded by a real Prometheus.
- Linux launcher `scripts/linux/start-pados.sh`; a CycloneDX SBOM in every npm runtime package.
- Dependencies: pypdf 7 and fastembed 0.10 are allowed (the content of PR #40 and #41). The locks move to pypdf
  7.4.2, vite 7.3.8, vitest 4.1.12 and jsdom 29.1.1, for the alerts listed in the security register.
- New setting `PADOS_PRODUCT_LOOP_CODEX_UNELEVATED_SANDBOX` (off): lets the product loop's Codex write its workspace on
  Windows, with the disclosed limits of that sandbox.
- Earlier commits of this sprint: Job Object isolation for OCR and PDF workers, Windows SID operators, lease renewal,
  transient corpus retry, exclusive inference mode, reranker in SHADOW, product backup and restore scripts.

### Windows launcher, zh-TW operating guide and product acceptance report (docs PR on the #35–#38 stack)

- `scripts/windows/Start-PADOS.ps1` (and `Start-PADOS.cmd`), Windows PowerShell 5.1:
  - finds the checkout and checks the venv, npm, `web\node_modules`, `.env`, PostgreSQL reachability and free ports,
    printing the exact one-line fix for each problem;
  - starts `pados serve` and the Vite dev server, with logs in `runtime\logs\` and PIDs in
    `runtime\local\pados-launcher.json`, waits for `/health/ready`, opens `/operator.html` and prints the pairing
    command;
  - `-Status`, `-Stop` (stops only processes it started, checking PID and start time) and `-DryRun`;
  - never runs `pados init` and never edits `.env` or a database;
  - ready means each port is held by the launcher's own child (or a descendant) and `/health/ready` returns a
    PADOS readiness report (`pados.health.v1`); any failure or Ctrl+C during the start stops what was started;
    only closed codes from logs and health answers are printed;
  - Pester tests in `tests/launcher/Start-PADOS.Windows.Tests.ps1`: 34 passed (review fixes included).
- `docs/product/OPERATING_GUIDE_zh-TW.md`: from first start to rollback, with real UI labels, a plain-language entry for
  every common error code, and SYNTHETIC / LIVE / NOT_LIVE_VALIDATED marked per feature.
- `docs/product/PRODUCT_ACCEPTANCE_REPORT_2026-11-16.md`: acceptance items A1–A4, B1–B4, C1–C5, D, E and F1–F5 with
  status and evidence; the final validation section is still open.
- Architecture diagram `docs/architecture/public/product-convergence-2026-11-16.mmd`. Security register additions for
  identity, providers, the gateway and the launcher.

### AI providers and enterprise gateway adapter (draft PR #38)

- AI 模型與連線 (Providers) page and `/control/providers`: reachability and governed use (measured and authorized) are
  shown separately. The owner setup file holds env-var names only and can only narrow. Sessions may read, diagnose,
  enable and disable; `PUT` is token-only.
- `enterprise_gateway` compute-node backend, with these statuses:
  - ADAPTER_READY;
  - SIMULATED_E2E_PASS (15/15);
  - **ENTERPRISE_LIVE_NOT_VALIDATED**.
- A real governed local model run passed: `qwen3:8b` on Ollama 0.40.16, re-measured, with a temporary explicit
  authorization.

### Product work loop in the Control Center (draft PR #36)

- In zh-TW: create a project with a name only; Markdown documents; request → deterministic plan → approval → TaskLoop →
  Evidence → ResultCandidate waiting for the WebAuthn step-up.
- New routes: `POST /control/projects`, the project documents routes, `GET /control/projects/{id}/work` and the bounded
  evidence content. No migration.

### Work Map and Resources (Control Center, read-only)

- 工作心智圖 (Work Map): Project → Goal → Task → Subtask → Execution → Evidence → Decision as a mind map or list, from
  `GET /control/projects/{id}/work-map` (PROJECTION ONLY). New work still goes through the work-request and approval
  routes.
- 資源與儲存 (Resources): `GET /control/resources` measures RAM, model memory (configured loopback runtime only),
  PostgreSQL, documents, cache, evidence, execution growth, tokens and execution time, each with source, unit, time and
  MEASURED/UNKNOWN; storage budget (optional `PADOS_STORAGE_POLICY`) and a cleanup plan preview that never selects
  evidence, decisions, audit records or unique copies and never executes. See
  `docs/architecture/WORK_MAP_AND_RESOURCES_V1.md`.

### Unified Identity & Session v1 (feature flag, off by default)

- One-time device pairing (`pados device pair`) and server-side HttpOnly sessions for the Local Control Center, so a
  paired browser no longer needs the control token on reload. Since the security closure (A2) the session has less than
  the control-token authority: an allowlist of Control Center routes, with everything else `SESSION_SCOPE_DENIED`. It
  never decides result acceptance (WebAuthn step-up unchanged). The store is owner-only from creation (A3), and there is
  an SSO section in the UI (A4, validated synthetic only).
- OIDC sign-in adapter (Microsoft Entra ID, Google, generic; Authorization Code + PKCE, state, nonce, RS256) with
  PADOS actor and project-role bindings. **NOT_LIVE_VALIDATED** against real tenants.
- Flags, rollback, threat model and tests: `docs/identity/` (`RELEASE_NOTES_IDENTITY_V1.md`, `THREAT_MODEL.md`,
  `SECURITY_TESTS.md`).

### 2026-11-14 release baseline (local-supervised dogfood; production NOT_READY)

- PR #26: the PR #20 to #25 stack lands on `main` as merge commit `1fd5608` (tree identical to the validated RC `202df5c`). Owner-authorized; human code review of the cumulative diff not performed.
- PR #27: result-acceptance step-up guard and other existence probes resolve on the `search_path` (N-1).
- PR #28: vite 7.3.7, source-map-js 1.2.2 (dev toolchain).
- PR #29: `pados init` writes `.env` and the control token owner-only from creation (atomic replace).
- PR #30: certifi 2026.10.23 (critical emSign advisory), Mako 1.4.3.
- PR #31: security register for CodeQL and Dependabot alerts.
- PR #32: pypdf 6.21.4; untrusted PDFs parsed in a bounded isolated worker (P2-11).
- PR #33: OS-enforced isolation for the opt-in model worker (Windows Job Object; Linux RLIMIT_AS and seccomp). Still disabled by default.
- Release baseline, residual register and owner decisions: `docs/releases/PADOS_LOCAL_DOGFOOD_BASELINE_2026-11-14.md`.
- Final engineering report: `docs/releases/PADOS_FINAL_ENGINEERING_REPORT_2026-11.md`.

- Document Intelligence packs (PR #24, stacked on #22). Pinned local embedding (bge-small-en-v1.5) and
  cross-encoder (ms-marco-MiniLM-L-6-v2) engines via the optional `document-intelligence` extra. Governed
  `PASSAGE_RETRIEVAL_DENSE`, `PASSAGE_RANK_FUSION`, `PASSAGE_RERANK_CROSS_ENCODER` and `PASSAGE_EVIDENCE_PACK`
  stages, with templates from PDF or `ocr.document/v1` to evidence, and from evidence to a grounded
  ResultCandidate. Added an operator model-fetch script, a synthetic benchmark (`BENCHMARK_2026-11-14.md`) and
  residuals DI-1 to DI-10.

- Imported governing specification.
- Added P0 application skeleton, governance docs, Docker Compose, scripts, migrations, tests, and validation evidence.

