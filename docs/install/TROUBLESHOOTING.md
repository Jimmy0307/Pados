# Troubleshooting the npm installation

This page is also for the Windows setup program: run the commands below in the PADOS terminal (Start menu). The program is described in
[WINDOWS_INSTALLER.md](WINDOWS_INSTALLER.md).

Start with `pados doctor` (add `--json` for scripts). Every failure prints a cause, a suggested action and a code.
Add `--debug` (or set `PADOS_DEBUG=1`) to see details and stack traces. Logs of the running service are in
`PADOS_HOME/logs/pados-api.*.log` (the server) and `start-*.err.log` / `start-*.out.log` (what a start printed).

| Code | What it means | What to do |
|---|---|---|
| `OWNER_FILES_IN_RUNTIME` | an earlier version wrote artifacts, pairings and model connections into its program directory | stop PADOS; move `runtime/<version>/app/runtime/artifacts` to `data/artifacts` and the files in `runtime/<version>/app/runtime/local` to `data/local`, then remove the empty `app/runtime` directory |
| `RUNTIME_PACKAGE_MISSING` | npm skipped the platform runtime package (often `--omit=optional` or `--no-optional`) | `npm install -g @pados-ai/cli` without omitting optional dependencies; offline: install the runtime tarball together with the CLI tarball (`npm install -g --offline <runtime>.tgz <cli>.tgz`) |
| `RUNTIME_VERSION_MISMATCH` | CLI and runtime package versions differ | reinstall both at the same version |
| `RUNTIME_PACKAGE_INVALID` | the runtime package does not match its manifest (corrupted or incomplete download) | reinstall; compare the tarball with its `.sha256` file |
| `RUNTIME_NOT_INSTALLED` | `init` has not run for this PADOS home | `pados init` |
| `FILE_LIST_DAMAGED`, `FILE_MISSING`, `FILE_WRONG_SIZE`, `FILE_NOT_64_BIT`, `FILE_CHANGED`, `FILE_UNREADABLE` | a program file is not what the build made; nothing was started (setup program and ZIP; also in `pados-start.log`) | run the setup program again, or unpack the ZIP into a new folder. If it comes back, look at the disk and the virus scanner |
| `FILE_IN_USE` | another program (a virus scanner, a backup, Windows itself) kept a program file open: a start waits about 20 seconds (it looks twice), the setup 30. The file is not damaged. A start or the setup changed nothing; `stop` did stop PADOS | wait a minute and choose PADOS again, or run the setup program again. If it happens again, restart the computer |
| `FILE_NOT_OF_PADOS` | a program or library (`.exe`, `.dll`, `.pyd`, `.node`) that PADOS did not install lies in its folder. Windows could load it in place of its own | find out where it comes from. Move it out of the folder, or run the setup program again: it replaces its folders and gives a file beside `PADOS.exe` the ending `.not-of-pados` |
| `WINDOWS_PART_MISSING` | Windows does not have a DLL that every Windows 10 and 11 has | install the Windows updates |
| `PROGRAM_NOT_STARTED` | Windows could not start a program of PADOS, or it crashed; the number is the Windows error | try again, then run the setup program again; keep `pados-start.log` for a report |
| `PROGRAM_TIMED_OUT` | a step did not end in time and was ended | try again; restart the computer |
| `SETUP_IS_AT_WORK` | a setup program works on this folder | wait until it has finished |
| `PATH_TOO_LONG` / `HOME_PATH_TOO_LONG` | the program or data folder has too long a path | use a shorter folder ([Folders](WINDOWS_INSTALLER.md#folders)) |
| `FILE_IN_USE` (from `delete-data`, exit code 9) | another program uses a file of the data for longer than 30 seconds. Nothing was deleted | close other programs, wait a minute and try again; if it happens again, restart the computer first |
| `DATA_PARTLY_DELETED` | a file was taken after the deletion had begun. A part of the data is deleted, and PADOS cannot be used with the rest | close other programs or restart the computer, then do the same again: that deletes the rest |
| `DATA_NOT_DELETED` | Windows did not let PADOS delete its data. Nothing was deleted | restart the computer and try again. If it does not help, look whether your account may change the data folder and the file that is named |
| `RUNTIME_IN_USE` | another program (a virus scanner, a backup, an open editor) has a file of the program copy in PADOS_HOME open for longer than 30 seconds. Your data is not affected | start PADOS again. If it happens again, wait a minute or restart the computer. If that does not help, look whether your account may change the folder that the message names: Windows gives the same answer for missing rights |
| `RUNTIME_DAMAGED` | a file of the program copy in PADOS_HOME is damaged, and the installed package has another version, or the disk is full | `pados down`; run the setup program (or install the npm package) of the version that you use; the next command repairs the copy |
| `DATABASE_NOT_STOPPED` | `pados down` could not stop the private database, and the runtime that usually does it is damaged | `pados down` again; then restart the computer before you repair or remove PADOS |
| `TOOLCHAIN_DAMAGED` | the copy of Python for the development factory is damaged and still in use | wait until the other run has ended, then start again |
| `RUNTIME_VERIFY_FAILED` | files inside `PADOS_HOME/runtime/<version>` were changed | `pados init` reinstalls the runtime; data is kept |
| `PLATFORM_UNSUPPORTED` | no runtime package for this OS/CPU | Windows x64 and Linux x64 are supported in this release |
| `NOT_INITIALIZED` / `CONFIG_MISSING` | no `config/pados.env` | `pados init` |
| `CONFIG_INVALID` | Core rejected a value (doctor lists the fields) | fix `PADOS_HOME/config/pados.env`, or `pados init --reconfigure` |
| `SECRET_REFUSED` | a password or credential-shaped value was passed | use `--db-password-ref secretref://env/<NAME>` and export the variable |
| `SECRET_IN_CONFIG` (doctor warning) | a credential is stored in the configuration file | remove it; use `PADOS_DB_PASSWORD_REF` |
| `DATABASE_UNREACHABLE` | PostgreSQL does not answer at the configured host/port | start PostgreSQL; check `PADOS_DB_HOST` / `PADOS_DB_PORT`; firewall |
| `DATABASE_AUTHENTICATION_FAILED` | wrong or missing password | export the variable named by `PADOS_DB_PASSWORD_REF` (default `PADOS_DB_PASSWORD`) in the same shell that runs `pados` |
| `DATABASE_MISSING` | the PADOS databases do not exist | at the first setup: `pados init --create-databases`, or create `<name>`, `<name>_corpus` and `<name>_proof` yourself. **If PADOS worked here before, do not create empty ones.** Look at the database names in `config/pados.env`; restore a backup with `pados restore --from <backup> --activate` (the backups of updates are in `backups` of the data folder) |
| `PADOS_BUSY` / `DATABASE_WORK_RUNS` / `DATABASE_IN_USE` | another command starts, stops, updates or saves PADOS, or uses its database; this one did nothing, and a PADOS that runs goes on running | wait until it has finished, then try again |
| `UPDATE_NOT_FINISHED` | an update runs, or it was interrupted | if none runs: `pados up`. It first puts the data back as it was before the update |
| `FOLDER_OF_ADMINISTRATORS` | PADOS ran once as administrator (an older version made folders then that only administrators can open) | To repair this, start PADOS once as administrator: right-click PADOS in the Start menu and choose “Run as administrator”, or run “pados up” in a terminal that you opened as administrator. Then restart Windows and start PADOS normally. |
| `HOME_NOT_EMPTY` | the data folder has files that PADOS did not make; nothing was changed | choose an empty or a new folder with `PADOS_HOME`, or `/HOME=` of the setup program |
| `DATA_ON_NETWORK_FOLDER` / `DATA_DISK_WITHOUT_RIGHTS` | `PADOS-Data` beside the portable program lies in a network folder, or on a disk with FAT or exFAT; nothing was changed | put the folder of PADOS on a disk of this computer with NTFS |
| `DATA_OF_ANOTHER_ACCOUNT` | `PADOS-Data` was used with another account of Windows, for example on another computer; nothing was changed | stop PADOS there, copy (do not move) its folder to the disk, and copy it from the disk to a folder of this computer |
| `DATA_FROM_ANOTHER_PLACE` | `PADOS-Data` was not used at this place before; nothing was changed or started | if it is your own data, open `PADOS.exe` in the folder of PADOS and answer Yes; if somebody else made it, delete the folder |
| `DATA_FOLDER_IS_A_LINK` | `PADOS-Data` or something in it, at any depth, is a link or junction, or has a name that ends with a dot or a space; nothing was changed. The message names it. Links inside a project folder are not refused, they are put aside | remove it or put the real folder there |
| `DATA_PATH_NOT_USABLE` | Windows cannot use the path of something in `PADOS-Data`: too long, damaged, or a link that Linux (WSL) made; nothing was changed. The message names it | shorten the names of its folders at the earlier place, delete the link, or check the disk, and copy the folder again |
| `DATA_OF_OLDER_VERSION` | `PADOS-Data` was moved to a newer version, and you said No to the conversion; the database was not converted | start `PADOS.exe` again and answer Yes, or move `PADOS-Data` back into the folder of the older version |
| `DATA_WITH_UNFINISHED_UPDATE` | an update of this data was interrupted at its earlier place; nothing was changed | put the folder back, start PADOS there once, stop it, and carry it again |
| `DATA_FOLDER_NOT_WRITABLE` | `PADOS-Data` beside the portable program cannot be written: a write-protected disk, or a folder of another account; nothing was changed | copy the folder of PADOS to a place where you may write |
| `DATA_FOLDER_NOT_USABLE` | `pados` cannot use `PADOS-Data` beside the portable program; the message ends with the reason, one of the codes above. With `NO_ANSWER` the check itself did not run | see the row of that code; with `NO_ANSWER` start `PADOS.exe`, which names a damaged program file |
| `DATA_NOT_MOVED` | the portable folder was carried to another place, and the databases could not be told | start PADOS again; the step is repeated |
| `API_NOT_ANSWERING` | PADOS runs, but its address is answered by something else | `pados down`, then `pados up` |
| `DATABASE_DRIVER_UNAVAILABLE` | Linux: libpq is not installed | install `libpq5` (Debian/Ubuntu) or `libpq` (Fedora/RHEL); PADOS never installs it for you |
| `LINUX_KERNEL_WITHOUT_LANDLOCK` / `LINUX_KERNEL_WITHOUT_SECCOMP` | this kernel cannot keep a document reader away from your files and the network, so PADOS reads no documents; the rest works | use Linux 5.13 or later with both switched on (`landlock` in `/sys/kernel/security/lsm`), on x86-64 or arm64; in a container, let its rules allow both |
| `DATABASE_TARGET_REFUSED` / `PROTECTED_DATABASE_TARGET` | database names collide with protected developer databases or with each other | choose dedicated names: `pados init --reconfigure --db-name <name>` |
| `MIGRATIONS_PENDING` | the schema is older than this version | `pados update --migrate` applies the migrations (on a fresh install, `pados init` initializes empty databases) |
| `RUNTIME_RECORD_MISSING` | `pados init` found a configuration but no readable active-runtime record (deleted or corrupt); nothing was installed or activated | restore the record from a backup, or `pados init --adopt-runtime` to activate this CLI's runtime (existing data still migrates only with `--migrate`) |
| `UPDATE_REQUIRED` | `pados init` was re-run on an existing installation with a CLI that ships a different runtime version; init never activates another runtime, and nothing was changed | `pados update` (checks migration compatibility first and asks before migrating) |
| `MIGRATION_CONSENT_REQUIRED` | `pados update` or `pados init` needs to migrate existing data forward and was not confirmed (`pados update`: non-interactive run without `--migrate`/`--yes`, or "no" at the prompt; `pados init`: run without `--migrate`, where `--yes` only confirms disk use); nothing was migrated and the previous runtime stays active | back up both databases (`pg_dump -Fc -d <name> -f <name>.dump`, same for `<name>_corpus`), then `pados update --migrate` (or, from init, `pados init --migrate`). `pados update` makes and checks such a backup itself |
| `UPDATE_ROLLED_BACK` | the migration or the first start of the new version failed; PADOS put back from the checked backup what the update had changed, and kept the version you had | start PADOS as usual; report the code in the message. Data written by the failed update is in databases named `<name>_later<time>` |
| `UPDATE_NOT_UNDONE` | the update failed and the databases could not be put back | delete nothing. Free disk space, put the named backup back if you moved it, and run `pados up`: it tries again. If that does not help, keep the backup that the message names and report the code in the details |
| `UPDATE_BACKUP_FAILED` | the backup before the migration could not be made; nothing was changed | free disk space; check `pados doctor`; try again |
| `ROLLBACK_BACKUP_NOT_USABLE` | the backup of the last update is not at its place, or is damaged; nothing was changed | put it back to the place that the message names (it may lie in cold storage), then try again |
| `ROLLBACK_OTHER_DATABASES` | PADOS uses other databases than the ones in the backup of the last update, for example a restored copy (`pados restore --activate`); nothing was changed | `pados restore --switch-back` (after several restores with `--original`), then try again |
| `DOWNGRADE_REFUSED` | this package is older than the installed version | install the newer one, or go back on purpose with `pados update --rollback` |
| `PGVECTOR_MISSING` | your own PostgreSQL server does not have the pgvector extension | install pgvector for the major version of that server ([instructions](https://github.com/pgvector/pgvector#installation)), restart the server, run `pados doctor`. The Windows setup program brings a PostgreSQL that has it |
| `PGVECTOR_NOT_ENABLED` | pgvector is installed, but your database role may not add it | an administrator of the server runs `CREATE EXTENSION vector;` in each PADOS database |
| `PRIVATE_DATABASE_FAILED` | the database that PADOS manages could not be used; the code in the message says why | see "The private database" below |
| `MIGRATIONS_INCOMPATIBLE` | the schema is newer than this version or foreign | use the matching version (`pados update --rollback` or reinstall it) or restore a backup |
| `PORT_IN_USE` | another program (or PADOS) uses the API port | `pados status`; or `pados init --reconfigure --api-port <port>`. PADOS in the Start menu takes another port by itself and says so, unless `PADOS_API_PORT` in the environment names the port or there is a remote configuration: change it there |
| `START_FAILED` | the service exited during startup | `pados doctor`; read the newest `logs/start-*.err.log`; rerun `pados up --debug` |
| `HEALTH_TIMEOUT` | the service did not report healthy in time | `pados status`, `pados doctor`; `pados up --timeout 180` on slow machines |
| `NOT_OWNED` | the recorded pid is not a PADOS process started by this CLI | nothing was stopped; the stale record was cleared |
| `SERVICES_RUNNING` | update/uninstall while PADOS runs | `pados down`, then retry |
| `NO_PREVIOUS_RUNTIME` / `ROLLBACK_INCOMPATIBLE` | nothing to roll back to, or the database was migrated forward | restore the database backup taken before the update |
| `INSUFFICIENT_DISK` | free space is below runtime size plus reserve | free space, or lower the reserve with `--min-free-bytes` |
| `CONSENT_REQUIRED` | large disk use (FULL_LOCAL or more than 1 GiB) needs consent | re-run with `--yes` |
| `PADOS_HOME_RESERVED_PATH` / `PADOS_HOME_NOT_ABSOLUTE` | unusable `PADOS_HOME` | unset it or choose an absolute directory |

## Doctor warnings that are expected on a fresh install

- `runtime: NO_LOCAL_RUNTIME`, `models: NO_LOCAL_MODELS` - no local model runtime (such as Ollama) is running. Optional.
- `readiness: CORE_DEGRADED` with `PROOF_DB_UNCONFIGURED` - the installation has no proof database, so plans cannot be
  submitted or run. An earlier release candidate never made one: put `PADOS_PRODUCT_DATABASE_NAME=<name>_proof` into
  `config/pados.env` and run `pados init --create-databases`. With a database on another computer this is expected.
- `disk_pressure: STORAGE_PRESSURED` - less than 15 % of the volume is free after the reserve. PADOS keeps running and
  avoids growth; nothing is deleted.

## The private database

The Windows setup program brings its own PostgreSQL. It runs only while PADOS runs, only for this computer, and its data is in
`PADOS_HOME/data/postgres/<major version>`. After a power loss it repairs itself at the next start; this can take minutes.

| Code | What to do |
|---|---|
| `POSTGRES_COMPONENT_MISSING`, `POSTGRES_COMPONENT_INCOMPLETE`, `POSTGRES_COMPONENT_CHANGED` | run the setup program again; your data stays |
| `POSTGRES_NOT_CREATED` | the message ends with what PostgreSQL said. If it says only `initdb ended with 0x...`, Windows did not let PostgreSQL read its own program files: do not use "Run as administrator", and install PADOS in the suggested folder |
| `POSTGRES_NOT_STARTED` | read `logs/postgres-setup.log` and the `log` folder in the database folder; often the disk is full or a security program blocks `postgres.exe` |
| `POSTGRES_DATA_MISSING` | the database folder was moved or deleted. PADOS does not make an empty one in its place. Put it back, or restore a backup |
| `POSTGRES_NEEDS_NORMAL_RIGHTS` | start PADOS once without "Run as administrator" |
| `POSTGRES_PATH_NOT_SUPPORTED` | PostgreSQL cannot read the characters of this folder name; choose another `PADOS_HOME` |
| `POSTGRES_OTHER_VERSION_PRESENT` | the data was made by another major version of PostgreSQL; use the PADOS version that made it, make a backup there, and restore it |

If its password is lost from the key store of the system, PADOS makes a new one at the next start.

## Windows notes

- `npm install` and `pados init` copy about 6,000 files; antivirus scanning can make them take one to two minutes.
- `pados down` stops the service with `taskkill` (Windows has no graceful signal for detached processes); PADOS state
  is transactional in PostgreSQL, so this is safe.
- The whole PADOS home (`config`, `data`, `logs`, `state`, `runtime`, `cache`) gets an ACL that grants only your
  account access, also when `PADOS_HOME` points outside `%LOCALAPPDATA%`. Administrators can still take ownership;
  share data deliberately (copy it out) rather than by widening this ACL.

## Reporting a problem

Attach `pados doctor --json` and `pados version --json`. Both are free of credentials. Do not attach
`config/control.token`.

## Development-only environment variables

`PADOS_CLI_DEV_PYTHON` / `PADOS_CLI_DEV_APP` (run another interpreter and app directory) and
`PADOS_RUNTIME_PACKAGE_DIR` (use an extracted runtime package) are for PADOS development only. While one is set,
every command prints `WARNING: <name> is set (development-only override ...)` on stderr. If you see this warning
and did not set the variable on purpose, unset it and re-run the command.

A home first initialised while `PADOS_CLI_DEV_PYTHON` and `PADOS_CLI_DEV_APP` were set has a configuration but no
runtime record, because the development override runs the runtime from your app directory and installs none. A later
`pados init` without the overrides therefore refuses with `RUNTIME_RECORD_MISSING` and changes nothing. If you do want
this CLI's shipped runtime activated there, run `pados init --adopt-runtime`; existing data still migrates only with
`--migrate`. `--adopt-runtime` never activates a different runtime version: an installation that records another
version still refuses with `UPDATE_REQUIRED` and points to `pados update`.
