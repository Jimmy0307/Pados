'use strict';
// Failure UX: every expected failure is a PadosError with a code, a plain cause and a suggested action.
// Stack traces are shown only with --debug or PADOS_DEBUG=1.

const CATALOG = Object.freeze({
  PLATFORM_UNSUPPORTED: ['This platform is not supported by this PADOS release.', 'see docs/install/INSTALLATION_ARCHITECTURE.md (supported platforms)'],
  RUNTIME_PACKAGE_MISSING: ['The PADOS runtime package for this platform is not installed.', 'reinstall with optional dependencies enabled: npm install -g @pados-ai/cli (do not use --omit=optional)'],
  RUNTIME_VERSION_MISMATCH: ['The PADOS runtime package version does not match the CLI version.', 'reinstall both together: npm install -g @pados-ai/cli'],
  RUNTIME_PACKAGE_INVALID: ['The PADOS runtime package is incomplete or corrupted.', 'reinstall: npm install -g @pados-ai/cli'],
  RUNTIME_NOT_INSTALLED: ['PADOS has not been initialized on this machine.', 'pados init'],
  RUNTIME_VERIFY_FAILED: ['The installed PADOS runtime failed verification.', 'pados init (reinstalls the runtime; your data is kept)'],
  RUNTIME_DAMAGED: ['A program file of the installed PADOS is damaged. Your data is not affected.', 'pados down, then run the setup program of the version that you use again, or reinstall the npm package of that version; the next start repairs the copy'],
  RUNTIME_IN_USE: ['PADOS could not renew its program files, because another program has some of them open. Nothing was changed, and your data is not affected.', 'start PADOS again. If it happens again, wait a minute or restart the computer. If that does not help, check that this account may change the folder'],
  HOME_PATH_TOO_LONG: ['The path of the PADOS data folder is too long for Windows. Nothing was copied.', 'choose a shorter folder with PADOS_HOME (docs/install/WINDOWS_INSTALLER.md, "Folders")'],
  NOT_INITIALIZED: ['PADOS has not been initialized (no configuration found).', 'pados init'],
  PADOS_HOME_RESERVED_PATH: ['PADOS_HOME points to a reserved location (the drive-root pados directory of developer checkouts).', 'unset PADOS_HOME or choose another directory'],
  PADOS_HOME_NOT_ABSOLUTE: ['PADOS_HOME must be an absolute path.', 'set PADOS_HOME to an absolute directory'],
  INSUFFICIENT_DISK: ['There is not enough free disk space for the requested installation.', 'free disk space or lower the reserve (--min-free-bytes)'],
  CONSENT_REQUIRED: ['This action may use a large amount of disk space and needs explicit consent.', 're-run with --yes'],
  CONFIG_INVALID: ['The PADOS configuration has invalid values.', 'pados doctor (shows the invalid fields), then fix the configuration file'],
  CONFIG_EXISTS: ['A PADOS configuration already exists.', 'keep it, or re-run with --reconfigure (data is never deleted)'],
  SECRET_REFUSED: ['Credentials are never written to PADOS configuration.', 'pass a SecretRef instead: --db-password-ref secretref://env/<NAME>'],
  DATABASE_UNREACHABLE: ['PostgreSQL is not reachable.', 'pados doctor'],
  DATABASE_AUTHENTICATION_FAILED: ['PostgreSQL rejected the credentials.', 'set the variable named by PADOS_DB_PASSWORD_REF, then: pados doctor'],
  DATABASE_MISSING: ['A PADOS database does not exist.', 'first setup: pados init --create-databases; if PADOS ran here before, do not create an empty one: restore a backup, or see the troubleshooting guide'],
  MIGRATIONS_PENDING: ['Database migrations are pending.', 'pados update --migrate (it makes and checks a backup first); for a first setup: pados init --create-databases'],
  RUNTIME_RECORD_MISSING: ['A PADOS configuration exists but no active runtime is recorded (the runtime record is missing or unreadable); nothing was installed or activated.', 'restore the runtime record from a backup, or confirm activating the runtime this CLI ships: pados init --adopt-runtime (existing data still migrates only with --migrate)'],
  UPDATE_REQUIRED: ['This PADOS installation runs a different runtime version than this CLI ships. pados init never activates another runtime version; nothing was changed.', 'pados update (checks migration compatibility first and asks before migrating)'],
  MIGRATION_CONSENT_REQUIRED: ['This update must migrate the database forward; that needs explicit confirmation. Nothing was migrated and the previous runtime stays active.', 'run: pados update --migrate (it first makes a backup with pg_dump and checks it)'],
  MIGRATIONS_INCOMPATIBLE: ['The database schema does not match this PADOS version.', 'pados doctor; use the matching version (pados update --rollback) or restore a backup'],
  DATABASE_DRIVER_UNAVAILABLE: ['The PostgreSQL client library (libpq) was not found.', "install your distribution's libpq package (Debian/Ubuntu: libpq5; Fedora/RHEL: libpq), then: pados doctor"],
  PGVECTOR_MISSING: ['This PostgreSQL server does not have the pgvector extension.', "install pgvector for the server's major version (https://github.com/pgvector/pgvector#installation), or use the PADOS installer, which brings its own PostgreSQL; then: pados doctor"],
  PGVECTOR_NOT_ENABLED: ['pgvector is installed, but this database role may not add it.', 'let an administrator of the server run in each PADOS database: CREATE EXTENSION vector; then: pados doctor'],
  PRIVATE_DATABASE_FAILED: ['The private database of PADOS could not be used.', 'read the code in the message; docs/install/TROUBLESHOOTING.md'],
  DATABASE_NOT_STOPPED: ['The private database of PADOS still runs.', 'try again: pados down. If it stays, restart the computer before you repair or remove PADOS'],
  DOWNGRADE_REFUSED: ['This PADOS is older than the one that is installed. Nothing was changed.', 'install the newer version, or go back on purpose: pados update --rollback'],
  UPDATE_ROLLED_BACK: ['The update did not work, so PADOS went back to the version and the data it had before.', 'start it as usual: pados up. Please report the code in the message'],
  UPDATE_NOT_UNDONE: ['The update did not work and the databases could not be put back automatically.', 'do not delete anything; docs/install/TROUBLESHOOTING.md (update) shows how to restore the backup named in the message'],
  UPDATE_BACKUP_FAILED: ['The backup before the update could not be made. Nothing was changed.', 'free disk space, then: pados update'],
  DATABASE_TARGET_REFUSED: ['The configured database names are not allowed.', 'choose dedicated names: pados init --reconfigure --db-name <name>'],
  PORT_IN_USE: ['The PADOS API port is already in use.', 'pados status, or choose another port: pados init --reconfigure --api-port <port>'],
  START_FAILED: ['The PADOS service exited during startup.', 'pados doctor (details: run again with --debug)'],
  HEALTH_TIMEOUT: ['The PADOS service did not become healthy in time.', 'pados status; pados doctor'],
  DATABASE_WORK_RUNS: ['A backup, a restore or a migration works on the data of PADOS. Nothing was stopped.', 'wait until it has finished, then try again'],
  DATABASE_IN_USE: ['Another PADOS command uses the database. Nothing was stopped.', 'wait until it has finished, then try again'],
  PADOS_BUSY: ['Another PADOS command is at work. Nothing was done.', 'wait until it has finished, then try again'],
  UPDATE_NOT_FINISHED: ['An update of PADOS runs, or it was interrupted. The databases are not used until it is settled.', 'if no update runs: pados up (it first puts the data back as it was before the update)'],
  API_NOT_ANSWERING: ['PADOS runs, but its address does not answer as this PADOS does.', 'pados down, then pados up'],
  FOLDER_OF_ADMINISTRATORS: ['PADOS ran once as administrator, and this account cannot open folders that it made then.', 'To repair this, start PADOS once as administrator: right-click PADOS in the Start menu and choose “Run as administrator”, or run “pados up” in a terminal that you opened as administrator. Then restart Windows and start PADOS normally.'],
  DATA_FROM_ANOTHER_PLACE: ['PADOS-Data was not used at this place before, so PADOS does not touch it. / PADOS-Data 不是在這個位置使用過的資料，PADOS 不會更動它。',
    'if it is yours, open PADOS.exe in the folder of PADOS and answer the question there / 如果是您自己的資料，請開啟 PADOS 資料夾中的 PADOS.exe 並回答問題'],
  DATA_FOLDER_NOT_USABLE: ['PADOS cannot use the folder PADOS-Data. Nothing was changed.', 'read the code in the message; docs/install/TROUBLESHOOTING.md'],
  HOME_NOT_EMPTY: ['The data folder has files that PADOS did not make. Nothing was changed.', 'choose an empty or a new folder with PADOS_HOME'],
  NOT_RUNNING: ['PADOS is not running.', 'pados up'],
  NOT_OWNED: ['The recorded process is not a PADOS service started by this CLI.', 'nothing was stopped; the stale record was cleared'],
  SERVICES_RUNNING: ['PADOS services are running.', 'pados down, then retry'],
  NO_PREVIOUS_RUNTIME: ['There is no previous runtime version to roll back to.', 'pados version'],
  ROLLBACK_INCOMPATIBLE: ['The database was migrated by the newer version; the previous version cannot use it.', 'go back together with the backup that the update made: pados update --rollback --with-backup'],
  ROLLBACK_BACKUP_NOT_USABLE: ['The backup that the last update made is not there, or it is damaged. Nothing was changed.', 'if you moved it (for example to cold storage), put it back to the place in the message and try again; without it only pados update --rollback is possible, when the databases still fit'],
  ROLLBACK_OTHER_DATABASES: ['PADOS uses other databases than the ones in the backup of the last update, for example a restored copy. Nothing was changed. / PADOS 目前使用的資料庫與上次更新的備份不同，例如正在使用還原的副本。沒有變更任何資料。',
    'first go back to the databases from before the restore: pados restore --switch-back (after several restores: pados restore --switch-back --original), then try again / 請先執行 pados restore --switch-back 回到還原前的資料庫（還原過多次時請用 pados restore --switch-back --original），再試一次'],
  BACKUP_FAILED: ['The backup or restore did not complete.', 'read the code in the message; docs: BACKUP_RESTORE.md'],
  STORAGE_FAILED: ['The storage command did not finish.', 'make a new preview and confirm that one; docs: OPERATIONS_GUIDE.md'],
  RUNTIME_COMMAND_FAILED: ['A PADOS runtime command failed.', 'pados doctor (details: run again with --debug)'],
  OWNER_FILES_IN_RUNTIME: ['Your files are still in the program directory of an earlier version. Nothing was removed.', 'move them to PADOS_HOME/data first; see docs/install/TROUBLESHOOTING.md'],
  USAGE: ['The command line is not valid.', 'pados help'],
  INTERNAL_ERROR: ['An unexpected internal error occurred.', 'run again with --debug and see docs/install/TROUBLESHOOTING.md'],
});

