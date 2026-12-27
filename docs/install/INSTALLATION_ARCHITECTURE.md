# PADOS npm installation architecture (NPM_INSTALLATION_V1)

Status: alpha, local packages only. Nothing in this design publishes to the npm registry; CI packs and tests
tarballs and never runs `npm publish`.

## 1. Principle: npm is the entrypoint, not an authority

`npm install -g @pados-ai/cli` gives the user one command, `pados`, that installs, configures, starts, stops,
diagnoses and updates a local PADOS. The Node CLI is a **launcher**. Everything that decides something about PADOS
state is done by the PADOS Python runtime, through code that already existed:

| Concern | Single authority (unchanged) | What the Node CLI does |
|---|---|---|
| Configuration | `pados.config.Settings` reads `PADOS_*` keys | writes the one env file once (`init`), never re-interprets it; Core validates it (`python -m pados.install validate-config`) |
| Database schema | the existing Alembic graph (`alembic.ini`, `migrations/`), targets from `Settings.operational_revision` / `corpus_revision` | asks the runtime (`migrate --check` / `migrate`) |
| Health / readiness | `pados.db.check_database`, `pados.operations.service.system_health`, `pados.execution.readiness.readiness`, `security_posture` | renders the runtime's doctor JSON |
| Storage policy | `pados.lifecycle.storage_flexibility` (`StorageBudget`, `pressure_of`) | passes the chosen mode; the mapping lives in `pados.install.storage_profile.budget_for_mode` |
| Device / runtime discovery | `pados.local_intelligence.device.DeviceProfiler`, `runtimes.describe_runtime` (loopback only) | shows the result |
| Serving | `pados.api.app.create_app` (+ static UI mount) | starts/stops the process |
| Deletion | operator-invoked `pados.lifecycle.purge` | never deletes PADOS data or databases |

The Python glue is `src/pados/install/` (`python -m pados.install doctor|migrate|storage-profile|validate-config|serve|version`).
It is composition only: no scheduler, router, configuration, storage, health or runtime authority is added.

## 2. Packages

| Package | Contents | Size (this build) |
|---|---|---|
| `@pados-ai/cli` | pure Node (>= 20), zero dependencies, no install scripts | 33.9 KB tarball, 106.7 KB unpacked, 18 files |
| `@pados-ai/runtime-win32-x64` | relocatable CPython 3.12.15, locked wheels, PADOS Core source, Alembic graph, prebuilt UI, licenses, LGPL sources | 41.1 MB tarball, 127.8 MB unpacked, 6,138 runtime files |
| `@pados-ai/runtime-linux-x64` | same for glibc x86-64 (pure-Python psycopg over system libpq, see section 9) | 53.5 MB tarball, 160.8 MB unpacked, 5,354 runtime files |
| `@pados-ai/runtime-darwin-arm64` | design-ready: package metadata and pinned CPython archive; not built or accepted | n/a |

Selection follows the esbuild/swc pattern: the CLI lists every runtime package in `optionalDependencies` with the
**exact** same version; each runtime package declares `os`/`cpu` (and `libc: glibc` on Linux), so npm installs only
the matching one. At run time `lib/platform.js` resolves `@pados-ai/runtime-<platform>-<arch>` from the CLI's own
location, then requires `package.version === cli version` and `runtime-manifest.json` to name the same platform
and version. `PADOS_RUNTIME_PACKAGE_DIR` (development-only, section 13) points the CLI at an extracted runtime
package. No `postinstall` script exists anywhere, so `npm install --ignore-scripts` changes nothing.

## 3. Runtime packaging decision (PC-H02)

Options evaluated:

