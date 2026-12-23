# Development factory

`pados factory` works through an approved development plan without supervision, using the Codex and Claude Code
command lines already signed in on this computer. It produces a branch for a person to review. It never merges, never
changes a branch it did not create, and pushes only when a person confirms `pados factory pr` at a terminal.

It is a development tool beside the P7 Authority Core, not part of it. It imports no scheduler, approval, CAS or
memory code, and "finished" means *ready for human review*, not accepted.

Diagram: `docs/architecture/public/development-factory-2026-12-23.mmd`.

## Use

```text
pados factory draft "goal" --out plan.json ...     a local model proposes tasks; nothing runs
pados factory start plan.json                      shows the plan and what leaves the computer; a person types the digest
pados factory show plan.json                       shows everything the plan would allow
pados factory approve DRAFT                        the same approval for a plan written in the Control Center
pados factory run | status | decide                work or continue, inspect, answer a Decision Request
pados factory pr RUN                               opens a DRAFT pull request on GitHub from a finished run
```

`--help` on each command lists the options. A plan names its goal, base commit, tasks (objective, writable paths, checks,
risk, worker, dependencies), the exact check commands, and limits for repairs, agent calls, time and memory. Any change
to a plan after approval stops the run.

## In the Control Center

The page **Development factory** lists plan drafts and runs. One run shows its tasks, worker and reviewer, attempts,
checks, review findings, receipts (file, SHA-256, Git tree, hash of the exported files), the change as text, the log, why
it stopped or was refused, and what a person can do next.

| From the page | At a terminal only |
| --- | --- |
| Write a plan (from words with the admitted local model, or by hand), edit it, ask for approval, delete it | Approve it (`approve`) |
| Start or continue an approved run, stop it, discard it | Answer a Decision Request (`decide`) |
| Read the change of the run, or of one candidate that waits for a decision | Open a pull request (`pr`) |

- A plan from the page names a registered project. The server reads repository, commit, classification and interpreter
  itself; the page cannot choose a path. A changed draft is a new question: an earlier request for approval ends.
- The plan keeps the level that the project had. When the project's level was raised since, the page refuses to ask for
  approval or to start (`PROJECT_LEVEL_RAISED`). A command at the terminal does not read the database: there you are
  responsible for the level that the shown plan names.
- Folders of this computer in the output of a check are replaced by `<pados>` and `<home>` before it is stored.
- Drafts hold no invisible characters. The terminal and the page show any in another plan as escapes; the worker gets the
  text unchanged.
- A change with text shaped like a key is withheld as a whole. A long change is cut at 200,000 characters and says so.
- Stopping ends the running agent call or check; that attempt does not count. The run's own sandbox test is not cut
  short, so a stop can take some minutes. Discarding is final; the branch and the records stay on the disk.

**One starter.** The page writes only a wish (`control.json`). A supervisor in the server starts one process
(`pados.dev_factory.supervised`), which does what `pados factory run` does and holds the same lock, so a second one is
refused. The server works on one run at a time; the others wait in line. The process ends when the server ends, because
its standard input closes. The wish stays, and the next server goes on. After three failed starts the wish is taken back
with a reason. The supervisor is off when the step driver is off (`PADOS_STEP_DRIVER_ENABLED`); the page then shows the
command.

PADOS keeps no statistics about which worker does better, so the page shows none.

## A draft pull request

`pados factory pr RUN` uses the installed `gh` and its own sign-in. It shows repository, visibility, branch, commit, files,
title and text, and a person types `owner/repository` and the first eight characters of the commit. Then it pushes one new
branch, `pados-factory/<run>/main`, and opens one draft. It never merges, never forces and never writes to the default
branch. It refuses when:

- a task is unfinished, the run was discarded, or the branch no longer points to the accepted commit;
- `origin` is not on github.com, the repository is archived, or it is public and the plan is not `PUBLIC`;
- the base commit is not yet in the default branch on GitHub, because older private commits would be sent too;
- any of the commits, including text that a later commit removed, holds text shaped like a key;
- GitHub already has the branch with other content.

