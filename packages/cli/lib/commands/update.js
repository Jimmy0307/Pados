'use strict';
// pados update: activate the runtime shipped with this CLI. Nothing of the owner is lost when it goes wrong:
// 1. the new runtime is installed beside the old one and checked against its manifest;
// 2. before the databases are migrated (only with consent) a backup is made and read again, and `pending` in
//    current.json says so: an update that is killed from here on is taken back by the next command (lib/recovery.js);
// 3. the new version is started once; if the migration or that start fails, the databases get their content of the
//    backup and the old runtime stays active.
// The old runtime is kept for `pados update --rollback`; `--with-backup` also takes the databases back.

const fs = require('node:fs');
const { PadosError } = require('../errors');
const { withDatabase } = require('../database');
const { withLifecycle } = require('../lifecycle-lock');
const recovery = require('../recovery');
const { effectiveEndpoint } = require('../config');
const { layout } = require('../home');
const { openFolders } = require('../private-folders');
const { resolveRuntimePackage } = require('../platform');
const { directoryFor, directoryOf, installRuntime, readCurrent, readManifest, runPython, runtimeAt, verifyInstalled, versionDir,
  writeCurrent } = require('../runtime');
const { compareVersions } = require('../version-order');
const { ask, freeBytes } = require('./init');
const { laneBlocker, requireInitialized, startChecked } = require('./lifecycle');
const services = require('../services');
const { humanBytes, write } = require('../output');

const SPEC = { booleans: ['rollback', 'no-migrate', 'migrate', 'without-backup', 'with-backup'], values: [] };
const DATA_TIMEOUT_MS = 4 * 3600 * 1000;
const UNKNOWN_ARGUMENT = 2; // how argparse of the runtime ends
const BACKUP_NOTE = 'PADOS makes a backup first (pg_dump), checks it, and goes back by itself if the update does not work.';

// Forward migration needs explicit consent (review R-3): --yes / --migrate, or an interactive yes. Otherwise nothing
// is migrated and the previous runtime stays active.
async function confirmMigration(ctx, check, { prompt = ask } = {}) {
  if (ctx.flags.yes || ctx.flags.migrate) return;
  const lanes = (check.lanes || []).filter((lane) => ['UNINITIALIZED', 'UPGRADE_AVAILABLE'].includes(lane.state))
    .map((lane) => `${lane.lane} (${lane.database}): ${(lane.revisions || []).join(',') || 'empty'} -> ${lane.target_revision}`);
  if (ctx.interactive) {
    const note = ctx.flags.withoutBackup ? 'You chose --without-backup: back up yourself first (pados backup --to DIR).' : BACKUP_NOTE;
    const answer = await prompt(`The database schema must be migrated forward (${lanes.join('; ') || 'pending migrations'}).\n${note}\nMigrate now? [y/N] `, 'n');
    if (/^y(es)?$/i.test(String(answer).trim())) return;
  }
  throw new PadosError('MIGRATION_CONSENT_REQUIRED', { details: { lanes } });
}

function assertStopped(home) {
  const state = services.readState(home);
  if (state && services.isOwned(state)) throw new PadosError('SERVICES_RUNNING', { details: { pid: state.pid } });
}

// A build that failed here is remembered, so that the launcher does not try it again at every start.
function rememberRefused(home, current, digest) {
  writeCurrent(home, { ...current, refused: [...new Set([...(current.refused || []), digest])].slice(-20) });
}

function python(ctx, runtime, args, timeoutMs = DATA_TIMEOUT_MS) {
  return runPython(runtime, ctx.home, args, { env: ctx.env, timeoutMs }).json;
}

function compatibility(ctx, runtime) {
  const check = python(ctx, runtime, ['migrate', '--check'], 300000);
  if (check.ok === false) throw new PadosError('CONFIG_INVALID', { details: check });
  return check;
}

function takeBackup(ctx, runtime, version) {
  if (ctx.flags.withoutBackup) return null;
  const saved = python(ctx, runtime, ['update-data', 'save', '--version', version]);
  if (saved.ok !== true) throw new PadosError('UPDATE_BACKUP_FAILED', { cause: `The backup before the update could not be made (${saved.code}). Nothing was changed.`, details: saved });
  if (saved.path && !ctx.json) write(`Backup made and checked: ${saved.path}`);
  return saved.path;
}

