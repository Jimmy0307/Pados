<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<!-- Made by scripts/release/render_architecture_views.py. Change the JSON files, not this page. -->
# PADOS architecture in eleven views

Each view answers one question. The pictures show what the code does; where an older document says something else, the
code and these views count. Each picture follows the light or dark setting of your system and prints in light colours.

What is true in every view:

- PostgreSQL holds the authoritative state. The web page, Markdown and Obsidian show it.
- What a model answers is not a fact.
- A finished run is not an accepted result.
- Installed is not authorized.
- A cloud model needs its own approval for each question.

A dashed border marks a part that is optional, off by default or not tried live. The words in the box say which.

To change a view, edit its JSON file, also when a file that it names moves. Then draw it again:
`python scripts/release/render_architecture_views.py ARCHIFY_DIR VIEW`. ARCHIFY_DIR is an unpacked release of
[Archify](https://github.com/tt-a1i/archify) 3.4.0, which PADOS does not contain. Its licence: [ARCHIFY_LICENSE.txt](ARCHIFY_LICENSE.txt).

1. [System](#system): Which programs make up PADOS, and what does each of them talk to?
2. [Component](#component): Which parts does the PADOS server have, and which part uses which?
3. [Data flow](#data-flow): Where does information come from, where is it kept, and where is it only shown?
4. [Agent execution](#agent-execution): What happens between a task and a finished run, and how does the development factory differ?
5. [Model routing](#model-routing): How does PADOS choose the model for a prompt, and when may a cloud model be used?
6. [Governance](#governance): Who decides what, and when is a result accepted?
7. [Distributed execution](#distributed-execution): How do a phone and a second computer take part, and what do they never decide?
8. [Context management](#context-management): What does a model get to read, and what happens with text that does not fit?
9. [Deployment](#deployment): Which processes and folders are there on a computer that runs PADOS?
10. [Installation](#installation): How does PADOS get on a computer, and what happens in an update that fails?
11. [Capability dependency](#capability-dependency): Which kinds of work are there, and what must be present before one can run?

## System

Which programs make up PADOS, and what does each of them talk to?

[![System](system.svg)](system.svg)

- PostgreSQL holds the authoritative state. The web page and the Obsidian folder show it; they do not own it.
- What a model answers is not a fact. It becomes a result only when a person accepts it.
- The server listens on 127.0.0.1 only. The Remote server is a separate process and starts only with its own configuration.
- Some acts exist only at the terminal, for example the authorization of a model. These commands use the database or the settings files directly.

<details><summary>Boxes and their files (source: <a href="system.json">system.json</a>)</summary>

| Box | What it is | Files |
| --- | --- | --- |
| Web page | React, in your browser | `web/src/main.tsx`, `web/src/control-center.tsx` |
| pados command | terminal of this computer | `packages/cli/bin/pados.js`, `src/pados/cli/main.py` |
| PostgreSQL | the authoritative state | `src/pados/db/engine.py`, `src/pados/config.py` |
| MCP server | for other AI programs; reads, writes only drafts; optional | `src/pados/mcp_server/host.py`, `src/pados/mcp_server/data.py` |
| Remote server | a second process; off by default | `src/pados/remote/serve.py`, `src/pados/remote/app.py` |
| Remote console | the page for a phone; off by default | `web/src/remote-main.tsx` |
| PADOS server | one FastAPI process, only for this computer | `src/pados/api/app.py`, `src/pados/install/serve.py` |
| Step processes | one for each approved step | `src/pados/worker/command.py`, `src/pados/work_kinds/runner.py` |
| Result files | checked by SHA-256 | `src/pados/control/artifact_files.py`, `src/pados/state_proof/object_store.py` |
| Obsidian folder | a Markdown copy; optional | `src/pados/vault/folder.py`, `src/pados/vault/notes.py` |
| Local models | Ollama, llama.cpp | `src/pados/providers/setup.py`, `src/pados/runtime_plane/calls.py` |
| Second computer | runs a model for you; optional, not tried live | `src/pados/compute_node/service.py`, `src/pados/compute_node/dispatch.py` |
| Cloud model | each question needs your approval; optional, simulated only | `src/pados/chat/cloud_offers.py`, `src/pados/compute_node/gateway.py` |
| Development factory | changes code on a branch; optional | `src/pados/factory_desk/supervisor.py`, `src/pados/dev_factory/runner.py` |
| Codex, Claude Code | get text, have no tools; optional | `src/pados/dev_factory/agents.py` |

</details>

## Component

Which parts does the PADOS server have, and which part uses which?

[![Component](component.svg)](component.svg)

- All parts run in one server process, except the kinds of work: each step is a child process.
- The step driver runs only the runs that a person started. It approves nothing.
- The Product Loop (src/pados/product_loop) is off by default, has no page and is not in this picture. Parts that no command reaches are listed in docs/architecture/UNREACHED_MODULES.md.

<details><summary>Boxes and their files (source: <a href="component.json">component.json</a>)</summary>

| Box | What it is | Files |
| --- | --- | --- |
| HTTP routes | what the pages and the terminal call | `src/pados/api/app.py`, `src/pados/api/project_surfaces.py`, `src/pados/control/product_routes.py` |
| Who may ask | control token or paired browser | `src/pados/api/app.py`, `src/pados/identity/scopes.py`, `src/pados/control/security.py` |
| Chat | answers; no tools, writes no work | `src/pados/chat/service.py`, `src/pados/chat/routes.py` |
| Project knowledge | import and search of documents | `src/pados/project_knowledge/service.py`, `src/pados/project_knowledge/search.py` |
| Memory | facts that a person confirmed | `src/pados/memory_desk/work.py`, `src/pados/memory/packet.py`, `src/pados/memory/service.py` |
| Work management | goals, tasks, frozen plans | `src/pados/work_management/plans.py`, `src/pados/work_management/launch.py` |
| Schedules | make requests; never start a run | `src/pados/schedules/runner.py`, `src/pados/schedules/firing.py` |
| Result acceptance | checks a finished run, waits for a person | `src/pados/loop/acceptance.py`, `src/pados/acceptance_keys/local.py` |
| Step driver | background; runs what a person started | `src/pados/step_driver/driver.py`, `src/pados/step_driver/background.py` |
| Task loop | state of each run, next step | `src/pados/loop/service.py`, `src/pados/loop/engine.py` |
| Worker | checks the approval, picks who works | `src/pados/worker/service.py`, `src/pados/worker/router.py` |
| Model runtime plane | plan, memory booking, limits, usage | `src/pados/runtime_plane/plan.py`, `src/pados/runtime_plane/calls.py`, `src/pados/runtime_plane/reservations.py` |
| Devices | sends model steps to a second computer; optional | `src/pados/worker/device_jobs.py`, `src/pados/compute_node/dispatch.py` |
| Kinds of work | each step in its own process | `src/pados/work_kinds/registry.py`, `src/pados/work_kinds/runner.py` |
| State proof | accepted versions and their audit chain | `src/pados/state_proof/service.py`, `src/pados/state_proof/audit_chain.py` |

</details>

## Data flow

Where does information come from, where is it kept, and where is it only shown?

[![Data flow](data-flow.svg)](data-flow.svg)

- The three databases are on one PostgreSQL server. They are the authoritative state.
- Dashed arrows are projections: they can be thrown away and made again.
- Text from a document or a model is data. It is never an instruction for PADOS.
- A step can also read passages from the corpus database: those that were fixed when you made the request.
- The backup covers the three databases and the files of the projects, not only the proof database.

<details><summary>Boxes and their files (source: <a href="data-flow.json">data-flow.json</a>)</summary>

| Box | What it is | Files |
| --- | --- | --- |
| Your documents | files that you import | `src/pados/project_knowledge/staging.py`, `src/pados/project_knowledge/folders.py` |
| Contained reader | its own limited process opens the file | `src/pados/project_knowledge/extraction.py`, `src/pados/project_knowledge/_document_worker.py` |
| Corpus database | text, places in it, search index | `src/pados/project_knowledge/publishing.py`, `src/pados/project_knowledge/indexing.py` |
| Model answer | a proposal, not a fact | `src/pados/chat/generation.py`, `src/pados/worker/prompt.py` |
| You | goals, plans, approvals | `web/src/control-center.tsx`, `src/pados/work_management/http.py` |
| Operational database | work, approvals, runs, chat, memory | `src/pados/db/engine.py`, `src/pados/work_management/plans.py`, `src/pados/chat/store.py` |
| Step process | gets fixed inputs, writes files | `src/pados/worker/step_inputs.py`, `src/pados/work_kinds/inputs.py`, `src/pados/work_kinds/runner.py` |
| Result files | size and SHA-256 are recorded | `src/pados/worker/command.py`, `src/pados/control/artifact_files.py` |
| Acceptance | a person decides with a security key | `src/pados/loop/acceptance.py`, `src/pados/remote/step_up.py` |
| Proof database | accepted versions only | `src/pados/state_proof/service.py`, `src/pados/state_proof/repository.py` |
| Web pages | computed at each request | `src/pados/work_management/board.py`, `src/pados/control/work_projection.py` |
| Obsidian folder | Markdown copy; your edit is a proposal; optional | `src/pados/vault/folder.py`, `src/pados/vault/proposals.py` |
| Encrypted backup | all databases and files; you keep the key | `src/pados/install/backup.py`, `src/pados/install/backup_crypto.py` |

</details>

## Agent execution

What happens between a task and a finished run, and how does the development factory differ?

[![Agent execution](agent-execution.svg)](agent-execution.svg)

- A finished run is not an accepted result: see the view Governance.
- Codex and Claude Code work only in the development factory. They are never workers of the task loop.
- The factory is optional. A draft pull request can be opened when you ask for it; that was not tried against a live GitHub repository.
- A failed step is tried at most twice. A person can pause, continue or cancel a run.

<details><summary>Boxes and their files (source: <a href="agent-execution.json">agent-execution.json</a>)</summary>

| Box | What it is | Files |
| --- | --- | --- |
| Frozen plan | exact copy of your goal and tasks | `src/pados/work_management/plans.py`, `src/pados/work_management/tasks.py` |
| Your approval | for this plan only | `src/pados/control/approval_subject.py`, `src/pados/control/service.py` |
| Start | you start; PADOS makes the run | `src/pados/work_management/launch.py`, `src/pados/work_management/request_runs.py` |
| Step driver | takes the next step of a running run | `src/pados/step_driver/driver.py` |
| Check again | approval, lease, time limit | `src/pados/loop/service.py` |
| Worker router | tool first, then model | `src/pados/worker/router.py`, `src/pados/worker/registry.py` |
| Tool step | child process, time limit, no secrets | `src/pados/worker/command.py`, `src/pados/work_kinds/runner.py` |
| Model step | text in, text out; no tools | `src/pados/worker/service.py`, `src/pados/worker/prompt.py` |
| Evidence | receipts, files, hashes | `src/pados/loop/amendments.py`, `src/pados/loop/engine.py` |
| What is next? | next step, retry once, stop | `src/pados/loop/engine.py` |
| Waits for you | a question or repeated failure | `src/pados/loop/engine.py`, `src/pados/step_driver/run_watch.py` |
| Run completed | finished, but not accepted | `src/pados/loop/engine.py`, `src/pados/work_management/run_close.py` |
| Factory plan | approved at a terminal only | `src/pados/dev_factory/plan.py`, `src/pados/dev_factory/cli.py` |
| Codex, Claude Code | one writes, the other reviews; no tools | `src/pados/dev_factory/agents.py`, `src/pados/dev_factory/runner.py` |
| Branch to review | checked in a sandbox; never merged by PADOS | `src/pados/dev_factory/sandbox/windows.py`, `src/pados/dev_factory/tree.py`, `src/pados/dev_factory/pull_request.py` |

</details>

## Model routing

How does PADOS choose the model for a prompt, and when may a cloud model be used?

[![Model routing](model-routing.svg)](model-routing.svg)

- The four steps at the top are separate. None of them follows from another.
- A cloud model must be authorized for the project before, and each question needs its own approval. A failed local call never goes to the cloud by itself.
- The gateway and paid interfaces were tested with a stand-in only, never with a live key. MLX was not tried on a Mac.
- The advice which model suits a question changes nothing by itself (src/pados/runtime_plane/suggestion.py).

<details><summary>Boxes and their files (source: <a href="model-routing.json">model-routing.json</a>)</summary>

| Box | What it is | Files |
| --- | --- | --- |
| 1. Discovered | a runtime lists the model | `src/pados/providers/discovery.py`, `src/pados/runtime_plane/models.py` |
| 2. Measured | on this computer | `src/pados/model_measurements/routes.py`, `src/pados/local_intelligence/measurement.py` |
| 3. Registered | with its exact digest | `src/pados/compute_node/device_registry.py`, `src/pados/runtime_plane/models.py` |
| 4. Authorized | per project, at a terminal only | `src/pados/cli/model.py` |
| Prompt | a question or an approved model step | `src/pados/chat/service.py`, `src/pados/worker/prompt.py` |
| Model planner | project, data level, provider on | `src/pados/runtime_plane/plan.py`, `src/pados/runtime_plane/governed.py` |
| Cloud offer | text, price, limit; you approve each question; optional | `src/pados/chat/cloud_offers.py`, `src/pados/chat/escalation.py` |
| Large-model session | first choice while it runs; optional | `src/pados/exclusive_inference/session.py`, `src/pados/runtime_plane/governed.py` |
| Chosen model | the normal case | `src/pados/runtime_plane/governed.py` |
| Other local model | authorized; only if the first does not answer | `src/pados/runtime_plane/governed.py` |
| Memory booking | one book for all PADOS processes | `src/pados/runtime_plane/reservations.py`, `src/pados/runtime_plane/capacity.py` |
| Model call | time limit, breaker, spending limit | `src/pados/runtime_plane/calls.py`, `src/pados/runtime_plane/spending_guard.py` |
| Local runtime | Ollama, llama.cpp, MLX or compatible | `src/pados/providers/setup.py`, `src/pados/compute_node/backends.py` |
| Gateway or paid API | not part of any fallback; simulated only | `src/pados/compute_node/gateway.py` |
| Usage record | measured, estimated or unknown | `src/pados/runtime_plane/usage.py` |

</details>

## Governance

Who decides what, and when is a result accepted?

[![Governance](governance.svg)](governance.svg)

- A finished run is not an accepted result. A run that only asked a model can never be handed in for acceptance.
- The control token of the terminal cannot accept a result. The decision needs the key of a person, in the Control Center or in the Remote console.
- The accepted version is written by compare-and-set: when the project has a newer version, nothing is written.
- Tested with a software authenticator. No physical security key was tried.

<details><summary>Boxes and their files (source: <a href="governance.json">governance.json</a>)</summary>

| Box | What it is | Files |
| --- | --- | --- |
| Plan or request | exact subject with a hash | `src/pados/work_management/plans.py`, `src/pados/control/approval_subject.py` |
| Approval | a person; for exactly this subject | `src/pados/control/service.py`, `src/pados/work_management/decisions.py` |
| Run | approval checked before each step | `src/pados/loop/service.py`, `src/pados/loop/engine.py` |
| Evidence | receipts, files, SHA-256 | `src/pados/loop/amendments.py`, `src/pados/loop/service.py` |
| Run completed | not accepted yet | `src/pados/loop/engine.py` |
| You hand it in | for acceptance | `web/src/run-panel.tsx`, `src/pados/loop/acceptance.py` |
| Verification | evidence complete, files unchanged | `src/pados/work_protocol/acceptance.py`, `src/pados/work_protocol/coverage.py` |
| Not verified | nobody can accept it | `src/pados/loop/acceptance.py` |
| Waiting decision | only a person can decide | `src/pados/loop/acceptance.py` |
| Decision with a key | security key or Windows Hello; software key tested only | `src/pados/acceptance_keys/local.py`, `src/pados/remote/step_up.py`, `src/pados/remote/approval.py` |
| Accepted version | only if nothing changed meanwhile | `src/pados/loop/acceptance.py`, `src/pados/state_proof/service.py` |
| Memory proposal | a fact after you confirm it | `src/pados/memory_desk/accepted_results.py`, `src/pados/memory/service.py` |
| Rejected | no new version | `src/pados/loop/acceptance.py` |
| Audit chain | each entry has the hash of the last | `src/pados/state_proof/audit_chain.py`, `src/pados/state_proof/repository.py` |

</details>

## Distributed execution

How do a phone and a second computer take part, and what do they never decide?

[![Distributed execution](distributed-execution.svg)](distributed-execution.svg)

- A device only computes. Its answer is evidence like any other; it approves and accepts nothing and has no database.
- Only the kind of work Summarize can go to a device: no chat, no pictures. The device gets the approved text and no memories.
- Never tried with two real computers or a real phone. You provide the https address yourself. There are no push notifications.
- A task started from the phone is a draft: you complete it at home. Mac devices have a design only (deploy/mac-mini).

<details><summary>Boxes and their files (source: <a href="distributed-execution.json">distributed-execution.json</a>)</summary>

| Box | What it is | Files |
| --- | --- | --- |
| Phone | Remote console in its browser; not tried live | `web/src/remote-main.tsx`, `web/src/remote-api.ts` |
| Remote server | own process; private network only; off by default | `src/pados/remote/serve.py`, `src/pados/remote/app.py` |
| Sign-in and key | key again for each result | `src/pados/remote/auth.py`, `src/pados/remote/step_up.py` |
| PostgreSQL | drafts, pause, cancel, decisions | `src/pados/remote/live.py`, `src/pados/remote/loop_control.py`, `src/pados/work_management/remote_drafts.py` |
| PADOS server | runs the approved steps | `src/pados/api/app.py`, `src/pados/step_driver/driver.py` |
| Your approval | names the device that may help | `src/pados/compute_node/approval_notice.py`, `src/pados/worker/device_jobs.py` |
| Where to run | this computer first, or your own rule | `src/pados/compute_node/targets.py` |
| Send once | request id is stored before sending | `src/pados/compute_node/dispatch.py`, `src/pados/compute_node/chat_adapter.py` |
| Local model | on this computer | `src/pados/runtime_plane/governed.py` |
| Device authorized | project and model, at a terminal only | `src/pados/compute_node/enrolment.py`, `src/pados/compute_node/permission.py` |
| Device service | keeps a journal; never does a job twice | `src/pados/compute_node/service.py`, `src/pados/compute_node/jobs.py`, `src/pados/compute_node/journal.py` |
| Model there | Ollama or compatible | `src/pados/compute_node/backends.py` |
| Join code | carries the certificate to trust | `src/pados/compute_node/node_setup.py`, `src/pados/compute_node/join_window.py` |

</details>

## Context management

What does a model get to read, and what happens with text that does not fit?

[![Context management](context-management.svg)](context-management.svg)

- Chat does not use memories. Memories go only into approved steps of work.
- Text from documents is marked as source text. It is not an instruction.
- A new memory is a proposal until a person confirms it. Text that looks like a secret is refused.
- The reranker of the search runs beside the result for comparison and never changes it.

<details><summary>Boxes and their files (source: <a href="context-management.json">context-management.json</a>)</summary>

| Box | What it is | Files |
| --- | --- | --- |
| Passage search | words and meaning together | `src/pados/project_knowledge/search.py`, `src/pados/chat/knowledge_source.py` |
| Your question | and room for the answer | `src/pados/chat/service.py` |
| Project passages | each with its source | `src/pados/chat/context.py`, `src/pados/chat/knowledge_source.py` |
| Carried summary | you read it before use | `src/pados/chat/continuation.py` |
| Earlier turns | the newest first | `src/pados/chat/history.py` |
| Chat prompt | shares the model window | `src/pados/chat/prompt.py`, `src/pados/runtime_plane/tokens.py` |
| Left-out list | shown under the answer | `src/pados/chat/prompt.py`, `web/src/chat-answer.tsx` |
| Citation check | was this source really given? | `src/pados/chat/citations.py` |
| Confirmed memories | fresh ones that fit the task | `src/pados/memory/retrieval.py`, `src/pados/memory/freshness.py`, `src/pados/memory_desk/work.py` |
| Memory packet | at most 2400 tokens | `src/pados/memory/packet.py`, `src/pados/memory/token_budget.py` |
| Step prompt | drops whole items, never cuts one | `src/pados/worker/prompt.py`, `src/pados/worker/step_inputs.py` |
| Fixed inputs | as they were approved | `src/pados/work_kinds/inputs.py`, `src/pados/worker/step_inputs.py` |
| Device prompt | for the second computer; no memories; optional | `src/pados/worker/prompt.py`, `src/pados/worker/device_jobs.py` |
| Model | its text is not a fact | `src/pados/runtime_plane/calls.py` |

</details>

## Deployment

Which processes and folders are there on a computer that runs PADOS?

[![Deployment](deployment.svg)](deployment.svg)

- The home folder is in the local application data of the user on Windows and in the usual place for application data on Linux. It also has the folders runtime, logs, cache and state.
- The Windows setup and the ZIP bring their own PostgreSQL. With npm you can use your own server; docker-compose.yml is for developers.
- The settings file has only references to secrets. A Linux server without a key store keeps the control token in a file that only its owner can read. The backup covers the databases and the files.
- deploy/observability has alert rules and a dashboard for your own monitoring; PADOS starts no monitoring program.
- macOS has a design and package data only; no runtime for it was built.

<details><summary>Boxes and their files (source: <a href="deployment.json">deployment.json</a>)</summary>

| Box | What it is | Files |
| --- | --- | --- |
| Browser | page and API have one address | `web/src/main.tsx`, `src/pados/install/serve.py` |
| PADOS.exe | Windows launcher | `packages/installer/launcher/launcher.c`, `src/pados/install/desktop.py` |
| pados command | Node; starts and stops the rest | `packages/cli/bin/pados.js`, `packages/cli/lib/services.js` |
| Settings | home folder: config; no passwords | `src/pados/config.py`, `packages/cli/lib/config.js`, `packages/cli/lib/home.js` |
| PADOS server | Python 3.12, 127.0.0.1:8088 | `src/pados/install/serve.py`, `src/pados/config.py` |
| System key store | passwords and other secrets | `src/pados/enterprise/os_key_store.py`, `src/pados/install/control_token.py` |
| Model runtime | you install it; Ollama, llama.cpp; optional | `src/pados/providers/setup.py`, `src/pados/local_intelligence/runtimes.py` |
| Child processes | steps, readers, checks | `src/pados/execution/bounded_process.py`, `src/pados/work_kinds/runner.py` |
| PostgreSQL | three databases, with pgvector | `src/pados/install/local_postgres.py`, `src/pados/install/database.py`, `docker-compose.yml` |
| Files | home folder: data; projects, results | `packages/cli/lib/home.js`, `src/pados/install/home.py` |
| Remote server | another process and port; off by default | `src/pados/remote/serve.py` |
| Backup | encrypted, at a place you choose | `src/pados/install/backup_encrypted.py`, `src/pados/install/backup_places.py` |

</details>

## Installation

How does PADOS get on a computer, and what happens in an update that fails?

[![Installation](installation.svg)](installation.svg)

- Setup and ZIP hold the same program with its own PostgreSQL and Node. They keep the data in the same home folder, not beside the program.
- An update without a change of the databases needs no consent and makes no backup.
- The npm packages are built and tested, but not published. The package for macOS has a design only.
- PADOS never downloads an update by itself: you install the newer version first.

<details><summary>Boxes and their files (source: <a href="installation.json">installation.json</a>)</summary>

| Box | What it is | Files |
| --- | --- | --- |
| Runtime package | Python, libraries, web page, migrations | `packages/scripts/build_runtime.py`, `packages/scripts/pack.js` |
| Windows setup | for one user; not signed yet | `packages/installer/pados.nsi`, `packages/installer/build_installer.py` |
| Portable ZIP | the same files | `packages/installer/build_installer.py` |
| npm package | Windows and Linux x64; not published | `packages/cli/package.json`, `packages/cli/lib/platform.js` |
| PADOS.exe | checks every file first | `packages/installer/launcher/launcher.c`, `packages/installer/launcher/check.c` |
| First setup | settings, databases, control token | `packages/cli/lib/commands/init.js`, `src/pados/install/desktop.py` |
| PADOS runs | the browser is paired | `packages/cli/lib/services.js`, `src/pados/install/desktop.py` |
| Install beside | the old version stays | `packages/cli/lib/commands/update.js`, `packages/cli/lib/runtime.js` |
| Your consent | if the databases must change | `packages/cli/lib/commands/update.js`, `src/pados/install/desktop.py` |
| Checked backup | before the first change | `src/pados/install/update_safety.py` |
| Change databases | then start once as a trial | `src/pados/install/database.py`, `packages/cli/lib/commands/update.js` |
| New version active | the old one can come back | `packages/cli/lib/recovery.js`, `packages/cli/lib/runtime.js` |
| Old state back | program and databases | `packages/cli/lib/commands/update.js`, `packages/cli/lib/recovery.js`, `src/pados/install/update_safety.py` |
| pados update --rollback | with the backup only if you say so | `packages/cli/lib/commands/update.js` |
| Power failure | the next start repairs it | `packages/cli/lib/recovery.js` |

</details>

## Capability dependency

Which kinds of work are there, and what must be present before one can run?

[![Capability dependency](capability-dependency.svg)](capability-dependency.svg)

- Installed is not authorized: a kind runs only in a plan that you approved.
- When something optional is missing, only the kinds that need it cannot run. Files, analysis and reports need only PADOS itself.
- A link check needs no model. Reports are filled from fixed inputs, not written by a model.
- Drawings: DXF files only, never tried with a file from a real CAD program. The old package format (pack.py files, CapabilityExecutor) is not used by any kind of work. Tools of other MCP servers run at a terminal, one approved call at a time (src/pados/mcp_gateway/run.py).

<details><summary>Boxes and their files (source: <a href="capability-dependency.json">capability-dependency.json</a>)</summary>

| Box | What it is | Files |
| --- | --- | --- |
| Your approval | for each plan; installed is not authorized | `src/pados/control/approval_subject.py`, `src/pados/work_management/launch.py` |
| Kinds of work | the registry finds them in the installed program | `src/pados/work_kinds/registry.py`, `src/pados/work_kinds/contract.py` |
| Text and pictures | summarize, describe a picture, check links | `src/pados/work_kinds/registry.py`, `src/pados/worker/registry.py` |
| Project check | a command that you registered; optional | `src/pados/dev_factory/project_checks/work_kinds.py` |
| Code places | names and problems in code; optional | `src/pados/packs/language_servers/work_kinds.py` |
| Files and drawings | Word, slides, Excel, CSV, DXF, quotes | `src/pados/packs/files/work_kinds.py`, `src/pados/packs/extraction/work_kinds.py`, `src/pados/packs/drawings/work_kinds.py` |
| Analysis | DEMATEL, DRSA, FCM, statistics | `src/pados/packs/decisions/work_kinds.py`, `src/pados/packs/statistics/work_kinds.py` |
| Reports | 8D, A3, research | `src/pados/packs/problem_solving/work_kinds.py`, `src/pados/packs/research/work_kinds.py` |
| Authorized model | for pictures one that can see | `src/pados/worker/registry.py`, `src/pados/runtime_plane/vision.py` |
| Sandbox | of Windows or Linux | `src/pados/dev_factory/sandbox/windows.py`, `src/pados/dev_factory/sandbox/linux.py` |
| Language server | you install and allow it | `src/pados/packs/language_servers/servers.py`, `src/pados/work_kinds/language_servers.py` |
| Document import | reads text; search by words always works | `src/pados/project_knowledge/tools.py`, `src/pados/packs/knowledge/provider.py` |
| Tesseract | text in scans and pictures; optional | `src/pados/packs/ocr/engines.py`, `src/pados/packs/knowledge/provider.py` |
| Embedding model | search by meaning; optional download | `src/pados/packs/document_intelligence/onnx_engine.py`, `src/pados/packs/document_intelligence/embedding_component.py` |
| REA, OpenMAIC | not used by kinds of work; off, never tried live | `src/pados/external_runtimes/providers.py`, `src/pados/external_runtimes/config.py` |

</details>
