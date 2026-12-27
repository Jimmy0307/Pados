# Installing PADOS with npm

> On Windows there is an easier way without Node.js and PostgreSQL: the [setup program](WINDOWS_INSTALLER.md)
> ([Traditional Chinese](WINDOWS_INSTALLER.zh-TW.md)). This page is for npm and for your own PostgreSQL server.

PADOS runs on your own machine. The npm package installs it, starts it and checks it. It does not install
PostgreSQL, model runtimes or models for you, and it never connects to a cloud service on its own.

> Alpha. The packages are built and tested locally; they are not on the public npm registry yet. Until they are,
> install from the tarballs you were given (see "Installing from tarballs").

## What you need

| Requirement | Notes |
|---|---|
| Windows 10/11 x64 or Linux x64 (glibc) | macOS arm64 is prepared but not available yet |
| Node.js 20 or newer | only for the `pados` command itself |
| PostgreSQL 16+ with the pgvector extension | local or on your network; PADOS uses three databases: operational, corpus and proof. The proof database must be on this computer; with a database elsewhere PADOS runs without plans and execution |
| Linux only: your distribution's libpq | Debian/Ubuntu `libpq5`, Fedora/RHEL `libpq` (usually already installed with PostgreSQL clients) |
| About 200 MB for the runtime plus your data | the default storage mode keeps a 2 GiB free-space reserve |

No Python installation is needed. PADOS brings its own.

## Install

```sh
npm install -g @pados-ai/cli
```

or run it without installing: `npx @pados-ai/cli init`.

### Installing from tarballs

```sh
npm install -g --offline pados-ai-runtime-linux-x64-0.1.0-alpha.2.tgz pados-ai-cli-0.1.0-alpha.2.tgz
```

(use `pados-ai-runtime-win32-x64-...` on Windows). Check a tarball first with its `.sha256` file:
`sha256sum -c pados-ai-cli-0.1.0-alpha.2.tgz.sha256` (Linux) or
`Get-FileHash pados-ai-cli-0.1.0-alpha.2.tgz` (PowerShell).

## Set up

1. Give PADOS the database password through the environment, never on the command line or in a file:

   ```sh
   export PADOS_DB_PASSWORD='...'          # Linux/macOS
   $env:PADOS_DB_PASSWORD = '...'          # PowerShell
   ```

   Prefer another variable name? `pados init --db-password-ref secretref://env/MY_PG_PASSWORD`.
   Prefer a libpq passfile? `pados init --db-password-ref secretref://libpq/passfile --db-passfile ~/.pgpass`.

2. Initialize:

   ```sh
   pados init
   ```

   You are asked for a storage mode (press Enter for `LIGHTWEIGHT`) and whether a browser may be paired (press Enter for
   yes). Pairing works on this computer only and needs a one-time code from your terminal. For scripts use flags:

   ```sh
   pados init --non-interactive --storage LIGHTWEIGHT --db-host 127.0.0.1 --db-port 5432 --db-user pados --db-name pados_app
   ```

   - `--create-databases` creates the three PADOS databases if your database user may create databases.
     Otherwise create `pados_app`, `pados_app_corpus` and `pados_app_proof` yourself (`CREATE DATABASE ...`).
   - `--api-port 8088` chooses the local port (loopback only).
   - `--storage STANDARD` or `FULL_LOCAL` keeps more data locally; `FULL_LOCAL` asks for `--yes`.

   `init` installs the runtime into your PADOS home, writes the configuration, applies database migrations and
   ends with a doctor report. Running it again keeps your configuration and data.

3. Start:

   ```sh
   pados up
   ```

   It prints the UI address (`http://localhost:8088/ui/operator.html`) and the API documentation (`/docs`).

4. Stop: `pados down`. Status: `pados status`. Health report: `pados doctor`.

## Work in the browser and use a local AI model

A browser needs either the control token or a pairing. If you answered no, or used `--non-interactive` or `--yes`, pairing is off:
turn it on with `pados init --browser-pairing` (on an existing installation add `--reconfigure` and your other options, or put `PADOS_IDENTITY_SESSIONS_ENABLED=true` in
`config/pados.env`), then `pados down`, `pados up` and:

```sh
pados device pair          # a one-time code to type into the web page
```

To accept a result you need a key once: open **This browser & devices** → **Security keys** → **Register a key**, use Windows
Hello, a passkey or a USB key, and run the command that the page shows ([more](../identity/ACCEPTANCE_KEYS.md)).

