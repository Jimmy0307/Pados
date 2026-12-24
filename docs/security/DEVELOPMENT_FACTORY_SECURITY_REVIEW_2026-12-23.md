# Development factory: security reviews and evidence (2026-12-23)

Scope: `src/pados/dev_factory`. Both reviews were done by a separate reviewing agent that had not written the code. They
are not a human or third-party audit. The threats and controls are in `THREAT_MODEL_V1.md`, section 10.

## First review: BLOCKED

Root cause: the agent worked in a directory that belonged to the real repository, and checks ran in that same directory.
The design was replaced instead of patched: agents have no tools and no directory, a candidate is a Git tree id, and every
check and review gets its own verified export.

| Finding | Severity | Regression tests in `tests/dev_factory/test_adversarial.py` |
|---|---|---|
| 1. Hooks ran during the factory's Git calls | CRITICAL | `test_critical_1_no_hook_ever_runs` |
| 2. A nested repository's configuration was executed | CRITICAL | `test_critical_2_*` (nested repository, configured commands) |
| 3. Ignored files made checks pass although the commit lacked them | HIGH | `test_high_3_*` |
| 4. Links and nested repositories were followed or committed | HIGH | `test_high_4_*` |
| 5. Attributes, NUL bytes and header-like lines hid content from review and secret scan | HIGH | `test_high_5_*` |
| 6. A crash around accept or checkpoint lost or blocked work | HIGH | `test_high_6_*` |
| 7. A time limit left child processes running | HIGH | `test_high_7_*`, `test_sandbox.py::test_no_process_outlives_its_check` |
| 8. A crash while creating the branch blocked the run | MEDIUM | `test_medium_8_*` |

## Second review, of the new design: APPROVED, no critical or high finding

| Finding | Severity | Change | Regression test |
|---|---|---|---|
| M1. One bad answer (too deep, invalid Unicode, over-long or case-colliding path, credential-shaped name) stopped the run | MEDIUM | Each is a failed attempt of that task; log text is redacted | `test_second_1_*` |
| M2. Windows checks shared the container's own folder and registry hive | MEDIUM | The container profile is deleted and created again before every check | `test_second_2_*` |
| M3. The Linux network namespace does not cover VSOCK | MEDIUM | System-call filter: only UNIX, IPv4, IPv6 and netlink sockets; no namespaces, mounts, io_uring, bpf, keyrings, ptrace | `test_second_3_*` |
| M4. Codex's unelevated Windows sandbox was switched on for `CodexCliMaker`, whose commands can read the account's files and connect | MEDIUM | Off unless the owner sets `PADOS_PRODUCT_LOOP_CODEX_UNELEVATED_SANDBOX` | `tests/unit/test_pados_codex_provider.py` |
| Boundary self-test did not test the environment or writes | LOW | It now plants a variable, writes beside the tree and opens VSOCK | `test_the_boundary_test_itself_notices_an_open_boundary` |
| Programs could be found in the current directory | LOW | Absolute `PATH` entries only, never the current directory; check programs only from the sandbox's own directories | `test_second_a_planted_program_*`, `test_second_a_check_program_*` |
| A merge of an accepted change onto later work was only checked | LOW | It is also reviewed | `test_second_a_merged_tree_*` |
| The approval did not show the interpreter; a torn log line blocked the run; replacements had no limit | LOW | Fixed | `test_second_the_approval_*`, `test_second_a_torn_log_line_*` |

Accepted: every AppContainer of this computer can read the copied Python packages (they hold no user data); names of
Windows named pipes can be listed from the container; cgroup delegation (`nsdelegate`) is not checked separately, but the
reviewer's attempts to change the limits from inside were refused.