The push is made from an empty temporary repository that borrows the objects, so hooks, Git configuration, other branches
and tags of the real repository take no part. A plan's text is written into the pull request as a code block and is not in
the commit messages, which the confirmation shows: no mention or issue reference in them takes effect. The title is the
beginning of the goal as it is; read it before you confirm.

## How one task is done

1. **Propose.** The worker gets the task and file contents as text and answers with JSON: which files it wants to see, or
   its edits. It has no tools. Files come from one Git tree by exact path.
2. **Fix the candidate.** The factory writes the edits as Git objects. The resulting tree id names the complete content.
   There is no working directory, so nothing later can change it.
3. **Check.** Each check gets its own new export of that tree and runs in the sandbox. Only the exit code and output
   come back.
4. **Review.** The other provider reviews the complete diff, and may ask for files from a further export of the same tree.
   An answer that is missing, malformed or contradictory is not a pass.
5. **Commit.** The same tree id is committed to `pados-factory/<run>/main`.

A failure returns to step 1 with the reason and the previous change, up to `max_repairs` times. HIGH risk results,
exhausted attempts and accepted changes that no longer hold on the newer branch (they are checked and reviewed again)
become a **Decision Request**. Only a person who types a
confirmation at a console can answer one; piped input is refused.

The state file is the authority and is replaced atomically. An interrupted attempt counts as a failed one. `factory run`
continues from the last checkpoint.

## Isolation

| Boundary | Mechanism | Proof at run time |
| --- | --- | --- |
| Agent → computer | All tools switched off; empty start directory; fixed list of environment variables | Codex's tool list is read from a real request to a local recorder before each run; Claude Code's from its start event on every call. An answer during which a tool was used stops the run |
| Agent → repository | Only text answers; paths are validated for every system, `.git` in any spelling is refused | `safe_path`, `Repository.candidate` |
| Git → host | No hooks, file-system monitor, filters, text conversion, external diff, or user and system configuration | Regression tests plant all of them |
| Check → files and network | Windows: AppContainer without capabilities. Linux: user, mount, PID, network, IPC and UTS namespaces with a new root, and a system-call filter | `Sandbox.verify` tries to read the real repository and the run's records, to write beside its tree, to connect, and to see the environment. The run refuses to start if anything succeeds |
| Check → resources | Windows: Job Object. Linux: systemd scope (cgroup v2) | Memory, processes and processor share for the whole tree; every process ends with the check |
| Export = candidate | Each file is hashed again from the disk and compared with the tree; extra, missing, linked or changed files are refused | Tree id and SHA-256 manifest are in the evidence of every check and review |

A Job Object limits and ends processes. It does not protect files or the network. That is why the access boundary is a
separate mechanism with its own test.

## What remains

- Both agents are cloud services. They receive the plan and every repository file they ask for. The run is refused if the
  repository's classification is above what the configuration allows for the cloud.
- The Codex and Claude Code programs themselves run with the user's account. The factory relies on them to honour the
  switched-off tools and checks that they do; it does not confine the programs.
- Checks have no network, so they cannot install packages. The Python environment is copied once per interpreter and
  must already contain what they need.
- The sandboxes share the operating system's kernel; a kernel vulnerability is outside their protection.
- Linux needs a systemd user session and unprivileged user namespaces. Without them the run refuses to start.
- A reviewer model can miss a defect. The review is evidence for the person who reads the branch, not acceptance.

## Evidence

`tests/dev_factory/`: run logic (`test_dev_factory.py`), regressions for the findings of the security reviews
(`test_adversarial.py`) and escape attempts against the real sandbox (`test_sandbox.py`). Findings and results:
`docs/security/DEVELOPMENT_FACTORY_SECURITY_REVIEW_2026-12-23.md`. The pages and their routes: `test_run_pages.py`,
`test_draft_store.py`, `test_control.py`, `tests/factory_desk/`, and `test_supervised_process.py` (a real process, sandbox and
Git with scripted agents: ended by a stopping server, continued by the next one). Pull requests: `test_pull_request.py`
(a scripted `gh` and a local bare repository; no request was ever sent to GitHub).
