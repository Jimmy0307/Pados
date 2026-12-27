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
pados factory issue NUMBER [--task TEXT]           quotes one GitHub issue of the project in a new draft; nothing runs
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
- The plan keeps the level that the project had, and the project is read again before anything is sent: see
  [The project's level](#the-projects-level). The page does not ask for approval of a plan with a lower level than its
  project has now.
- Folders of this computer in the output of a check are replaced by `<pados>` and `<home>` before it is stored.
- Drafts hold no invisible characters. The terminal and the page show any in another plan as escapes; the worker gets the
  text unchanged.
- Text of a run is searched with the same scanner as a push, on the page and in the answers of `run`, `status` and `decide`;
  text with something shaped like a key is withheld. So is a change as a whole. A long change is cut at 200,000 characters and says so.
- Stopping or discarding ends the running agent call or check, also one that a `decide` at a terminal started (its request
  stays open); that attempt does not count. The run's own sandbox test is not cut
  short, so a stop can take some minutes. Discarding is final; the branch and the records stay on the disk.

**One starter.** The page writes only a wish (`control.json`). A supervisor in the server starts one process
(`pados.dev_factory.supervised`), which does what `pados factory run` does and holds the same lock, so a second one is
refused. The server works on one run at a time; the others wait in line. The process ends when the server ends, because
its standard input closes. Over the same input it is told once the server's settings that a run needs (database, folder of skills, highest level for
the cloud agents); the password is in no environment variable and no file. The wish stays, and the next server goes on. After three failed starts the wish is taken back
with a reason. The supervisor is off when the step driver is off (`PADOS_STEP_DRIVER_ENABLED`); the page then shows the
command.

## The project's level

A project can be raised, archived or deleted after a plan was approved, also while a run works. PADOS therefore reads the
projects in the database **right before every call** of a worker or a reviewer (each task, round, retry and repair, after a
restart, and the review after a decision), and before a push to GitHub. This holds for the page and for the terminal.

- The strictest of the plan's level and the project's level decides. A lower level of the project does not widen a plan.
- Every project counts that is registered for the repository's folder, for a folder around it, or for one inside it, because
  an agent may ask for any file. A nearer project with a lower level does not replace a stricter one around it: a paired
  browser can register a new project. A folder that became a link counts by its name and by where it leads.
- The project that a skill of the plan was enabled for counts too, because the skill's text is in every prompt to the
  worker. One of all these projects that is archived stops the run.
- A run remembers these projects. One that was deleted is therefore not taken for one that never existed, and no other
  project stands in for it. When its folder is registered again, the new project decides. A run from before this version
  begins to remember with its next call.

| Code | Meaning | What a person can do |
| --- | --- | --- |
| `PROJECT_LEVEL_RAISED` | The level is above what may go to the cloud agents | Lower it if that is right, or write a new plan |
| `PROJECT_IS_ARCHIVED` | The project is archived | Restore it |
| `PROJECT_DELETED` | The run's project is not registered any more | Register it again, or discard the run |
| `PROJECT_LEVEL_UNREADABLE` | The database did not answer | Nothing for a run started on the page: the server tries again every 30 seconds. At a terminal, type the command again |

In each case nothing is sent and the attempt does not count. The run stops at its last checkpoint. After the change,
start it on the page or with `pados factory run`.

**Without a project.** A plan file can name a repository that no project is registered for. Then the plan's own level stays,
and the person who approves the plan answers for it. The database must still answer, because otherwise nobody can say that
there is no project. So `start`, `run`, `pr` and the review after `decide` need the database now. A clone or a Git worktree in
another folder is not recognised as the project's repository.

What was sent before the change was sent. A call that is already running is not ended by a raised level; press stop for that.

PADOS keeps no statistics about which worker does better, so the page shows none.

## From a GitHub issue