Not tested by the reviewer: COM, named-pipe connections, `\\.\` devices and the clipboard. The job object blocks the
clipboard by configuration.

## Results after the changes

| Check | Result |
|---|---|
| `pytest tests/dev_factory tests/unit/test_pados_codex_provider.py`, Windows 11, real AppContainer | exit 0, 1 skip (a Linux test) |
| `pytest tests/dev_factory`, Ubuntu in WSL 2, real namespaces and cgroup | 122 passed, 2 skipped (Windows tests) |
| Live run with Codex CLI 0.172.0, Claude Code 2.1.357 and a local qwen3:8b draft | 64 s; no tool offered; sandbox verified; both tasks checked, then reviewed by the other provider on the same tree id; the HIGH task became a Decision Request; `main` unchanged |
| Statement coverage on Windows (without the Linux-only module, which runs on Linux) | `dev_factory` files 76 % to 100 %; the total with the files pack is 85 % |

Tree ids of the live run: `f5bf69d71ebe6e16d00eddfb77b5749d9e6bc52d` (candidate, check and review of task 1) and
`e73f13072070414c5c689226c77caf730208ec7e` (task 2).

The changes made after the second review were tested as listed, but not reviewed a third time.

## Final review, by another provider: BLOCKED, then changed

Codex CLI 0.172.0 reviewed the source as text, without tools, and could therefore not confirm anything by running it. Each
finding was checked against the code and by a test. Regression tests: `tests/dev_factory/test_final_review.py`.

| Finding, with its severity there | Judgement here | Change |
|---|---|---|
| A check may write to its own copy of the sources (CRITICAL) | LOW: a check starts from its own export and the commit is a tree id, so neither the commit nor another check is touched. But a check could rewrite the sources and then pass | A check that changes a file of the candidate does not pass |
| Programs come from `PATH` (CRITICAL) | LOW: whoever sets the owner's `PATH` already runs as the owner | The approval shows the paths of git, codex and claude; a run that would use another path is refused |
| Linux mounts the interpreter's whole directory (HIGH) | MEDIUM | Refused when that directory contains the home directory. Files inside the chosen environment itself remain readable |
| A pseudo-terminal can type the confirmation (HIGH) | True, accepted: a program that already runs as the owner can do this, and can edit the database too. Agents have no tools, so they cannot | Written into the threat model |
| On Linux an agent's child could leave its process group and survive (HIGH) | HIGH, confirmed on Linux: the test fails without the change | All descendants are adopted and ended |
| A directory inside another repository opened that repository (HIGH) | MEDIUM, confirmed | Refused |
| Authorization of a model could cover a replaced model (HIGH, unconfirmed) | Not a defect: `model_ref` contains the SHA-256 of the model | None |
| Run records can be edited by the same account (MEDIUM) | True, accepted. Events are hash-chained; that shows damage, not a forger with the same account | Written into the threat model |
| Missing cgroup is ignored (MEDIUM, unconfirmed) | Not a defect: the setup script reads the limits back and refuses to start the check | None |

The same reviewer then read the changes (text only) and still answered BLOCKED. What followed:

| Point | Answer |
|---|---|
| A program missing at approval time was left out of the approval | Fixed: it is recorded as missing and must stay so |
| The repository path may be a link | Fixed: refused |
| The comparison after a check followed links above a file and ignored hard links | Fixed |
| Systems other than Windows and Linux have no process containment | Fixed: refused (the sandbox refused them already) |
| A check may change a file and restore it | Accepted: the tests are written by the agent and decide their own exit code, so this gives them nothing new. That is why the other provider reviews and HIGH risk needs a person |
| The file at an approved program path may be replaced; files inside the chosen environment can be read | Accepted: replacing it needs the owner's rights, and programs that update themselves would otherwise stop every long run. Do not keep credentials in a virtual environment |
| Model authorization and cgroup limits not confirmed from the text supplied | Covered by `tests/local_intelligence/test_model_command.py` and `tests/dev_factory/test_sandbox.py` (run on Linux) |

No reviewer has approved the state after these last changes; they are covered by the tests named here.

A further review of the merged increment (commit `6b8bee9`, Codex, source read-only) answered BLOCKED again:

| Finding | Answer |
|---|---|
| Linux: a check ran on when its cgroup scope could not be identified (HIGH) | Fixed: the setup script waits until PADOS has seen it in its own scope; otherwise nothing is run |
| Windows: the interpreter copy followed links out of the environment (MEDIUM) | Fixed: such a link ends the copy with `PLAN_PYTHON_LINKS_OUTSIDE`. Hard links stay allowed, some installers store packages that way |
| Codex tool inspection could pass an `exec` in an unknown form, and a tool use ended the run only afterwards (MEDIUM) | Fixed: an unknown form is refused, and the first event that is not speech ends the agent |
| A model server that could not be recorded kept running (MEDIUM) | Fixed: it is ended and `RUNTIME_NOT_RECORDED` returned |
| Stopping a model server left programs it had started (MEDIUM) | Fixed: its process tree is ended. A program that detached after its parent ended is not found |

The stricter inspection was run against the installed `codex-cli 0.172.0`.

Interfaces the second review had not tested are now probed from inside the real AppContainer
(`tests/dev_factory/test_windows_boundary.py`): a named pipe of the same user, memory and handles of another process, the
task scheduler, raw volume and disk reads, the user's registry hive, the home directory and the credential store are all
refused. A volume can be opened with no access rights, which reveals its size and serial number only.

**What must not be claimed:** the factory is not a place for arbitrary untrusted agents. Agents run as trusted programs of
the owner, without tools, outside the sandbox; only the code they write runs inside it. The same boundary against a kernel
or hypervisor defect is not claimed.

## Reviews of the whole increment (Codex, source read-only)

Round two, commit `8e77878`: BLOCKED. No unprotected route to document text, conversations or sign-in records was found,
and no new gap in the factory.

| Finding | Answer |
|---|---|
| Content of a removed document could reach a model through a project file with the same content (HIGH) | Fixed: the content keeps its level for that project until it is imported again (`corpus_project_removed_levels`). It is not banned: the file is the owner's |
| A level could rise between the prompt and its dispatch (HIGH) | Fixed: asked again before each request (`CHAT_SOURCES_CHANGED`). The last moment before the bytes leave remains |
| Readiness was proven by the endpoint alone (MEDIUM) | Fixed: the program that listens must be the one PADOS started |
| A child started during the stop could survive (MEDIUM) | Fixed for a child whose parent PADOS has seen; see below |

Round three, commit `99899c1`: BLOCKED. Six HIGH, eight MEDIUM.

| Finding | Answer |
|---|---|
| Gateway retries were not checked again (HIGH) | Fixed: before each attempt |
| A kept answer may repeat an answer that was dropped from the history (HIGH) | Fixed: the sources of all earlier turns are checked again |
| Migration `20261223_0021` was changed instead of followed by a new one (HIGH) | Not accepted: it has never been in a release or on `main`. A database made from this branch before `99899c1` has to be made again |
| A Windows drive in a backup manifest could leave the restore directory (HIGH) | Fixed: refused with the rules of both kinds of path, and checked again after joining |
| The path of an empty project folder went on naming the original (HIGH) | Fixed: every path of a saved store moves, and the folder is made |
| A backup of an installation with the longest name could not be restored (HIGH) | Fixed: the name is shortened and marked |
| The listener was compared by port only; exclusive mode did not compare it (MEDIUM, two) | Fixed: exact address, in both |
| A child whose own parent came and went between two looks (MEDIUM) | Accepted: a model server is a program the owner chose. Programs that are not trusted run in the sandbox |
| Control characters in a manifest could add configuration lines (MEDIUM) | Fixed: refused |
| Without hard links a new backup could replace a file (MEDIUM) | Fixed: the name is taken first |
| An encrypted backup could be too large for its own reader (MEDIUM) | Fixed: refused before it gets its name |
| A proof schema without its base was migrated (MEDIUM) | Fixed: `INCOMPATIBLE` |
| Staged uploads had the rights of their parent folder (MEDIUM) | Fixed: this account only |

Round four, commit `bc5e860`: BLOCKED, one HIGH. **This round was not made by another provider:** the Codex account had
reached its limit (until 2026-12-27), so a separate Claude agent that had not seen the work read the source and wrote its
own proof scripts. It confirmed nine of the eleven checked answers of round three, and found no way out of the document
extraction, the external integrations page or the clean-up of stored files.

| Finding | Answer |
|---|---|
| The control character check of round three also refused spaces such as U+3000, so a backup was `CREATED` and could never be restored (HIGH, reproduced) | Fixed: only control characters and line breaks; and a backup that its own reader refuses is no longer created |
| A server at `http://localhost` could be answered by another program at `[::1]` (MEDIUM, reproduced) | Fixed: PADOS starts servers at `127.0.0.1` only |
| Sources of answers beyond the newest 400 messages were not checked (LOW) | Fixed: a full conversation takes no more questions (`CHAT_CONVERSATION_FULL`) |
| The sign-in acceptance could pass while PADOS still used another provider (LOW) | Fixed: it compares where PADOS sends people |
| The corpus acceptance could be passed with a threshold of zero (LOW) | Fixed: 0.8 or more |
| A failed last step left an empty file under the name of a backup (LOW) | Fixed |

