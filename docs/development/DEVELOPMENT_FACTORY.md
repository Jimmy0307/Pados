# Development factory

`pados factory` works through an approved development plan without supervision, using the Codex and Claude Code
command lines already signed in on this computer. It produces a branch for a person to review. It never merges,
pushes, or changes a branch it did not create.

It is a development tool beside the P7 Authority Core, not part of it. It imports no scheduler, approval, CAS or
memory code, and "finished" means *ready for human review*, not accepted.

Diagram: `docs/architecture/public/development-factory-2026-12-23.mmd`.

## Use

```text
pados factory draft "goal" --out plan.json ...     a local model proposes tasks; nothing runs
pados factory start plan.json                      shows the plan and what leaves the computer; a person types the digest
pados factory show plan.json                       shows everything the plan would allow
pados factory run | status | decide                work or continue, inspect, answer a Decision Request
```

`--help` on each command lists the options. A plan names its goal, base commit, tasks (objective, writable paths, checks,
risk, worker, dependencies), the exact check commands, and limits for repairs, agent calls, time and memory. Any change
to a plan after approval stops the run.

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
`docs/security/DEVELOPMENT_FACTORY_SECURITY_REVIEW_2026-12-23.md`.
