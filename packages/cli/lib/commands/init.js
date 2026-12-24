'use strict';
// pados init: install the platform runtime into PADOS_HOME, write the one configuration file, write the
// storage profile (via Core), migrate a reachable database through the existing Alembic graph, and report
// readiness. Never installs PostgreSQL, model runtimes or models; never contacts a cloud service.

const fs = require('node:fs');
const path = require('node:path');
const readline = require('node:readline/promises');
const { PadosError } = require('../errors');
const { claimHome, ensureLayout, layout } = require('../home');
const { withLifecycle } = require('../lifecycle-lock');
const recovery = require('../recovery');
const { resolveRuntimePackage } = require('../platform');
const { activeRuntime, directoryOf, installRuntime, readCurrent, readManifest, runPython, runtimeAt, versionDir, writeCurrent } = require('../runtime');
const { call: privateDatabase, withDatabase } = require('../database');
const { buildConfig, ensureControlToken, writeConfig } = require('../config');
const { databaseCode } = require('../database-codes');
const { humanBytes, renderDoctor, write } = require('../output');

const STORAGE_MODES = ['LIGHTWEIGHT', 'STANDARD', 'FULL_LOCAL'];
const LARGE_DISK_BYTES = 1024 ** 3;

const SPEC = {
  booleans: ['reconfigure', 'create-databases', 'skip-database', 'rotate-control-token', 'migrate', 'adopt-runtime',
    'browser-pairing', 'managed-database'],
  values: ['storage', 'min-free-bytes', 'db-host', 'db-port', 'db-user', 'db-name', 'db-password-ref',
    'db-passfile', 'db-password', 'api-port'],
};

function freeBytes(target) {
  let probe = target;
  while (!fs.existsSync(probe)) {
    const parent = path.dirname(probe);
    if (parent === probe) break;
    probe = parent;
  }
  const stats = fs.statfsSync(probe);
  return Number(stats.bavail) * Number(stats.bsize);
}

async function ask(question, fallback) {
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  try {
    const answer = (await rl.question(question)).trim();
    return answer || fallback;
  } finally {
    rl.close();
  }
}

async function chooseStorage(flags, interactive) {
  let mode = flags.storage ? String(flags.storage).toUpperCase() : undefined;
  if (!mode && interactive) {
    mode = (await ask(`Storage mode [${STORAGE_MODES.join('/')}] (LIGHTWEIGHT): `, 'LIGHTWEIGHT')).toUpperCase();
  }
  mode = mode || 'LIGHTWEIGHT';
  if (!STORAGE_MODES.includes(mode)) {
    throw new PadosError('USAGE', { cause: `--storage must be one of ${STORAGE_MODES.join(', ')}.`, exitCode: 2 });
  }
  return mode;
}

// Asked only where a person can answer; without a terminal and with --yes, the option --browser-pairing decides: off when it is not given.
async function choosePairing(ctx, writes, question = ask) {
  if (!writes || !ctx.interactive || ctx.flags.yes || ctx.flags.browserPairing) return ctx.flags.browserPairing;
  write('Browser pairing: you type a one-time code once, and then this browser can work with PADOS and accept results');
  write('with Windows Hello or a security key. Without it, every change needs the control token. Only this computer can pair.');
  const answer = await question('Turn browser pairing on? [Y/n] ', 'y');
  return /^n(o)?$/i.test(answer) ? undefined : true;
}

async function confirmDisk(ctx, plan) {
  const large = plan.runtimeBytes > LARGE_DISK_BYTES || plan.storage === 'FULL_LOCAL';
  if (!large || ctx.flags.yes) return;
  if (ctx.interactive) {
    const answer = await ask(`This installation may use substantial disk space (${plan.reason}). Continue? [y/N] `, 'n');
    if (/^y(es)?$/i.test(answer)) return;
  }
  throw new PadosError('CONSENT_REQUIRED', { details: plan });
}

function parseMinFree(value) {
  if (value === undefined) return undefined;
  const parsed = Number(value);
  if (!Number.isSafeInteger(parsed) || parsed < 0) {
    throw new PadosError('USAGE', { cause: '--min-free-bytes must be a non-negative integer.', exitCode: 2 });
  }
  return parsed;
}