// Puts the databases back after a migration, then reports why. Without a backup nothing can be put back.
function takeBack(ctx, runtime, backup, reason) {
  if (!backup) throw new PadosError('UPDATE_NOT_UNDONE', { cause: `The update did not work (${reason}) and there is no backup of this update.` });
  let undone;
  try {
    undone = python(ctx, runtime, ['update-data', 'undo', '--backup', backup]);
  } catch (error) {
    undone = { ok: false, code: error.code };
  }
  if (undone.ok !== true) {
    throw new PadosError('UPDATE_NOT_UNDONE', { cause: `The update did not work (${reason}). Putting the databases back failed (${undone.code}). The backup is ${backup}`, details: undone });
  }
  return undone;
}

function failed(reason, details) {
  return new PadosError('UPDATE_ROLLED_BACK', { cause: `The update did not work (${reason}), so PADOS went back to the version and the data it had before.`, details });
}

// Returns { status, backup, migrated }. The previous runtime is still the active one.
async function migrate(ctx, runtime, current, directory) {
  const before = compatibility(ctx, runtime);
  const blocker = laneBlocker(before);
  if (!blocker) return { status: before.status, backup: null, migrated: false };
  if (blocker.code !== 'MIGRATIONS_PENDING') throw blocker;
  if (ctx.flags.noMigrate) throw new PadosError('MIGRATIONS_PENDING', { action: 'run pados update --migrate (it makes and checks a backup first)' });
  await confirmMigration(ctx, before);
  const backup = takeBackup(ctx, runtime, current.version);
  recovery.begin(ctx.home, current, { kind: 'update', backup, runtime: { version: runtime.version, directory } });
  let result;
  try {
    result = python(ctx, runtime, ['migrate'], 3600000);
  } catch (error) { // killed, too slow, or no answer: it may have changed something
    result = { status: 'NO_ANSWER', cause: error.message };
  }
  if (result.status === 'CURRENT') return { status: result.status, backup, migrated: true };
  const undone = takeBack(ctx, runtime, backup, 'MIGRATION_FAILED');
  throw failed('MIGRATION_FAILED', { migration: result, undone });
}

const NOT_TRIED = 'NOT_TRIED_PORT_IN_USE';

// Start the new version once and stop it. A port in use says nothing about the new version, so it is not a failure, also when
// another program takes the port only after the look at it.
async function tryStart(ctx, runtime) {
  const endpoint = effectiveEndpoint(ctx.home, ctx.env);
  if (!(await services.portIsFree(endpoint.host, endpoint.port))) return NOT_TRIED;
  try {
    await startChecked({ ...ctx, flags: { ...ctx.flags, timeout: 180 } }, runtime, endpoint);
  } catch (error) {
    if (error.code === 'PORT_IN_USE') return NOT_TRIED;
    throw error;
  }
  await services.stopApi(ctx.home);
  return 'STARTED';
}

// What a person reads after an update whose version was not started once.
function notTriedText(ctx, trial) {
  if (trial !== NOT_TRIED) return [];
  const { port } = effectiveEndpoint(ctx.home, ctx.env);
  return [`This version was not started for a test, because another program uses port ${port}. PADOS in the Start menu takes another port by itself; in a terminal choose one: pados init --reconfigure --api-port <port>`];
}

// After a failure: a version that did not work is not offered again, and `pending` stays until the data is back.
function settle(ctx, current, digest, error) {
  if (!['UPDATE_ROLLED_BACK', 'UPDATE_NOT_UNDONE'].includes(error.code)) return;
  const { pending } = readCurrent(ctx.home) || {};
  const record = error.code === 'UPDATE_NOT_UNDONE' && pending ? { ...current, pending } : current;
  if (digest) rememberRefused(ctx.home, record, digest);
  else writeCurrent(ctx.home, record);
}

// Migration, trial start, and the way back. `digest` is null when the version in use only migrates its databases.
async function apply(ctx, current, runtime, directory, digest) {
  try {
    const migration = await migrate(ctx, runtime, current, directory);
    try {
      return { migration, trial: await tryStart(ctx, runtime) };
    } catch (error) {
      await services.stopApi(ctx.home).catch(() => undefined);
      const undone = migration.migrated ? takeBack(ctx, runtime, migration.backup, error.code || 'START_FAILED') : null;
      throw failed(error.code || 'START_FAILED', { cause: error.message, start: error.details, undone });
    }
  } catch (error) {
    settle(ctx, current, digest, error);
    throw error;
  }
}