The simple way to turn on AI is one command, on Windows also the Start menu entry **Set up AI** (「設定 AI」):

```sh
pados ai setup               # Traditional Chinese; English with: pados ai setup --lang en
```

You choose a model and your projects by number. PADOS measures the model (minutes; it needs the graphics card alone), registers it,
shows what you are about to allow and allows it only when you type `yes` (in Chinese also 「同意」); Enter alone means No. It also sets the model for summaries
and other work and offers the restart. A cloud model is a separate, optional choice that says what leaves the computer. You can leave at
every step and run it again: finished steps are recognised.

The same steps as single commands (Ollama must already have the model). The **Models** page does the first two with the control token.

```sh
pados model measure ollama-local qwen3:8b --license Apache-2.0    # takes minutes and uses the GPU
pados model register <report file> --profile-id <id it printed>
pados model authorize <model_ref> --project <project id>
```

A language server that you installed (Pyright, basedpyright or TypeScript 7) can answer where a name is used and which problems source
files have. Allow it at the terminal with `pados language-server allow pyright`; `list` and `remove` manage what you allowed
([more](../packs/language_servers/LANGUAGE_SERVERS.md)).

After a change of models, restart PADOS. Every command explains itself: `pados model --help`, `pados device --help`.

## Where things live

| Platform | PADOS home |
|---|---|
| Windows | `%LOCALAPPDATA%\PADOS` |
| Linux | `~/.local/share/pados` (or `$XDG_DATA_HOME/pados`) |
| macOS | `~/Library/Application Support/PADOS` |

Set `PADOS_HOME` to use another directory. Inside: `config/` (your configuration, owner-only), `runtime/` (installed
versions), `data/` (everything you make: files, artifacts, pairings, model connections and saved settings), `logs/`, `cache/` (safe to delete), `state/`.

The local control token is in `config/control.token`. Tools that call the control API send it in the
`X-PADOS-Control-Token` header. Keep it private.

## Updating

```sh
pados down
npm install -g @pados-ai/cli@latest
pados update
pados up
```

`update` checks the database schema with the new version before switching. If the new version needs to migrate the
database forward, `update` stops and asks first; in scripts pass `--migrate` (or `--yes`). It then makes a backup in
`PADOS_HOME/backups`, checks it, migrates, and starts the new version once. If a step fails, it puts the databases back and
keeps the version you had (`UPDATE_ROLLED_BACK`). The backup needs `pg_dump` of PostgreSQL on your `PATH`, not older than the
server. `--without-backup` skips it; then make your own first, because nothing can be put back:

```sh
pg_dump -Fc -d pados_app -f pados_app.dump
pg_dump -Fc -d pados_app_corpus -f pados_app_corpus.dump
pg_dump -Fc -d pados_app_proof -f pados_app_proof.dump
pados update --migrate --without-backup
```

`pados backup --to PATH` saves the databases together with your files, encrypted if you add `--encrypt`: see
[Backup and restore](../operations/BACKUP_RESTORE.md).

Without that confirmation nothing is migrated and the previous version stays active (`MIGRATION_CONSENT_REQUIRED`).
The previous version stays installed: `pados update --rollback` goes back as long as the database schema still fits
it. After a forward migration use `pados update --rollback --with-backup`: the databases go back too, and what you added since
is kept in databases with another name.

## Removing

```sh
pados down
pados uninstall            # shows what would be removed (application only)
pados uninstall --apply    # removes runtimes, cache and service state; keeps config, data, logs and databases
npm uninstall -g @pados-ai/cli
```

`pados uninstall` removes only what PADOS made. Other files in `runtime`, `cache` or `state` are named and stay, for example when
`PADOS_HOME` names a folder that you also use for something else.

Removing your PADOS data is deliberately manual: `pados uninstall --all-data` prints the steps (backup, purge,
dropping your databases, deleting the PADOS home).

## Offline use

After installation PADOS needs neither npm nor the internet. To install on a machine without internet, copy the CLI
tarball, the runtime tarball for that platform and their `.sha256` files, and use the "Installing from tarballs"
command.

See also: [TROUBLESHOOTING.md](TROUBLESHOOTING.md), [INSTALLATION_ARCHITECTURE.md](INSTALLATION_ARCHITECTURE.md).