`pados factory issue NUMBER` (or the address of the issue) reads one issue with the installed `gh` and its own sign-in, and
stores a plan draft that the factory page shows. Type it in the project's folder, or name the project with `--project ID`.
It writes nothing on GitHub and sends it only the repository's name and the number.

The text of an issue is **untrusted**: anybody may have written it.

- It is put into the goal as quoted lines that start with `>`, under a source that PADOS writes itself. It cannot name a task, a
  path, a check, a level or a commit. The agents are told that quoted lines are data. That is a request to a model and not a
  barrier: the barriers are your approval, the writable paths, the sandbox and the review.
- Characters that draw nothing or reorder text are removed, and the goal is cut to 7,600 characters. The command prints the
  whole goal and says how much was removed or left out, and whether the issue holds an HTML comment (`<!-- -->`), which GitHub does not show.
- That the plan started from an issue stays with it: the page, the Decisions page, and `pados factory approve`, `decide`
  and `pr` before you type say so, and the run keeps it, also when the quotation marks were edited away.
- The task starts with a placeholder, unless `--task` gave it. The placeholder must be replaced before approval can be asked for
  (`PLAN_TASK_NOT_WRITTEN`); so must a task that is only quoted lines or the goal again. This is a reminder, not a proof that a person wrote it. The plan still needs `pados factory approve` like every other one.
- Comments are read only with `--comments`, and only the first 20: later ones are neither quoted nor searched for keys.
- The repository must be the project's `origin` on github.com (`ISSUE_OF_ANOTHER_REPOSITORY`, `ORIGIN_IS_NOT_GITHUB`). A pull request or
  an issue that was moved is refused (`ISSUE_IS_ELSEWHERE`), and so is one with text shaped like a key (`ISSUE_TEXT_HOLDS_A_KEY`),
  also when the key is in a part of the title, the body or those comments that the size cuts off. An answer of more than 4 MB ends `gh`
  (`GITHUB_ANSWER_TOO_LARGE`), and after two minutes `gh` and everything that it started are ended.