async function replace(ctx, current, pkg, directory) {
  const runtime = runtimeAt(versionDir(ctx.home, directory), pkg.version);
  const { digest } = pkg.manifest.files;
  const { migration, trial } = await apply(ctx, current, runtime, directory, digest);
  const kept = (current.refused || []).filter((item) => item !== digest);
  const next = { version: pkg.version, directory };
  const record = writeCurrent(ctx.home, recovery.activated({ ...current, refused: kept }, next, 'update', migration.backup));
  return { record, migration, trial };
}

// The program is current, its databases are older: after `pados restore --switch-back`, for example.
async function migrateInPlace(ctx, current) {
  const directory = directoryOf(current);
  const runtime = runtimeAt(versionDir(ctx.home, directory), current.version);
  const { migration, trial } = await withDatabase(ctx, runtime, () => apply(ctx, current, runtime, directory, null));
  if (migration.migrated) writeCurrent(ctx.home, current); // without `pending`
  return { migration, trial };
}

async function confirmLoss(ctx, backup) {
  if (ctx.flags.yes) return;
  if (ctx.interactive) {
    const answer = await ask(`The databases go back to ${backup}. What was added after the update is kept in databases with another name, but PADOS will not show it. Continue? [y/N] `, 'n');
    if (/^y(es)?$/i.test(answer)) return;
  }
  throw new PadosError('CONSENT_REQUIRED', { cause: 'Going back with the backup hides what was added after the update.' });
}

// Before `pending` is written: with a backup that is gone or damaged, no command could ever complete the rollback.
function assertUsable(ctx, runtime, backup) {
  let checked;
  try {
    checked = python(ctx, runtime, ['backup', '--verify', backup]);
  } catch (error) {
    checked = { ok: false, code: error.code };
  }
  if (checked.ok === true) return;
  throw new PadosError('ROLLBACK_BACKUP_NOT_USABLE', { details: checked,
    cause: `The backup that the last update made is not there, or it is damaged (${checked.code}): ${backup}. Nothing was changed; PADOS goes on with ${runtime.version}.` });
}

// The look that the undo itself begins with, before `pending` is written: a restored copy in use has other databases, and no try could
// ever put them back. A runtime of an earlier version does not know the question; then recovery.js gives the rollback up.
function assertSameDatabases(ctx, runtime, backup) {
  let checked;
  try {
    checked = python(ctx, runtime, ['update-data', 'check', '--backup', backup]);
  } catch (error) {
    if (error.details && error.details.exit === UNKNOWN_ARGUMENT) return;
    checked = { ok: false, code: error.code };
  }
  if (checked.ok === true) return;
  if (checked.code === recovery.OTHER_DATABASES) throw new PadosError('ROLLBACK_OTHER_DATABASES', { details: checked });
  throw new PadosError('ROLLBACK_BACKUP_NOT_USABLE', { details: checked,
    cause: `PADOS could not compare the backup of the last update with the databases in use (${checked.code}): ${backup}. Nothing was changed; PADOS goes on with ${runtime.version}.` });
}

async function rollback(ctx, current) {
  if (!current.previous) throw new PadosError('NO_PREVIOUS_RUNTIME');
  const dir = versionDir(ctx.home, current.previous);
  if (!fs.existsSync(dir)) throw new PadosError('NO_PREVIOUS_RUNTIME'); // the data was carried here without it
  const version = verifyInstalled(dir).package_version || current.previous;
  const runtime = runtimeAt(dir, version);
  let undone = null;
  if (ctx.flags.withBackup) {
    if (!current.backup) throw new PadosError('ROLLBACK_INCOMPATIBLE', { cause: 'The last update made no backup, because it did not change the databases.', action: 'pados update --rollback' });
    await confirmLoss(ctx, current.backup);
    const own = { version: current.version, directory: directoryOf(current) };
    const active = runtimeAt(versionDir(ctx.home, own.directory), own.version);
    assertUsable(ctx, active, current.backup);
    assertSameDatabases(ctx, active, current.backup);
    recovery.begin(ctx.home, current, { kind: 'rollback', backup: current.backup, runtime: own, next: { version, directory: current.previous } });
    undone = takeBack(ctx, active, current.backup, 'ROLLBACK');
  }
  const check = compatibility(ctx, runtime);
  if (check.status !== 'CURRENT') {
    const blocker = laneBlocker(check);
    if (blocker && blocker.code === 'MIGRATIONS_INCOMPATIBLE') throw new PadosError('ROLLBACK_INCOMPATIBLE', { details: check });
    throw blocker || new PadosError('ROLLBACK_INCOMPATIBLE', { details: check });
  }
  const left = readManifest(versionDir(ctx.home, directoryOf(current))).files.digest;
  rememberRefused(ctx.home, recovery.activated(current, { version, directory: current.previous }, 'rollback'), left);
  const result = { status: 'ROLLED_BACK', from: current.version, to: version, kept_aside: undone && undone.kept_aside };
  write(ctx.json ? JSON.stringify(result, null, 2) : `PADOS runtime rolled back from ${current.version} to ${version}. Start with: pados up`);
  return 0;
}