class PadosError extends Error {
  constructor(code, { cause, action, details, exitCode = 1 } = {}) {
    const known = CATALOG[code] || CATALOG.INTERNAL_ERROR;
    super(cause || known[0]);
    this.name = 'PadosError';
    this.code = code;
    this.action = action || known[1];
    this.details = details;
    this.exitCode = exitCode;
  }
}

function debugEnabled(flags = {}, env = process.env) {
  const value = String(env.PADOS_DEBUG || '').toLowerCase();
  return Boolean(flags.debug) || (value !== '' && value !== '0' && value !== 'false');
}

function formatFailure(error, { headline = 'PADOS could not complete the command.', debug = false } = {}) {
  const known = error instanceof PadosError;
  const lines = [headline,
    `Cause: ${known ? error.message : CATALOG.INTERNAL_ERROR[0]}`,
    `Suggested action: ${known ? error.action : CATALOG.INTERNAL_ERROR[1]}`];
  if (known) lines.push(`Code: ${error.code}`);
  if (debug) {
    if (error && error.details !== undefined) lines.push(`Details: ${JSON.stringify(error.details, null, 2)}`);
    lines.push(String((error && error.stack) || error));
  }
  return lines.join('\n');
}

// The answer with --json. The start program shows it, so it is never empty.
function answerFor(error, debug) {
  const known = error instanceof PadosError;
  const system = !known && error && /^[A-Z0-9_]{2,40}$/.test(String(error.code)) ? ` (${error.code})` : '';
  const answer = known ? { ok: false, code: error.code, cause: error.message, action: error.action }
    : { ok: false, code: 'INTERNAL_ERROR', cause: `${CATALOG.INTERNAL_ERROR[0]}${system}`, action: CATALOG.INTERNAL_ERROR[1] };
  if (!debug) return answer;
  return { ...answer, details: known ? error.details : String((error && error.stack) || error) };
}

module.exports = { CATALOG, PadosError, answerFor, debugEnabled, formatFailure };