- The draft gets the strictest level of the projects of that folder, and [the same rules](#the-projects-level) decide what may be sent
  to the agents. An issue of a private repository counts as material of the project, with the project's level: delete
  from the goal what must not reach the agents.

**NOT_LIVE_VALIDATED:** tested with a stand-in for `gh`, never against GitHub.

## A draft pull request

`pados factory pr RUN` uses the installed `gh` and its own sign-in. It shows repository, visibility, branch, commit, files,
title and text, and a person types `owner/repository` and the first eight characters of the commit. Then it pushes one new
branch, `pados-factory/<run>/main`, and opens one draft. It never merges, never forces and never writes to the default
branch. It refuses when:

- a task is unfinished, the run was discarded, or the branch no longer points to the accepted commit;
- `origin` is not on github.com, the repository is archived, or it is public and the plan or the project is not `PUBLIC`;
- the project may not be sent out any more, or the repository on GitHub was made public, archived, renamed, replaced or got
  another default branch. Both are read first, again after the confirmation right before the push, and again right before
  the draft is opened (`GITHUB_REPOSITORY_CHANGED` and the codes above);
- a commit changes a file that **GitHub or a build service obeys** (`CHANGE_STEERS_GITHUB`): anything in `.github`,
  `.devcontainer`, `.circleci`, `.buildkite` or `.woodpecker`, and `action.yml`, `CODEOWNERS`, `.gitmodules`, `.gitattributes`,
  `.lfsconfig`, `Jenkinsfile` and the other usual build definitions, at any depth. Send such a change yourself after you read it;
- the title or text holds something shaped like a key (`PULL_REQUEST_TEXT_HOLDS_A_KEY`);
- the base commit is not yet in the default branch on GitHub, because older private commits would be sent too;
- any of the commits, including text that a later commit removed, holds text shaped like a key;
- GitHub already has the branch with other content.

**GitHub can run this code at once.** Workflows that start on a push or a pull request run the tests and build scripts of
the branch, with the secrets that they are given, before anybody reviewed the change on GitHub. PADOS cannot know what your
workflows do. The refusal above keeps the change from altering the workflows, not from being run by them. The confirmation
and the page say so. Read the change before you type the confirmation.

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
| Check → files and network | Windows: AppContainer without capabilities, on a window station without the person's screen, windows or clipboard. Linux: user, mount, PID, network, IPC and UTS namespaces with a new root, and a system-call filter | `Sandbox.verify` tries to read the real repository and the run's records, to write beside its tree, to connect, and to see the environment. The run refuses to start if anything succeeds |
| Check → resources | Windows: Job Object. Linux: systemd scope (cgroup v2) | Memory, processes and processor share for the whole tree; every process ends with the check |
| Export = candidate | Each file is hashed again from the disk and compared with the tree; extra, missing, linked or changed files are refused | Tree id and SHA-256 manifest are in the evidence of every check and review |

A Job Object limits and ends processes. It does not protect files or the network. That is why the access boundary is a
separate mechanism with its own test.

## What remains

- Both agents are cloud services. They receive the plan and every repository file they ask for, except files with text shaped
  like a key. Such a file is named to the agent and not shown, and the run's log says so (`FILE_WITHHELD`). A search leaves
  all of them out and names them whatever was searched, so its result does not tell what is in them. A change or a problem that
  an earlier version saved is looked at again before it is sent; when it is left out, the log says which file is the reason
  (`PREVIOUS_CHANGE_WITHHELD`, `PROBLEM_WITHHELD`). A change of such a file is refused, because its removed lines would show the key: take the key out
  yourself, make it invalid where it was issued, and start a new plan from that commit. The search knows common forms of
  keys, not every secret. The run is refused if the
  repository's classification is above what the configuration allows for the cloud.
- The Codex and Claude Code programs themselves run with the user's account. The factory relies on them to honour the
  switched-off tools and checks that they do; it does not confine the programs.
- Checks have no network, so they cannot install packages. The Python environment is copied once per interpreter and
  must already contain what they need.
- On Windows a check can read the user's part of the registry: the environment variables of the account and settings of
  programs. Windows opens them to every container. A check has no network, but its output goes to the agents when it fails.
  Keep no access key in an environment variable of the account.
- The sandboxes share the operating system's kernel; a kernel vulnerability is outside their protection.
- Linux needs a systemd user session and unprivileged user namespaces. Without them the run refuses to start.
- A reviewer model can miss a defect. The review is evidence for the person who reads the branch, not acceptance.

## Evidence

`tests/dev_factory/`: run logic (`test_dev_factory.py`), regressions for the findings of the security reviews
(`test_adversarial.py`) and escape attempts against the real sandbox (`test_sandbox.py`). Findings and results:
`docs/security/DEVELOPMENT_FACTORY_SECURITY_REVIEW_2026-12-23.md`. The pages and their routes: `test_run_pages.py`,
`test_draft_store.py`, `test_control.py`, `tests/factory_desk/`, and `test_supervised_process.py` (a real process, sandbox and
Git with scripted agents: ended by a stopping server, continued by the next one). Pull requests: `test_pull_request.py`
(a scripted `gh` and a local bare repository; no request was ever sent to GitHub). The project's level:
`test_project_level.py` and `tests/integration/test_factory_project_level_postgres.py`.

`scripts/dogfood/factory_e2e.py --out DIR` does the whole way once, on a throwaway repository. The worker is a fixed answer. With
`--real-worker claude` it is the installed Claude Code: a call to a cloud model that uses its quota. The confirmations are
typed by the script, the review by Codex is a fixed answer unless `--real-review` is given, and GitHub is a local bare
repository with a scripted `gh`; the result file names each of these. `--pg-bin` starts a private PostgreSQL for it.
Without a usable `claude`, a run with the real worker says `NOT_LIVE_VALIDATED`.