function installPlatformRuntime(ctx, minFree) {
  if (ctx.env.PADOS_CLI_DEV_PYTHON && ctx.env.PADOS_CLI_DEV_APP) return { runtime: activeRuntime(ctx.home, ctx.env), installed: false };
  const pkg = resolveRuntimePackage({ env: ctx.env });
  const free = freeBytes(ctx.home);
  const needed = pkg.manifest.files.bytes + (minFree || 0);
  if (free < needed) {
    throw new PadosError('INSUFFICIENT_DISK', {
      cause: `Not enough free disk space: ${humanBytes(free)} free, ${humanBytes(needed)} required (runtime ${humanBytes(pkg.manifest.files.bytes)} + reserve ${humanBytes(minFree || 0)}).`,
      details: { free, needed },
    });
  }
  ensureLayout(ctx.home);
  const current = readCurrent(ctx.home);
  const same = current && current.version === pkg.version; // a damaged copy is replaced where it is
  const result = installRuntime(ctx.home, pkg, same ? directoryOf(current) : pkg.version);
  if (!current || current.version !== pkg.version) {
    writeCurrent(ctx.home, {
      schema: 'pados.cli.runtime-current.v1', version: pkg.version,
      previous: current && current.version ? current.version : null,
      history: [...((current && current.history) || []), { version: pkg.version, activated_at: new Date().toISOString(), by: 'init' }],
    });
  }
  return { runtime: runtimeAt(result.dir, pkg.version), installed: result.installed, bytes: pkg.manifest.files.bytes };
}

// RC2 INST-1: init installs; it never upgrades. On an existing installation a different runtime version is activated
// (and its data migrated) only by `pados update`, which checks compatibility first and asks before migrating.
// A configuration with no readable runtime record (deleted or corrupt) is not a fresh install: activating this CLI's
// runtime there needs the explicit --adopt-runtime consent.
function assertNoUnconsentedUpgrade(existing, previous, version, flags = {}, builds = {}) {
  if (!existing || !version) return;
  if (!previous || !previous.version) {
    if (flags.adoptRuntime) return;
    throw new PadosError('RUNTIME_RECORD_MISSING', { details: { cli: version } });
  }
  if (previous.version === version && (!builds.installed || builds.installed === builds.shipped)) return;
  throw new PadosError('UPDATE_REQUIRED', { details: { installed: previous.version, cli: version } });
}

// The build in use, or null when its manifest cannot be read (then init repairs it).
function installedDigest(home, current) {
  try {
    return readManifest(versionDir(home, directoryOf(current))).files.digest;
  } catch {
    return null;
  }
}

// Lanes whose existing data would be migrated forward without consent (RC2 INST-1). Empty or missing databases hold no
// data, so a fresh or recovering install still initializes them. Consent is the dedicated --migrate flag, as for
// `pados update`: the global --yes only confirms disk use and never migrates data.
function unconsentedMigration(check, flags) {
  if (flags.migrate) return null;
  const lanes = (check.lanes || []).filter((lane) => lane.state === 'UPGRADE_AVAILABLE')
    .map((lane) => `${lane.lane} (${lane.database}): ${(lane.revisions || []).join(',') || 'empty'} -> ${lane.target_revision}`);
  return lanes.length ? lanes : null;
}

// Flags that only take effect when the configuration is written (INST-2: never silently ignore them).
const CONFIG_FLAGS = ['dbHost', 'dbPort', 'dbUser', 'dbName', 'dbPasswordRef', 'dbPassfile', 'apiPort', 'browserPairing', 'managedDatabase'];

function ignoredConfigFlags(flags, existing) {
  if (!existing || flags.reconfigure) return [];
  return CONFIG_FLAGS.filter((name) => flags[name] !== undefined);
}

// One line per lane, so a partly applied migration shows which lanes moved and where each one is (INST-4).
function laneLines(database) {
  const lanes = ((database.applied && (database.applied.after || database.applied.before))
    || database.check || {}).lanes || [];
  return lanes.map((lane) => `  ${lane.lane}: ${lane.state}${lane.current_revision ? ` at ${lane.current_revision}` : ''}`
    + `${lane.target_revision && lane.state !== 'CURRENT' ? ` (target ${lane.target_revision})` : ''}`);
}

