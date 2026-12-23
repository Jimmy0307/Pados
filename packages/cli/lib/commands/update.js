'use strict';
// pados update: activate the runtime shipped with this CLI. Nothing of the owner is lost when it goes wrong:
// 1. the new runtime is installed beside the old one and checked against its manifest;
// 2. before the databases are migrated (only with consent) a backup is made and read again;
// 3. the new version is started once; if the migration or that start fails, the databases get their content of the
//    backup and the old runtime stays active.
// The old runtime is kept for `pados update --rollback`; `--with-backup` also takes the databases back.

const { PadosError } = require('../errors');
const { withDatabase } = require('../database');
const { effectiveEndpoint } = require('../config');
const { layout } = require('../home');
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

function activate(home, current, next, by, backup = null) {
  return writeCurrent(home, {
    schema: 'pados.cli.runtime-current.v1', version: next.version, directory: next.directory, previous: directoryOf(current),
    previous_version: current.version, backup, refused: current.refused || [],
    history: [...(current.history || []), { version: next.version, directory: next.directory, activated_at: new Date().toISOString(), by }],
  });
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
  const undone = python(ctx, runtime, ['update-data', 'undo', '--backup', backup]);
  if (undone.ok !== true) {
    throw new PadosError('UPDATE_NOT_UNDONE', { cause: `The update did not work (${reason}). Putting the databases back failed (${undone.code}). The backup is ${backup}`, details: undone });
  }
  return undone;
}

function failed(reason, details) {
  return new PadosError('UPDATE_ROLLED_BACK', { cause: `The update did not work (${reason}), so PADOS went back to the version and the data it had before.`, details });
}

// Returns { status, backup, migrated }. The previous runtime is still the active one.
async function migrate(ctx, runtime, current) {
  const before = compatibility(ctx, runtime);
  const blocker = laneBlocker(before);
  if (!blocker) return { status: before.status, backup: null, migrated: false };
  if (blocker.code !== 'MIGRATIONS_PENDING') throw blocker;
  if (ctx.flags.noMigrate) throw new PadosError('MIGRATIONS_PENDING', { action: 'run pados update --migrate (it makes and checks a backup first)' });
  await confirmMigration(ctx, before);
  const backup = takeBackup(ctx, runtime, current.version);
  const result = python(ctx, runtime, ['migrate'], 3600000);
  if (result.status === 'CURRENT') return { status: result.status, backup, migrated: true };
  const undone = takeBack(ctx, runtime, backup, 'MIGRATION_FAILED');
  throw failed('MIGRATION_FAILED', { migration: result, undone });
}

// Start the new version once and stop it. A port in use says nothing about the new version, so it is not a failure.
async function tryStart(ctx, runtime) {
  const endpoint = effectiveEndpoint(ctx.home, ctx.env);
  if (!(await services.portIsFree(endpoint.host, endpoint.port))) return 'NOT_TRIED_PORT_IN_USE';
  await startChecked({ ...ctx, flags: { ...ctx.flags, timeout: 180 } }, runtime, endpoint);
  await services.stopApi(ctx.home);
  return 'STARTED';
}

async function replace(ctx, current, pkg, directory) {
  const runtime = runtimeAt(versionDir(ctx.home, directory), pkg.version);
  const { digest } = pkg.manifest.files;
  try {
    const migration = await migrate(ctx, runtime, current);
    try {
      const trial = await tryStart(ctx, runtime);
      const kept = (current.refused || []).filter((item) => item !== digest);
      const record = activate(ctx.home, { ...current, refused: kept }, { version: pkg.version, directory }, 'update', migration.backup);
      return { record, migration, trial };
    } catch (error) {
      const undone = migration.migrated ? takeBack(ctx, runtime, migration.backup, error.code || 'START_FAILED') : null;
      throw failed(error.code || 'START_FAILED', { cause: error.message, start: error.details, undone });
    }
  } catch (error) {
    if (['UPDATE_ROLLED_BACK', 'UPDATE_NOT_UNDONE'].includes(error.code)) rememberRefused(ctx.home, current, digest);
    throw error;
  }
}

