# Operations guide

For the person who runs PADOS on their own computer. The page **維運 (Operations)** in the Control Center shows most of
this; `pados doctor` checks it in a terminal. When something failed, see [`RECOVERY_RUNBOOKS.md`](RECOVERY_RUNBOOKS.md).
Backups have their own page: [`BACKUP_RESTORE.md`](BACKUP_RESTORE.md).

## What the page can do

| Section | A paired browser | Only the control token | Only the terminal |
|---|---|---|---|
| Health, storage, logs, metrics | read | | `pados doctor` |
| Cleanup | see the preview | delete what was previewed | `pados storage cleanup` |
| Backups | list and check | | create, encrypt, restore, change the passphrase, move |
| Sign-in and device records | read and filter | | |

A passphrase is never entered in the browser. It would be safe on the wire (this computer only), but it would also exist
in the page's memory, in reach of browser extensions, and PADOS has to be stopped for a backup anyway. The page shows the
exact command instead.

## Logs

Every PADOS process writes numbered files, `pados-<component>.<number>.log` (`api`, `node`, `remote`). A full
file is closed and a new one started; the oldest is deleted. Nothing is renamed, so this works on Windows while another
program has a file open.

| Setting | Default | Meaning |
|---|---|---|
| `PADOS_LOG_DIR` | `<PADOS_HOME>/logs` in an installation, or `logs` beside the artifacts in a checkout | where they go |
| `PADOS_LOG_MAX_BYTES` | 10485760 (10 MiB) | size of one file |
| `PADOS_LOG_FILES` | 5 | files per component |

Also bounded: what a start prints (`start-*.log`, the last 10 starts), and the web server's output (5 MiB per run; the
launchers overwrite it at each start). Log files of earlier versions (`api-*.log` and similar) are **not** deleted by
themselves: they appear in the cleanup preview. Evidence, audit records and research are not logs and never rotate.

Passwords, tokens, keys, cookies and connection strings are replaced by `[REDACTED]` before anything is written. One
module does this for logs, error answers, metric labels and `pados doctor`: `src/pados/operability/redaction.py`.

## Storage

- **Budget.** The storage policy may set a budget per project. The page shows `WITHIN_BUDGET`, `NEAR_BUDGET` (from 85 %)
  or `OVER_BUDGET`. A budget warns; it never deletes and never stops work.
- **Cleanup.** `pados storage cleanup` lists expired runtime logs (after 14 days), rebuildable cache and leftovers of an
  interrupted restore (after one day). It deletes only after `--confirm HASH --at TIME`, the two values of that preview. The preview is
  valid for 15 minutes, and if any file changed in between, nothing is deleted. Documents, evidence, backups, decisions,
  audit records and research are never included.
- **Equal files** and **model caches** are only reported. Artifacts are referenced by hash from the records, and model
  files belong to the model runtime.

## Sign-in and device records

The table `identity_audit_events` can only grow: the database refuses changes and deletions. It records pairing codes,
paired and revoked devices, sessions created, ended and expired, single sign-on, step-ups, enrollments, and refusals. It
holds no token, code, session id or network address; a session appears as the start of its stored hash.

Events are first written to an owner-only file and then to PostgreSQL. If an event cannot be written at all:

| Event | Then | Why |
|---|---|---|
| pairing code, paired device, sign-in, session, step-up, enrollment | **refused** (`IDENTITY_AUDIT_UNAVAILABLE`) | no access without a record |
| device or session revoked, logout, expiry | **done**, and the loss is counted | ending access must never fail |
| a refused attempt | stays refused, and the loss is counted | the refusal is what protects |

The count is `pados_identity_audit_dropped_total`, with an alert rule. Refused attempts are grouped (one event, then the
number of repetitions per 10 minutes) and may use only half of the 4 MiB on disk, so an attacker can neither fill the
disk nor lock the owner out.

## Metrics

`GET /metrics` on the API. `deploy/observability/` has alert rules and a Grafana dashboard; see
[`METRICS_AND_TRACE.md`](METRICS_AND_TRACE.md). PADOS works without them.

## Learning files

`PADOS_LEARNING_CONFIG` may name a JSON file with the places of the learning stores. `/health/ready` then says whether
they are readable and unbroken; see [`HEALTH.md`](HEALTH.md).