Not reached: recovery of an interrupted purge, propagation of removals, the journal of project documents. These last changes
are covered by regression tests; a review of them by another provider is still open.

## Programs of the project on the host (2026-12-24)

A separate Claude agent reviewed the kind of work "Run this project's own checks" (`inc5/engine`, commit `233a7c7`): BLOCKED, one
CRITICAL. The fault is older than that kind of work and was in the development factory as well.

| Finding | Answer |
|---|---|
| To find the place of the plan's Python, PADOS started it outside the sandbox. `site` ran `.pth` files and `sitecustomize.py` of the environment, so code that nobody approved ran with the rights of the person (CRITICAL, reproduced) | Fixed: nothing is started. `sandbox/interpreter.py` reads `pyvenv.cfg`; an installation that lies in the project, behind a share or without its library is refused |
| The boundary test and the Linux launcher were run by the project's Python (found while fixing) | Fixed: the installation's own Python does both |
| Settings of the repository can name commands: merge drivers, filters, `core.fsmonitor`, hooks, `core.sshCommand` through a lazy fetch (found while fixing) | Fixed: every such setting is overridden, lazy fetch and every protocol are off, a bare repository inside the tree is not opened |
| A program named `git`, `codex`, `claude` or `gh` in the project folder could be found through `PATH` (found while fixing) | Fixed: refused with `PROGRAM_LIES_IN_THE_PROJECT` |