// The private PostgreSQL is made before the configuration, which then names its port. Its password never comes here.
function databaseOptions(ctx, runtime) {
  if (!ctx.flags.managedDatabase) {
    return { dbHost: ctx.flags.dbHost, dbPort: ctx.flags.dbPort, dbUser: ctx.flags.dbUser, dbPasswordRef: ctx.flags.dbPasswordRef,
      dbPassfile: ctx.flags.dbPassfile };
  }
  for (const name of ['dbHost', 'dbPort', 'dbUser', 'dbPasswordRef', 'dbPassfile']) {
    if (ctx.flags[name] !== undefined) throw new PadosError('USAGE', { cause: '--managed-database chooses the server itself.', exitCode: 2 });
  }
  const made = privateDatabase(ctx, runtime, 'create');
  return { dbHost: '127.0.0.1', dbPort: made.port, dbUser: made.user, dbPasswordRef: made.password_ref, dbManaged: true };
}

// An installation with its private PostgreSQL also keeps the control token in the credential store of the system.
function finishConfiguration(ctx, runtime, config) {
  if (!config.written || !ctx.flags.managedDatabase) return;
  const { json } = python(ctx, runtime, ['control-token']);
  if (json.ok !== true) throw new PadosError('RUNTIME_COMMAND_FAILED', { cause: `${json.message} (${json.code})`, details: json });
}

function writeConfiguration(ctx, existing, runtime) {
  const paths = layout(ctx.home);
  const ignored = ignoredConfigFlags(ctx.flags, existing);
  if (ignored.length) {
    throw new PadosError('CONFIG_EXISTS', { details: { ignored_flags: ignored },
      cause: `These options only apply when the configuration is written: ${ignored.join(', ')}.` });
  }
  if (existing && !ctx.flags.reconfigure) return { written: false, file: paths.configFile };
  const entries = buildConfig(ctx.home, {
    ...databaseOptions(ctx, runtime), dbName: ctx.flags.dbName, apiPort: ctx.flags.apiPort,
    dbPassword: ctx.flags.dbPassword, browserPairing: ctx.flags.browserPairing,
  });
  const controlTokenHash = ctx.flags.managedDatabase ? undefined : ensureControlToken(ctx.home, { rotate: Boolean(ctx.flags.rotateControlToken) });
  for (const sub of ['workspace', 'objects']) fs.mkdirSync(path.join(paths.data, sub), { recursive: true });
  return { written: true, file: writeConfig(ctx.home, entries, { force: true, controlTokenHash }) };
}

function python(ctx, runtime, args, options) {
  return runPython(runtime, ctx.home, args, { env: ctx.env, ...options });
}

function configureDatabase(ctx, runtime) {
  if (ctx.flags.skipDatabase) return { status: 'SKIPPED' };
  const check = python(ctx, runtime, ['migrate', '--check']).json;
  const states = new Set((check.lanes || []).map((lane) => lane.state));
  if (check.error) return { status: 'BLOCKED', code: databaseCode(check.error), check };
  if (states.has('UNREACHABLE')) return { status: 'BLOCKED', code: 'DATABASE_UNREACHABLE', check };
  if (states.has('AUTHENTICATION_FAILED')) return { status: 'BLOCKED', code: 'DATABASE_AUTHENTICATION_FAILED', check };
  if (states.has('INCOMPATIBLE')) return { status: 'BLOCKED', code: 'MIGRATIONS_INCOMPATIBLE', check };
  if (states.has('DATABASE_MISSING') && !ctx.flags.createDatabases) return { status: 'BLOCKED', code: 'DATABASE_MISSING', check };
  if (check.status === 'CURRENT') return { status: 'CURRENT', check };
  const unconsented = unconsentedMigration(check, ctx.flags);
  if (unconsented) return { status: 'BLOCKED', code: 'MIGRATION_CONSENT_REQUIRED', lanes: unconsented, check };
  const args = ['migrate', ...(ctx.flags.createDatabases ? ['--create-databases'] : [])];
  const applied = python(ctx, runtime, args, { timeoutMs: 900000 }).json;
  return { status: applied.status, code: applied.status === 'CURRENT' ? undefined : (applied.code || 'MIGRATIONS_PENDING'), applied };
}

