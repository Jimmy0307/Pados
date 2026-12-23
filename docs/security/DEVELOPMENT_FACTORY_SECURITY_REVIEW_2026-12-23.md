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