Tests: `tests/dev_factory/test_host_runs_nothing_of_the_project.py`. What stays: Git itself follows `include.path` of the repository's
settings and reads the named file; that runs nothing.

## Programs found by name (2026-12-24, second round)

| Finding | Result |
|---|---|
| `shutil.which` and `CreateProcess` look in the current folder first on Windows, so `codex.cmd` or `git.exe` of a project ran on the host (HIGH) | Fixed: `pados.operability.host_program` is the one place that finds a host program. Only absolute PATH entries count, never the current folder, never a folder of the project. When nobody named the project, it is the Git checkout around the current folder (not a home folder kept in Git). Scripts of npm do not find `node` in the current folder either |
| A path written as a device (`\\?\`, `\\.\`) was not compared with the project's folders (MEDIUM) | Fixed: every path that starts with two slashes or backslashes is refused before anything is opened |
| `ruff_check` and `pytest_targeted` ran code of the project on the host (MEDIUM) | Refused with `COMMAND_RUNS_ONLY_AS_A_PROJECT_CHECK`; the ids stay known, because stored steps and approvals name them |
| Agents got a PATH with folders of the project (MEDIUM) | Fixed, for the factory and the product loop |

Tests: `tests/operability/test_host_programs.py`, which also reads the source of PADOS for a new `shutil.which` or bare program name, and
removes `NoDefaultCurrentDirectoryInExePath` from the environment, because that variable hides the fault.

What stays: on Windows the sandbox works with a copy of the Python of the plan and keeps that copy. A new copy is made when a file
of its packages or tools has another name, size or time of change. A file replaced by one of the same size and time is not noticed;
delete the folder `factory-toolchains` in the data folder of PADOS to have the copy made again.