1. **Relocatable standalone CPython + locked wheels + PADOS source (chosen).** python-build-standalone
   (astral-sh, release 20261003; build scripts under MPL-2.0, distributions carry CPython's PSF license and each
   component's license, which we ship) `install_only_stripped` archives, pinned by URL and SHA-256 in
   `packages/scripts/build_runtime.py`. Dependencies are downloaded at build time **only by hash**: the committed
   per-platform files `packages/scripts/runtime-wheels-<platform>.txt` list every bundled wheel as
   `name==version --hash=sha256:<hex>`, and the build runs `pip download --require-hashes --no-deps` and
   `pip install --no-index --require-hashes --no-deps` from them, re-checks every downloaded file against the list
   (`WHEEL_NOT_LISTED`, `WHEEL_HASH_MISMATCH`, `WHEEL_MISSING` fail the build), runs `pip check` (the list must be
   dependency-complete), and checks every version against `requirements.lock` (plus
   `packages/scripts/runtime-extra.lock` for a runtime pin that the lock lacks, none at present); a stale list fails with
   `HASHED_LOCK_STALE`.
   PADOS Core is shipped as source under `runtime/app/src` and put on `sys.path` by a relative `.pth` file, which
   keeps the existing `WORKTREE_IMPORT_PATH_MISMATCH` guard in `migrations/env.py` true. The build writes
   `pados-<version>.dist-info` with the entry points of `pyproject.toml` next to it, because Core finds the packs' tools
   there, and fails if the finished runtime cannot load them. Bytecode is precompiled with
   `--invalidation-mode unchecked-hash` and the runtime runs with `-I -B`, so an installed runtime stays
   byte-identical to its manifest. Bytecode is compiled with a neutral source path (`python -B -m compileall -f
   -s <runtime root> -p pados-runtime`), so no `.pyc` records the build machine's paths; the import system substitutes the real
   source path when it loads a `.pyc`, so tracebacks still point at the installed files. The user never creates a virtualenv and nothing touches PyPI at install time.
2. **PyInstaller / Nuitka single binaries (rejected).** Alembic loads migration scripts from the filesystem,
   uvicorn and pydantic use dynamic imports, and the migration guard compares real file paths; freezing would need
   per-module hooks and would hide the migration graph inside an archive. Nuitka adds a C toolchain to every
   build. Both make LGPL replaceability (section 9) harder because libraries are linked into one artifact.
3. **pip install from PyPI at `pados init` (rejected).** Needs the network at install time and resolves wheels on
   the user's machine; not offline-capable and not reproducible.

Build: `python packages/scripts/build_runtime.py --platform <linux-x64|win32-x64> --web-dist web/dist` on the target
platform, then `node packages/scripts/pack.js --out DIR --packages cli,runtime-<platform>`. The pack step stages
packages outside the repository (so repository ignore rules cannot drop runtime files), re-verifies the runtime
digest, normalizes CLI line endings and writes `.sha256` sidecars and a pack report. Before packing, `pack.js`
scans every staged file as bytes (UTF-8 and UTF-16LE, case-insensitive; file names too) for the absolute build
root (both separator styles), the user profile directory and the build root's directory name (a worktree name;
generic checkout names such as `pados` are covered by the absolute path only) and **refuses to pack** on any hit
(`PAYLOAD_CONTAINS_BUILD_PATH`); `PADOS_PACK_FORBIDDEN_PATHS` adds further strings. On a hosted CI runner
(`GITHUB_ACTIONS=true`) the profile directory is the public runner account that upstream binaries legitimately embed
(for example `/home/runner` in pydantic-core's SBOM), so there only the build root (the runner workspace) is checked. The result is recorded as
`build_path_scan` in the pack report.

Updating the hashed wheel lock (whenever `requirements.lock`, `runtime-extra.lock`, `pyproject.toml` dependencies or
the pinned CPython change):

1. On each target platform run `python packages/scripts/build_runtime.py --platform <platform> --lock`. It extracts
   the pinned CPython, resolves the runtime requirements under the lock with `pip download --only-binary=:all:`
   into an empty directory and rewrites `packages/scripts/runtime-wheels-<platform>.txt` (sorted, no timestamps).
2. Review the diff: only the intended names, versions and hashes may change; compare new hashes with the files'
   digests published on PyPI.
3. Commit the updated file(s) together with the lock change; the normal build then refuses anything else.

The PostgreSQL notice for the libpq bundled in `psycopg-binary` is vendored as
`packages/scripts/vendor/libpq-PostgreSQL-COPYRIGHT.txt` (tag `REL_17_11`, commit
`083ac033419f690758508e08c1736089384bbee8`) and checked against its SHA-256 at build time; the build fetches no
unpinned text.

`runtime/app/runtime-manifest.json` records the platform, package and product version, the CPython archive and its
SHA-256, the source commit, every bundled distribution with its wheel SHA-256, removed components (Tk/Tcl, IDLE,
ensurepip, pip, headers), and a digest over (path, size, SHA-256) of every runtime file. The same algorithm is
implemented in `build_runtime.py` and `packages/cli/lib/runtime.js`.

## 4. PADOS_HOME (PC-H03)

| Platform | Default | Reason |
|---|---|---|
| Windows | `%LOCALAPPDATA%\PADOS` | per-user, non-roaming (runtimes and local state must not roam) |
| Linux | `$XDG_DATA_HOME/pados`, else `~/.local/share/pados` | XDG base-directory convention; one root keeps backup, uninstall and data ownership simple |
| macOS | `~/Library/Application Support/PADOS` | platform convention |

`PADOS_HOME` overrides the default and must be absolute. The whole home is owner-only on every platform: POSIX
`0700` on the root and `config/`; on Windows `pados init` gives the root an explicit, non-inherited ACL for the
current user (`icacls /inheritance:r /grant:r *<SID of the user>:(OI)(CI)F`) that `data/`, `logs/`, `state/`, `runtime/` and
`cache/` inherit, wherever `PADOS_HOME` points, and `config/` gets its own explicit ACL. On Windows "owner-only"
is the explicit contract in `packages/cli/lib/home.js` (`classifyWindowsAcl`): the exact current account
(`DOMAIN\user`) must be present; the OS-trusted principals `NT AUTHORITY\SYSTEM` (S-1-5-18) and
`BUILTIN\Administrators` (S-1-5-32-544) may also be present (by qualified name or SID only). Both are on every
Windows user profile, an elevated (UAC-off) administrator such as a GitHub-hosted runner keeps them explicitly,
and both already control the machine, so their entries grant nothing new. Every other principal fails, and broad
identities (`Everyone`, `BUILTIN\Users`, `Authenticated Users`, `Guests`, `ANONYMOUS LOGON`, `INTERACTIVE`,
`NETWORK`) are rejected by name and SID. PADOS itself grants only the current account. The drive-root `pados` directory of the system drive
(the developer checkout location) is always refused. The Node and Python resolvers are tested against the same
vectors (`packages/cli/test/fixtures/home-vectors.json`).

```
PADOS_HOME/
  config/     pados.env (PADOS_* keys), control.token, storage-profile.json   owner-only (0700/0600; Windows ACL: owner [+SYSTEM, Administrators])
  runtime/    <version>/ (verified copy of the runtime package), current.json (active + previous + history)
  data/       workspace/, objects/, artifacts/, corpus/ and local/ (pairings, model connections, catalog, saved settings)
  logs/       pados-api.<number>.log (server, bounded); start-<timestamp>.out.log / .err.log (start output, last 10)
  cache/      EPHEMERAL (rebuildable; removed by application-only uninstall)
  state/      services.json (pid, instance id, endpoint) for up/down/status
```

## 5. Configuration and secrets (PC-H04)

`pados init` writes `config/pados.env` once, in the format Core already reads. The process environment overrides it
(the precedence pydantic-settings already applies to `.env`). Credentials are never written:

- `PADOS_DB_PASSWORD` is always empty in the file. `PADOS_DB_PASSWORD_REF` is a SecretRef in the existing PADOS
  syntax: `secretref://env/<NAME>` (resolved in memory at launch from that environment variable) or
  `secretref://libpq/passfile` (libpq reads `PGPASSFILE`/the default passfile, or the server uses trust/peer
  authentication; `PADOS_DB_PASSFILE` may name the file). An empty value never falls back to Core's development
  default password.
- `--db-password` is refused; credential-shaped values are refused before anything is written.
- The local control token (Core's existing `pados init` behaviour) is generated into `config/control.token`
  (owner-only) and only its SHA-256 goes into the configuration. This is the one locally generated credential; it
  never leaves the machine and is not a user credential.
- Doctor reports `SECRET_IN_CONFIG` if a credential appears in the file and checks owner-only modes on POSIX.

Database names default to `pados_app` (operational), `pados_app_corpus` (corpus) and `pados_app_proof` (proof: the
approved scope of each project, without which no plan can be submitted or run); the developer databases
(`pados_local_runtime`, `pados_corpus_runtime`, `pados_proof_runtime`) are refused by the existing doctor rule. All
three are created and migrated by the same commands; the proof lane follows the fixed sequence of
`docs/product/QUICKSTART.md`. Core accepts it only on this computer: with a database elsewhere it stays unconfigured and
readiness reports `CORE_DEGRADED` / `PROOF_DB_UNCONFIGURED`.

## 6. Storage modes (PC-H05)

`--storage LIGHTWEIGHT|STANDARD|FULL_LOCAL` (default `LIGHTWEIGHT`) maps onto `StorageBudget` fields in exactly one
function, `pados.install.storage_profile.budget_for_mode`; the profile file is a plain document of those fields so
configuration loading can read it without the installer.

| Mode | min_free_bytes | cache_budget_bytes | max_local_residency_bytes |
|---|---|---|---|
| LIGHTWEIGHT | 2 GiB | 512 MiB | 64 MiB (larger artifacts by reference) |
| STANDARD | 5 GiB | 4 GiB | 1 GiB |
| FULL_LOCAL | 10 GiB | unlimited | unlimited |

Model weights are always `EXTERNAL_REFERENCE` (runtime-managed, never copied). `FULL_LOCAL` and any installation over
1 GiB need `--yes` (or interactive consent). `--min-free-bytes` overrides the reserve; init refuses when free space
is below runtime size plus reserve, and doctor turns `pressure_of` into PASS / WARNING / BLOCKED.

## 7. Commands

| Command | Behaviour |
|---|---|
| `init` | resolve and verify the runtime package, check disk, copy it into `runtime/<version>`, write config + token + storage profile, validate config with Core, check the database lanes; migrate them through Alembic when reachable (`--create-databases` creates missing lane databases); print doctor. Re-running keeps configuration (`--reconfigure` rewrites it; data is never deleted). Never installs PostgreSQL, model runtimes or models and never contacts a cloud service. |
| `doctor` | PASS / WARNING / BLOCKED for core, configuration, database, migrations, storage, disk_pressure, device, runtime, models, network, providers, readiness, security; `--json`; no secrets |
| `up` | preflight (`migrate --check`, port), start `python -I -B -m pados.install serve --instance-id <uuid>` detached, wait for `/health` = ok, print UI (`/ui/`) and API (`/docs`) |
| `down` | stop only a process whose command line carries the recorded instance id and `pados.install`; otherwise refuse and clear the stale record |
| `status` | service record, identity check, `/health`, `/ready` |
| `update` | activate the runtime shipped with this CLI (section 8) |
| `version` | CLI, runtime package, active runtime, PADOS versions |
| `uninstall` | application-only removal (runtimes, cache, state) as a dry run unless `--apply`; `--all-data` prints a manual plan only |
| `storage` | `cleanup` and `move-backup`: a preview, then a confirmation bound to it (`docs/operations/OPERATIONS_GUIDE.md`) |
| `runtime`, `model`, `node`, `config` | reserved, print "not yet available" (exit 3) |

Failure UX: expected failures print `PADOS could not start.` / `Cause: ...` / `Suggested action: ...` / `Code: ...`,
exit non-zero and show no stack trace; `--debug` or `PADOS_DEBUG=1` adds details and the stack. The Python side
returns coded JSON (`{"ok": false, "code": ...}`) with the same rule.

## 8. Update and rollback (PC-H06)

`npm install -g @pados-ai/cli@<new>` installs the new CLI and runtime package; `pados update` then:

1. refuses while PADOS is running (`pados down` first);
2. copies and verifies the new runtime into `runtime/<new>` (the previous one stays);
3. runs the **new** runtime's `migrate --check`: `CURRENT` -> switch; `UPGRADE_AVAILABLE` -> apply the Alembic
   upgrade to the new targets, then switch; `INCOMPATIBLE` / unreachable -> stop, keep the old version active.
   A forward migration needs explicit consent: `--migrate` or `--yes`, or an interactive yes to a prompt that
   shows the pending lanes and the `pg_dump` backup advice. Without it (for example in a script) update refuses
   with `MIGRATION_CONSENT_REQUIRED`: nothing is migrated and the previous runtime stays active. `--no-migrate`
   always refuses;
4. before a migration makes a backup of the databases in `PADOS_HOME/backups` and reads it again
   (`pados.install.update_safety.save`); without a good backup nothing is migrated;
5. starts the new version once on the configured port and stops it (skipped if another program has the port);
6. records `{version, directory, previous, backup, refused, history}` in `runtime/current.json`.

If the migration or the start fails, `update_safety.undo` restores the backup into new databases, exchanges the names, and keeps
the changed ones as `<name>_later<time>`. The old runtime stays active and the digest of the refused one is remembered, so that
the launcher does not try it at every start (`pados update` by hand does).

**Same version, other content.** `update` compares the digest in the runtime manifest, not only the version. Another build with the
same version is installed in `runtime/<version>+<digest>`. A lower version is refused (`DOWNGRADE_REFUSED`). The rule for numbers is
in `docs/product/VERSIONING_POLICY.md`; `pack.js` enforces it with `packages/released-versions.json`.

`pados update --rollback` re-activates the previous runtime only if its own `migrate --check` says the database is
`CURRENT` for it; if the newer version migrated the schema forward, rollback is refused with
`ROLLBACK_INCOMPATIBLE`. `--with-backup` first takes the databases back to the backup of that update. Semantic state, receipts,
configuration and artifacts are never modified by update except through the Alembic upgrade.

## 9. Licensing of the bundles (PC-H07)

- Packages declare `"license": "AGPL-3.0-only"` (owner decision OD-1) and ship the repository `LICENSE` (the verbatim
  GNU AGPL v3 text) and `NOTICE`. `pack.js` refuses or warns if the `LICENSE` text and the declared license ever
  disagree, and the pack report records the check.
- Each runtime package ships `THIRD_PARTY_NOTICES.md` (component, version, license from package metadata) and
  `runtime/licenses/` with the CPython license, the python-build-standalone component licenses, every bundled
  distribution's license files, the web UI licenses (`THIRD_PARTY_LICENSES/`) and native-library texts.
- **psycopg (LGPL-3.0-only).** Shipped unmodified and replaceable, used through its public API; its sdists
  (`psycopg`, and `psycopg-c` for `psycopg-binary`) are included in `runtime/sources/` as corresponding source.
- **Windows:** `psycopg-binary` is bundled. Its vendored native libraries are libpq (PostgreSQL License) and OpenSSL 3
  (Apache-2.0); both texts are in `runtime/licenses/native/`.
- **Linux:** the manylinux `psycopg-binary` wheel also vendors LGPL libraries (libcrypt, libkeyutils) whose exact
  corresponding source we cannot pin, so the compliant option is chosen: the Linux runtime ships pure-Python psycopg
  over the distribution's own libpq. Doctor reports `DATABASE_DRIVER_UNAVAILABLE` with the package to install if
  libpq is missing; PADOS never installs it.
- certifi (MPL-2.0) is shipped in source form (its covered files are the source).
- Residual: legal review before any public distribution, as the third-party license audit already requires.

## 10. Offline

After `npm install`, nothing needs the npm registry or PyPI: the runtime is inside the platform package and is copied
from there. Offline bundle path (future): ship the CLI tarball, the platform runtime tarball and their `.sha256`
files together; install with `npm install -g --offline <runtime>.tgz <cli>.tgz` (tested in acceptance), or extract the
runtime tarball and set `PADOS_RUNTIME_PACKAGE_DIR` before `pados init` (development-only, section 13).

## 11. Security

- API binds to loopback only (Core's `assert_localhost_binding`); `pados init` refuses non-loopback hosts.
- Config, token and storage profile are owner-only; `down` verifies process identity before signalling.
- The CLI and runtime never contact a cloud service; runtime discovery probes loopback endpoints only, and the device
  profiler's route check sends no packet.
- Child processes run with `-I -B` (no user site, no `PYTHONPATH`/`PYTHONHOME` influence, no bytecode writes).
- No install scripts; CI has no publish step, `permissions: {}` and SHA-pinned actions.

## 12. Platforms

| Platform | Status |
|---|---|
| Linux x64 (glibc) | built, packed, fresh install / init / doctor / up / down / restart persistence / update / rollback accepted |
| Windows x64 | built, packed, fresh install / init / doctor / up / down / restart persistence / update / rollback accepted (database reached through an SSH-forwarded loopback port to a disposable pgvector container) |
| macOS arm64 | design-ready (package, pinned archive, PADOS_HOME rule); not built; CI job present but disabled |

## 13. Development-only overrides

These environment variables exist for developing and diagnosing the CLI. They are honoured by the shipped CLI (the
environment is trusted), but every `pados` command prints a `WARNING: <name> is set (development-only override ...)`
line on stderr while one is set. Do not set them for normal use.

| Variable | Effect |
|---|---|
| `PADOS_CLI_DEV_PYTHON` + `PADOS_CLI_DEV_APP` | run PADOS with any interpreter and app directory instead of the installed, digest-verified runtime |
| `PADOS_RUNTIME_PACKAGE_DIR` | use an extracted runtime package directory instead of the npm-installed one (its manifest is self-attested) |

## 14. Windows setup program and portable ZIP

`packages/installer/` builds both from the two npm packages, unchanged, plus three parts:

```
%LOCALAPPDATA%\Programs\PADOS\          chosen in the setup; the ZIP has the same content
  package/     @pados-ai/runtime-win32-x64    cli/   @pados-ai/cli    node/   node.exe and its license
  postgres/    PostgreSQL 18 with pgvector (component.json: pins and digest)
  pados.cmd, PADOS Terminal.cmd, Set up AI.cmd, Start PADOS.cmd, Stop PADOS.cmd, pados.ico, README.txt, licenses
  install.txt  version, app id and a PADOS_HOME other than the default, and complete=yes as the last line; written by the setup, absent in the ZIP
```

**Parts.** `components.json` pins each download by address and SHA-256; none is in git. `build_postgres.py` takes the EnterpriseDB
Windows archive (its programs must carry a valid signature of EnterpriseDB), removes what PADOS does not use, compiles pgvector from
its pinned source with MSVC, and adds the Visual C++ runtime next to the programs. EnterpriseDB publishes no digest, so that pin was
computed from the first download. The compiled `vector.dll` is not bit-identical between two builds; `component.json` records it.
**A new part** gets an entry in `components.json`, a build script that writes
`build/<name>/component.json` with its pins and tree digest, its name in `FOLDERS` of `build_installer.py`, and its folder in the
four lists of `pados.nsi`. No such part exists yet. The engine and model for
search by meaning are not a part of the package: `pados model embedding install` downloads them, when a person asks for it, into the
model folder (`docs/product/KNOWLEDGE_BASE.md`). A package that brings them along would use this slot and `install --from`.

**Private database** (`pados.install.local_postgres`). One cluster per PADOS_HOME in `data/postgres/<major>`, listening on 127.0.0.1
only, on a free port that is written to `pados.env`, `scram-sha-256` for every connection, with a random password for a role that is no
superuser. `PADOS_DB_MANAGED=true` marks it. Every command that needs it starts it and stops it again; `up` leaves it running and
`down` stops it. PADOS stops only the server whose data folder is its own; it never looks for a service. A server that a crash left
behind is recovered by PostgreSQL itself. An update to another major version of PostgreSQL is not automatic yet.

**One change at a time.** Commands that start, stop, update, restore or delete take one lock per PADOS_HOME: a named pipe on Windows,
an abstract socket on Linux, which the system releases when its owner dies (`packages/cli/lib/lifecycle-lock.js`,
`pados.install.lifecycle_lock`). `migrate`, `update-data`, `restore` and the stop of the private server also take `state/data-work`,
and Alembic holds `state/migration` in its own process, so an orphaned migration is ended before anything else touches the data. The
programs that use the private server are listed in `state/postgres-users`; it stops only when none is left.

**Interrupted update.** After the backup and before the migration, `runtime/current.json` gets `pending` (backup, version that can
undo it), written to disk first. Activation removes it. While it exists no command uses the databases; `up`, `update`, `backup --to`
and `restore --activate` first take the update back, or complete a rollback (`packages/cli/lib/recovery.js`). The exchange of the
databases is written to `state/database-exchange.json` before the first rename and completed after a crash.

**Data folder.** `pados-home.json` marks a folder that PADOS made itself in an empty place and names the program folders that use it.
Only a marked folder is ever deleted, by known names. `state/setup-unfinished` exists until PADOS ran once: only then may the launcher
create databases. Later a missing database is an error.

**Stop.** Whoever stops PADOS first takes the lock of the commands, then those of the database server and of work on the data, and only then
ends the API (`stop_when_told` in `postgres_cli.py`). For a damaged program `launcher/halt.c` takes the locks of the commands and of the
data, not that of the database server. So a refusal changes nothing, and
no such work begins between the look and the stop. In a terminal `pados down` ends the API also while another command uses the database, and
says so; the setup, the uninstaller, "Stop PADOS" and `delete-data` refuse then (`--unless-in-use`). They wait up to 30 seconds for each of
three things: a start of PADOS, another command, the data. Without a readable `config/pados.env` the lock of the data still counts, and a
database server is stopped only if it runs from the data folder of this PADOS. A runtime in use that is older than this order (STOP-ORDER in
the register) ends the API first, as before.

**Data beside the portable program** (`pados.install.moved_home`). `PADOS-Data` beside `PADOS.exe`, without an `install.txt`, is PADOS_HOME;
the launcher, the CLI and the start programs decide it in the same way, and `PADOS_HOME` comes first. `pados-home.json` names the last place. When the database starts
at another place, the stored paths in the databases (the list that a restore uses), `remote.json`, `activation.json` and `pados.env` get
the new one, and the mark is written last; the begun move is noted first, so it can be repaired from any place. No digest and no trigger covers
those columns: receipts name a path below its store, evidence the content. Records of what happened keep the old path. `data_place` refuses a network folder and a disk without access rights, and gives
the folder the access list of PADOS: a copy has the one of its new place. Folders of another account are refused, not opened. The entries in
the Credential Manager are bound to the place, so a new place gets a new control token and database password, and the start page says that
other keys must be entered again. An installed PADOS never does any of this.

*Whose data is it?* The first start at a place writes a random mark into `pados-home.json` and into the Credential Manager, bound to the place.
When they do not fit, only the window of `PADOS.exe` can go on (`data_place`, `desktop_texts.ask_whose`): `--yes`, `--json`, `--quiet`, the
sign-in entry, the CLI (which asks the runtime of the program folder first) and `python -m pados.install` refuse. After the yes `carried_data`
moves everything into `before-<time>` at the top of the folder, which nothing reads, except what stands on its short lists: the stores of projects and
documents, backups, models, the cluster of this major version, `settings.json` with plain values, two records of deletions, and a runtime that equals the
package file by file, under the version of the package. `pados.env` is written again (`carried_settings`): each setting has one decision (kept with a form,
folder of this home, written by PADOS, left out), a test demands one for every new setting, and an unknown one is left out. The mark, `current.json` and
paths of the folder decide nothing; its earlier places are only text that is looked for in the databases. A new file that PADOS keeps in its home has to be added to these
lists, or it is lost for the person at the next place. PADOS writes the configuration of the cluster and **does not check the database**: no check could be trusted, because the
database itself answers the questions and runs its own code while it does (a look in single-user mode was tried and removed). A link below `data/workspace/<project>/`
or `data/restored-<time>/projects/<project>/` is renamed itself into `before-<time>` and never followed; any other link is refused. The folder is walked with `\\?\` paths (`long_paths`), because Windows ends paths at
259 characters by default, and `before-<time>` of an earlier take-over is not looked into. Two starts at the same moment do this one after the other, with a lock in the temporary folder of
the account, because nothing is written into the data folder before the yes. For a damaged program `launcher/halt.c` cannot look at the mark:
it writes nothing there, not even `api.stop`, and ends only programs of the program folder and of the data folder in use. The answer of the person is the only boundary; see PORTABLE-FOREIGN-DATA in the register.

**The server on the port.** For the private database libpq gets `require_auth=scram-sha-256`, so a program that took the port cannot
ask for the password. The API proves its instance id with an HMAC at `/health/instance` before the launcher sends a token.

**Start programs** (`packages/installer/launcher`). `PADOS.exe` (no console) and `pados-run.exe` (console) are the only doors: Start menu,
sign-in, `pados.cmd`, the setup and the uninstaller use them. They are small C programs with the C runtime inside, because the check must
work when Python, Node.js or any other file is damaged. Windows PowerShell could do it too, but it needs about a second to start and a
policy can forbid it. They compare every file with `pados-files.txt` (size, SHA-256; the list ends with its own hash), check that Windows
has the DLLs that the programs name, and only then start Python or Node. There is no cache: 8,000 files take well under a second with
several threads, and a cache could hide a change. The setup and the uninstaller bring their own copy, so a damaged one does no harm.
Children never get `CREATE_DEFAULT_ERROR_MODE`, so a program that Windows cannot load ends with an error code and shows no window. (`Exec` and
`ExecWait` of NSIS set that flag; that is why the setup uses them only for `PADOS.exe`.) The Python side has limits for its own steps; the
start programs have one more for each command, and end exactly the processes of that command (a job object; without one nothing starts).
At the limit either the command or the start program gives the answer, never both: an event that only one of them can take decides it
(`pados.install.launcher_turn`). A command that took it has done its work and gets 30 seconds to end.
A command that a person types in the terminal has none, and the setup and the uninstaller use no such command. A program or library in the
folder that is not in the list is refused as well. The Node command line compares the runtime in PADOS_HOME with its manifest before Python starts from it, and copies
it again when the program folder has the same version. The list finds damage. It is not a signature: who can write in the folder can also
write the list.

**Launcher** (`pados.install.desktop`). `PADOS.exe` runs the packaged `pythonw.exe -I -B -m pados.install.desktop`. It does
the first setup, the update after a new setup, the start and the pairing by running the `pados` command beside it, without
`NODE_*`, `PYTHON*` and the development overrides. The pairing link is `/ui/operator.html#pair=<code>`: the code is valid once, for
five minutes, needs the control token to be made, and is not sent to a server as part of the address; the page removes it from the
address. The progress page is a loopback server with a random path that checks `Host` and accepts no input.

**Setup** (`pados.nsi`, NSIS). For one account; it writes only its folder, the Start menu folder, one uninstall key below `HKCU`, and
the optional shortcut for sign-in. It refuses a folder with foreign files, stops PADOS before an upgrade and
copies the new version into the folder `new-<build>`, or `new-<another number>` when a program uses a file of the one that an earlier run left. `PADOS.exe` compares every copied file with the list. Only then the old folders are
moved aside and the new ones into their place, and back if that fails (`launcher/switch.c`; it only renames). `setup.pending` lists what
this exchange moves; after an interruption the next setup, or the next start of PADOS, first restores the complete old version. Before old
folders are deleted, junctions in them are taken away (`launcher/links.c`). `setup.lock` is open for the setup alone, so a second one on the same folder is refused and nothing starts from it. The program that moves
folders has `setup.switch` open in the same way, because it can outlive a killed setup (`launcher/locks.c`). If the
program is damaged, the copy of `PADOS.exe` in the setup stops it (`launcher/halt.c`): it asks the server to end, ends the programs that
run from the program folder or from the runtime in the data folder (not while an update, a backup or a restore is at work), and sends PostgreSQL the signal of `pg_ctl stop -m fast`. Then
`guard.ps1` looks whether anything still runs there or with the data, and the setup goes on only if nothing does. Outside the user profile it also checks the owners and rights of all folders above. The uninstaller deletes only what the setup made, and data only on request. Before the first file goes it stops PADOS and then looks for a file that a program has open, or runs from: such a file stops it after 30 seconds with nothing removed. It looks at the program first
(`launcher/free.c`), then `delete-data` looks at the data (`pados.install.in_use`), and only then the data is deleted, before the program. `setup.lock` is held all the time, so nothing of this program folder starts in between; `delete-data` stops PADOS once
more itself, for one that another folder started with the same data. **Not looked at** are, of the program, `pados-start.log`, `install.txt`, `uninstall.exe`, the files `setup.*`, the shortcuts and what an earlier version left (`*.old`, `old-…`, `new-…`);
of the data, what PADOS does not delete (models, files of the owner) and what a link or junction points to; and everywhere what this account may not open. When one of these cannot be deleted, or a file is taken after the look, the
deletion of the program is tried for 30 seconds, and then the message names the file; the data may be gone then, and the message says so.

Before its first change the setup compares the free space with what it needs: the files, the same once more for the file into which the setup program unpacks itself in `%TEMP%` (on the disk of `%TEMP%`, when that is another one), and 200 MB in reserve. Neither the setup nor
the programs are signed by PADOS. Signing needs a certificate of the owner and is not part of the build.

**Passwords and keys** (`pados.enterprise.key_store`, [OS_KEY_STORE.md](../security/OS_KEY_STORE.md)). Windows Credential Manager, or the
Secret Service of a Linux desktop. Entries belong to one PADOS_HOME. The configuration refers to the password as `secretref://os/database`. Environment variables come first, except for the password
of the private database.

**Folder names.** Everything uses UTF-16 paths except PostgreSQL, which reads them in the code page of Windows. `usable_path`
(`pados.install.local_postgres`) gives it the short name of a folder with other characters. Not every disk makes short names, so the setup
asks `PADOS.exe names` before a new installation writes anything (`launcher/names.c`): it makes and removes an empty folder with such a name.
A backup never gives `pg_dump` a path: PADOS reads the dump through a pipe and writes the file. The script that a restore needs for an older
server gets the short name, or `BACKUP_PATH_NOT_SUPPORTED`.

**Rights.** Setup, uninstaller and `stop` never switch on a privilege. Started as administrator they can also end programs of this
installation that the normal account may not end; they look only at programs of PADOS in this program folder and in its runtime folder.

**Acceptance.** `packages/installer/acceptance/run.py` installs into a new folder under a random app id and writes an evidence file.