async function confirmLoss(ctx, backup) {
  if (ctx.flags.yes) return;
  if (ctx.interactive) {
    const answer = await ask(`The databases go back to ${backup}. What was added after the update is kept in databases with another name, but PADOS will not show it. Continue? [y/N] `, 'n');
    if (/^y(es)?$/i.test(answer)) return;
  }
  throw new PadosError('CONSENT_REQUIRED', { cause: 'Going back with the backup hides what was added after the update.' });
}

async function rollback(ctx, current) {
  if (!current.previous) throw new PadosError('NO_PREVIOUS_RUNTIME');
  const dir = versionDir(ctx.home, current.previous);
  const version = verifyInstalled(dir).package_version || current.previous;
  const runtime = runtimeAt(dir, version);
  let undone = null;
  if (ctx.flags.withBackup) {
    if (!current.backup) throw new PadosError('ROLLBACK_INCOMPATIBLE', { cause: 'The last update made no backup, because it did not change the databases.', action: 'pados update --rollback' });
    await confirmLoss(ctx, current.backup);
    undone = takeBack(ctx, runtimeAt(versionDir(ctx.home, directoryOf(current)), current.version), current.backup, 'ROLLBACK');
  }
  const check = compatibility(ctx, runtime);
  if (check.status !== 'CURRENT') {
    const blocker = laneBlocker(check);
    if (blocker && blocker.code === 'MIGRATIONS_INCOMPATIBLE') throw new PadosError('ROLLBACK_INCOMPATIBLE', { details: check });
    throw blocker || new PadosError('ROLLBACK_INCOMPATIBLE', { details: check });
  }
  const left = readManifest(versionDir(ctx.home, directoryOf(current))).files.digest;
  rememberRefused(ctx.home, activate(ctx.home, current, { version, directory: current.previous }, 'rollback'), left);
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

async function run(ctx) {
  requireInitialized(ctx.home);
  assertStopped(ctx.home);
  const current = readCurrent(ctx.home);
  if (!current || !current.version) throw new PadosError('RUNTIME_NOT_INSTALLED');
  if (ctx.flags.rollback) {
    const runtime = runtimeAt(versionDir(ctx.home, directoryOf(current)), current.version);
    return withDatabase(ctx, runtime, () => rollback(ctx, current));
  }
  const pkg = resolveRuntimePackage({ env: ctx.env });
  // The version alone is not enough: a rebuilt package can have the same one (then its files differ).
  if (pkg.version === current.version && pkg.manifest.files.digest === activeDigest(ctx.home, current)) {
    const result = { status: 'UP_TO_DATE', version: current.version };
    write(ctx.json ? JSON.stringify(result, null, 2) : `PADOS runtime ${current.version} is current (install a newer PADOS first; with npm: npm install -g @pados-ai/cli@latest).`);
    return 0;
  }
  if (compareVersions(pkg.version, current.version) < 0) {
    throw new PadosError('DOWNGRADE_REFUSED', { details: { installed: current.version, offered: pkg.version } });
  }
  const free = freeBytes(ctx.home);
  if (free < pkg.manifest.files.bytes) {
    throw new PadosError('INSUFFICIENT_DISK', { cause: `Not enough free disk space for runtime ${pkg.version} (${humanBytes(pkg.manifest.files.bytes)} needed).` });
  }
  const directory = directoryFor(ctx.home, current, pkg);
  installRuntime(ctx.home, pkg, directory);
  const runtime = runtimeAt(versionDir(ctx.home, directory), pkg.version);
  const { record, migration, trial } = await withDatabase(ctx, runtime, () => replace(ctx, current, pkg, directory));
  const result = { status: 'UPDATED', from: current.version, to: record.version, directory, migration: migration.status, trial,
    backup: migration.backup, previous_runtime_kept: versionDir(ctx.home, directoryOf(current)), runtime_dir: layout(ctx.home).runtime };
  if (ctx.json) write(JSON.stringify(result, null, 2));
  else {
    write(`PADOS updated from ${current.version} to ${record.version} (database: ${migration.status}; first start: ${trial}).`);
    write(`To go back: pados update --rollback${migration.backup ? ' --with-backup' : ''}`);
    write('Start with: pados up');
  }
  return 0;
}

module.exports = { SPEC, run, confirmMigration };