async function run(ctx) {
  if (ctx.flags.dbPassword !== undefined) throw new PadosError('SECRET_REFUSED');
  const paths = layout(ctx.home);
  const existing = fs.existsSync(paths.configFile);
  const previous = readCurrent(ctx.home);
  const storage = await chooseStorage(ctx.flags, ctx.interactive);
  const minFree = parseMinFree(ctx.flags.minFreeBytes);
  const report = { home: ctx.home, existing_installation: existing, previous_runtime: previous && previous.version };
  if (existing && !ctx.json) write(`Existing PADOS installation found at ${ctx.home}; configuration and data are kept.`);

  // Runtime package resolution + disk check happen before anything is written.
  const plan = { storage, reason: storage === 'FULL_LOCAL' ? 'FULL_LOCAL keeps artifacts locally' : 'runtime size', runtimeBytes: 0 };
  if (!(ctx.env.PADOS_CLI_DEV_PYTHON && ctx.env.PADOS_CLI_DEV_APP)) {
    const pkg = resolveRuntimePackage({ env: ctx.env });
    assertNoUnconsentedUpgrade(existing || Boolean(previous), previous, pkg.version, ctx.flags,
      { installed: installedDigest(ctx.home, previous), shipped: pkg.manifest.files.digest });
    plan.runtimeBytes = pkg.manifest.files.bytes;
  }
  await confirmDisk(ctx, plan);
  ctx.flags.browserPairing = await choosePairing(ctx, !existing || Boolean(ctx.flags.reconfigure));
  if (ctx.flags.managedDatabase && !existing) claimHome(ctx.home);
  fs.mkdirSync(ctx.home, { recursive: true });
  return withLifecycle(ctx, 'init', () => install(ctx, { existing, storage, minFree, report }));
}

async function install(ctx, { existing, storage, minFree, report }) {
  const paths = layout(ctx.home);
  if (existing && await recovery.recover(ctx) === 'NO_BACKUP') throw new PadosError('UPDATE_NOT_FINISHED');
  const runtimeResult = installPlatformRuntime(ctx, minFree);
  ensureLayout(ctx.home);
  report.runtime = { version: runtimeResult.runtime.version, newly_installed: runtimeResult.installed, bytes: runtimeResult.bytes };
  const folders = python(ctx, runtimeResult.runtime, ['private-folders']);
  if (folders.status !== 0 && folders.json && folders.json.code === 'FOLDER_OF_ADMINISTRATORS') throw new PadosError('FOLDER_OF_ADMINISTRATORS', { details: folders.json });
  report.config = writeConfiguration(ctx, existing, runtimeResult.runtime);
  finishConfiguration(ctx, runtimeResult.runtime, report.config);

  const profileExists = fs.existsSync(paths.storageProfile);
  if (!profileExists || ctx.flags.reconfigure || ctx.flags.storage || minFree !== undefined) {
    const args = ['storage-profile', '--mode', storage, ...(minFree !== undefined ? ['--min-free-bytes', String(minFree)] : [])];
    const profile = python(ctx, runtimeResult.runtime, args);
    if (profile.status !== 0) throw new PadosError('RUNTIME_COMMAND_FAILED', { details: profile.json });
    report.storage_profile = profile.json.profile;
  }
  const validation = python(ctx, runtimeResult.runtime, ['validate-config']);
  if (validation.status !== 0) {
    throw new PadosError('CONFIG_INVALID', { details: validation.json, action: 'pados doctor; fix the configuration file or re-run pados init --reconfigure' });
  }
  const doctor = await withDatabase(ctx, runtimeResult.runtime, () => {
    report.database = configureDatabase(ctx, runtimeResult.runtime);
    return python(ctx, runtimeResult.runtime, ['doctor']).json;
  });
  report.doctor = doctor;
  return show(ctx, report, storage);
}

function show(ctx, report, storage) {
  const { doctor } = report;
  if (ctx.json) {
    write(JSON.stringify(report, null, 2));
  } else {
    write(`PADOS runtime ${report.runtime.version} ${report.runtime.newly_installed ? 'installed' : 'already installed'} in ${ctx.home}`);
    write(`Configuration: ${report.config.file}${report.config.written ? '' : ' (kept)'}`);
    write(`Storage mode: ${storage}`);
    write(`Database: ${report.database.status}${report.database.code ? ` (${report.database.code})` : ''}`);
    if (report.database.status !== 'CURRENT' && report.database.status !== 'SKIPPED') {
      for (const line of laneLines(report.database)) write(line);
    }
    if (report.database.code === 'MIGRATION_CONSENT_REQUIRED') {
      write('Nothing was migrated. Back up first (pados backup --to DIR), then run: pados init --migrate');
    }
    write('');
    write(renderDoctor(doctor));
    write('');
    write(doctor.status === 'BLOCKED'
      ? 'PADOS is installed but not ready. Fix the BLOCKED items above, then run: pados doctor'
      : 'Next: pados up');
  }
  return 0;
}

module.exports = { SPEC, run, choosePairing, STORAGE_MODES, freeBytes, ask, ignoredConfigFlags, laneLines, unconsentedMigration };