function activeDigest(home, current) {
  try {
    return readManifest(versionDir(home, directoryOf(current))).files.digest;
  } catch {
    return null; // an unreadable runtime is replaced, never called current
  }
}

// The version alone is not enough: a rebuilt package can have the same one (then its files differ).
function isCurrent(ctx, current, pkg) {
  return pkg.version === current.version && pkg.manifest.files.digest === activeDigest(ctx.home, current);
}

function installBeside(ctx, current, pkg) {
  if (compareVersions(pkg.version, current.version) < 0) {
    throw new PadosError('DOWNGRADE_REFUSED', { details: { installed: current.version, offered: pkg.version } });
  }
  if (freeBytes(ctx.home) < pkg.manifest.files.bytes) {
    throw new PadosError('INSUFFICIENT_DISK', { cause: `Not enough free disk space for runtime ${pkg.version} (${humanBytes(pkg.manifest.files.bytes)} needed).` });
  }
  const directory = directoryFor(ctx.home, current, pkg);
  installRuntime(ctx.home, pkg, directory);
  return directory;
}

async function sameVersion(ctx, current) {
  const done = ctx.flags.migrate ? await migrateInPlace(ctx, current) : null;
  const migrated = Boolean(done && done.migration.migrated);
  const result = { status: migrated ? 'MIGRATED' : 'UP_TO_DATE', version: current.version, ...(migrated ? { backup: done.migration.backup, trial: done.trial } : {}) };
  const text = migrated ? `The databases were migrated for PADOS ${current.version}.`
    : `PADOS runtime ${current.version} is current (install a newer PADOS first; with npm: npm install -g @pados-ai/cli@latest).`;
  write(ctx.json ? JSON.stringify(result, null, 2) : [text, ...(migrated ? notTriedText(ctx, done.trial) : [])].join('\n'));
  return 0;
}

async function run(ctx) {
  requireInitialized(ctx.home);
  return withLifecycle(ctx, 'update', () => update(ctx));
}

async function update(ctx) {
  assertStopped(ctx.home);
  await recovery.recover(ctx);
  const stored = readCurrent(ctx.home);
  if (!stored || !stored.version) throw new PadosError('RUNTIME_NOT_INSTALLED');
  const current = recovery.withoutPending(stored); // an interrupted update without a backup is continued
  if (ctx.flags.rollback) {
    const runtime = runtimeAt(versionDir(ctx.home, directoryOf(current)), current.version);
    return withDatabase(ctx, runtime, () => rollback(ctx, current));
  }
  const pkg = resolveRuntimePackage({ env: ctx.env });
  if (isCurrent(ctx, current, pkg)) return sameVersion(ctx, current);
  const directory = installBeside(ctx, current, pkg);
  const runtime = runtimeAt(versionDir(ctx.home, directory), pkg.version);
  openFolders(ctx, runtime); // the version before can be one that did not know how
  const { record, migration, trial } = await withDatabase(ctx, runtime, () => replace(ctx, current, pkg, directory));
  const result = { status: 'UPDATED', from: current.version, to: record.version, directory, migration: migration.status, trial,
    backup: migration.backup, previous_runtime_kept: versionDir(ctx.home, directoryOf(current)), runtime_dir: layout(ctx.home).runtime };
  if (ctx.json) write(JSON.stringify(result, null, 2));
  else {
    write(`PADOS updated from ${current.version} to ${record.version} (database: ${migration.status}; first start: ${trial}).`);
    notTriedText(ctx, trial).forEach((line) => write(line));
    write(`To go back: pados update --rollback${migration.backup ? ' --with-backup' : ''}`);
    write('Start with: pados up');
  }
  return 0;
}

module.exports = { SPEC, run, confirmMigration };
