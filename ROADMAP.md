# PADOS Roadmap

State: `PADOS_DEVELOPMENT_IN_PROGRESS`. What is complete, partial or missing is recorded row by row only in the
[completion matrix](docs/completion/PADOS_MASTER_COMPLETION_MATRIX.md); the IDs here, such as A-48, are its rows. Where this page and the
matrix differ, the matrix is right. Risks and limits: the [residual register](docs/audits/PADOS_OPERABILITY_RESIDUAL_REGISTER.md).

The authority layer stays frozen (P7 Authority Baseline, `main@e550141`). New abilities are
[kinds of work](docs/product/WORK_KINDS.md) around it.

## Done in software

Done means: the code is there, it is connected, and tests pass. It does not mean that somebody tried it with the real device or
service; that is the last section.

| Area | Done |
|---|---|
| Work | Goals, tasks, dependencies, plans, schedules, Today, work map, research campaigns, a new plan after a failed run |
| Kinds of work | Summaries, 8D and A3 reports, data analysis, Word, PowerPoint and Excel files, DXF drawings, project checks in a sandbox, Python outline, language servers, evidence packs |
| Knowledge and memory | Folder import, versions, search by words and by meaning, scans through PDFium and Tesseract, cancelling an import, Obsidian export and import |
| Models | Ollama and llama.cpp, download, measuring and registering from the page, AI Chat with pictures and documents, Exclusive Inference Mode, cloud models by offer and approval |
| Second computer | Join code, pinned certificate, one rule for each project, waiting for a lost device and fetching its result |
| Remote console | Setup by command, drafts from the phone, pause and cancel, accepting with a key |
| Programs around PADOS | Development factory, MCP in both directions, skills, `pados machine` |
| Safety | Contained document readers on Windows, the search model in a process of its own, encrypted transport to devices, keys in the key store of the system, encrypted backups, append-only identity audit |
| Installation | Windows setup program and ZIP with a private PostgreSQL, npm packages for Windows and Linux, update with a way back, restore and switch back |

## Open in software

| What | Row |
|---|---|
| The Windows setup program is accepted at `c00412e`. The final one is built from a later commit and needs the whole acceptance again | S-33, [checklist](docs/releases/WINDOWS_INSTALLER_RELEASE_CHECKLIST.md) |
| A portable mode that keeps the data beside the program | D-48 |
| PDF as an output format: needs a layout engine and an embedded Chinese font | C-38 |
| Labelled sample data for a public page; only useful after that page is activated | A-49 |
| Finding devices in the own network; today a person types the address once | D-31 |
| The model of search by meaning in a container on Windows | register, OWNER-NET |
| A boundary for network and files around the document readers on Linux | register, LINUX-READER |
| A MAC over the description that a device sends of itself | register, SH-N10 |

Smaller open points are in the residual register.

## The owner decides

With a recommendation for each question, in Traditional Chinese: [OWNER_DECISIONS.zh-TW.md](docs/completion/OWNER_DECISIONS.zh-TW.md).

| Question | Row |
|---|---|
| Is archiving a project enough, or should an empty one be deletable? | A-02 |
| Should paired browsers get different rights? | A-42 |
| Generic graph workspace, its routes, and other routes without a page: build a page, keep them for developers, or remove them? | A-16, A-59, B-25, C-13, C-57 |
| Should AI Chat use confirmed memories, and may it propose tool calls? | B-21, C-19 |
| Should a model reorder search results? Measured on 300 questions it made the order worse | B-09, D-10 |
| Code that no page, command or work reaches: finish or remove it? ([list](docs/architecture/UNREACHED_MODULES.md)) | C-11, C-12, C-26, C-30, C-51 to C-56, C-58, D-51 |
| A button that starts Exclusive Inference Mode; quantizing models; spreading work over many devices | D-27, D-29, D-44 |
| Signing in with the Windows account. Windows Hello already works as a key that accepts results, not as a way to sign in | S-09 |
| Product Loop: a withdrawn approval in the last instant before the commit; the content of files sent to a cloud agent | S-30, S-31 (R19-1, R19-2) |

## Needs something from outside

| What | Needs | Row |
|---|---|---|
| Publishing: signing, npm, GitHub release, review of rights | A certificate, accounts and a decision of the owner | S-47 |
| Merging into `main`; the security alerts there close afterwards | The owner | S-32 |
| GitHub Pages | The owner activates it | A-48 |
| Scans | Tesseract on the computer, and real scans to measure with | B-02 |
| Security key, Windows Hello, Entra ID, Google, ClamAV | Devices and accounts | S-08 |
| Enterprise gateway | Access to a real one | D-06 |
| Two computers, a phone, a mobile network | The devices | D-30, D-43 |
| GitHub issues and draft pull requests | One run against a real repository | C-33 |
| Pictures made by a model | A real image server | C-47 |
| REA, OpenMAIC, AI Scientist | The programs, and a decision about pull request #17 | C-46, C-49, C-50 |
| A model spread over several computers | A real cluster | D-45 |
| The 35B model of Exclusive Inference Mode | More memory | D-28 |
| macOS | A Mac | D-49, S-40 |

Runbooks: [external services](docs/operations/EXTERNAL_ACCEPTANCE_RUNBOOK.md),
[two computers](docs/operations/DEVICE_ACCEPTANCE_RUNBOOK.md).

## Earlier roadmaps

Dated plans are kept as records, not as plans: `docs/PADOS_PHASE_ROADMAP.md` and `docs/PADOS_MASTER_PLAN.md` (July 2026), `PLANS.md`
(October 2026), `docs/releases/PADOS_LOCAL_DOGFOOD_BASELINE_2026-11-14.md`, `docs/product/PRODUCT_ACCEPTANCE_REPORT_2026-11-16.md`
and `docs/releases/PADOS_CONVERGENCE_2026-12-23.md`.
