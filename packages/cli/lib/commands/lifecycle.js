'use strict';
// pados doctor / up / down / status: thin launchers over the PADOS runtime's own checks and Core's API.

const fs = require('node:fs');
const path = require('node:path');
const { PadosError } = require('../errors');
const { addressChange, addressChangeText } = require('../address-notice');
const { removeTree } = require('../files');
const { layout } = require('../home');
const { holdForStop, stopDatabase, startDatabase, withDatabase } = require('../database');
const { activeRuntime, runPython, tail } = require('../runtime');
const { databaseCode } = require('../database-codes');
const { effectiveEndpoint } = require('../config');
const { renderDoctor, write } = require('../output');
const { withLifecycle } = require('../lifecycle-lock');
const recovery = require('../recovery');
const services = require('../services');
const { stopServers } = require('../server-signal');

const LANE_BLOCKERS = [
  ['UNREACHABLE', 'DATABASE_UNREACHABLE'], ['AUTHENTICATION_FAILED', 'DATABASE_AUTHENTICATION_FAILED'],
  ['DATABASE_MISSING', 'DATABASE_MISSING'], ['INCOMPATIBLE', 'MIGRATIONS_INCOMPATIBLE'],
  ['UNINITIALIZED', 'MIGRATIONS_PENDING'], ['UPGRADE_AVAILABLE', 'MIGRATIONS_PENDING'],
];

function requireInitialized(home) {
  if (!fs.existsSync(layout(home).configFile)) throw new PadosError('NOT_INITIALIZED');
}

function doctorBlockedWithoutRuntime(home, error) {
  return {
    schema: 'pados.install.doctor.v1', status: 'BLOCKED', home,
    areas: [{ area: 'core', status: 'BLOCKED', code: error.code, summary: error.message, action: error.action }],
  };
}

async function doctorReport(ctx, runtime, args) {
  try {
    return await withDatabase(ctx, runtime, () => runPython(runtime, ctx.home, args, { env: ctx.env }).json);
  } catch (error) {
    if (!(error instanceof PadosError) || !['PRIVATE_DATABASE_FAILED', 'UPDATE_NOT_FINISHED'].includes(error.code)) throw error;
    const report = doctorBlockedWithoutRuntime(ctx.home, error);
    return { ...report, areas: report.areas.map((area) => ({ ...area, area: 'database' })) };
  }
}

async function doctor(ctx) {
  let report;
  let runtime = null;
  try {
    runtime = activeRuntime(ctx.home, ctx.env);
  } catch (error) {
    if (!(error instanceof PadosError)) throw error;
    report = doctorBlockedWithoutRuntime(ctx.home, error);
  }
  if (runtime) {
    const args = ['doctor', ...(ctx.flags.noDevice ? ['--no-device'] : [])];
    report = await doctorReport(ctx, runtime, args);
    if (report.ok === false) report = doctorBlockedWithoutRuntime(ctx.home, new PadosError(report.code || 'RUNTIME_COMMAND_FAILED'));
    const state = services.readState(ctx.home);
    report.services = state ? { api: { pid: state.pid, owned_and_running: services.isOwned(state), endpoint: state.endpoint } } : { api: null };
  }
  write(ctx.json ? JSON.stringify(report, null, 2) : renderDoctor(report));
  return report.status === 'BLOCKED' ? 1 : 0;
}

function laneBlocker(check) {
  if (check.error) return new PadosError(databaseCode(check.error), { details: check });
  const states = new Set((check.lanes || []).map((lane) => lane.state));
  for (const [state, code] of LANE_BLOCKERS) if (states.has(state)) return new PadosError(code, { details: check });
  return null;
}

async function up(ctx) {
  requireInitialized(ctx.home);
  return withLifecycle(ctx, 'up', () => start(ctx));
}

function report(ctx, result, lines) {
  write(ctx.json ? JSON.stringify(result, null, 2) : lines.join('\n'));
  return 0;
}

async function start(ctx) {
  const recovered = await recovery.recover(ctx);
  if (recovered === 'NO_BACKUP') {
    throw new PadosError('UPDATE_NOT_UNDONE', { cause: 'An update without a backup was interrupted.', action: 'pados update --migrate (it continues), or restore your own backup' });
  }
  const runtime = activeRuntime(ctx.home, ctx.env);
  const endpoint = effectiveEndpoint(ctx.home, ctx.env);
  const existing = services.readState(ctx.home);
  startDatabase(ctx, runtime);
  if (existing && services.isOwned(existing)) {
    if (!(await services.isInstance(existing))) throw new PadosError('API_NOT_ANSWERING');
    const health = await services.getJson(`${existing.endpoint}/health`);
    const ui = services.personUrl(ctx.home, existing);
    return report(ctx, { status: 'ALREADY_RUNNING', pid: existing.pid, endpoint: existing.endpoint, ui, health: health.json },
      [`PADOS is already running (pid ${existing.pid}). UI: ${ui}`]);
  }
  if (existing) services.clearState(ctx.home);
  let state;
  try {
    state = await startChecked(ctx, runtime, endpoint);
  } catch (error) {
    stopDatabase(ctx, runtime);
    throw error;
  }
  removeTree(path.join(layout(ctx.home).state, 'setup-unfinished')); // from now on a missing database is an error
  const result = { status: 'RUNNING', pid: state.pid, endpoint: state.endpoint, ui: services.personUrl(ctx.home, state),
    api_docs: `${state.endpoint}/docs`, runtime_version: state.runtime_version, logs: state.logs, recovered };
  return report(ctx, result, [
    ...(recovered && recovered !== 'ROLLBACK_GIVEN_UP' ? ['An update had been interrupted. PADOS put your data back as it was before that update.'] : []),
    `PADOS is running (pid ${state.pid}, runtime ${state.runtime_version}).`, `UI:  ${result.ui}`, `API: ${result.api_docs}`,
    'Stop with: pados down']);
}

// A port in the environment is stronger than the settings, so the usual advice (another port in the settings) would not help.
const portInUse = ({ host, port }, env) => new PadosError('PORT_IN_USE', { cause: `Port ${port} on ${host} is already in use.`,
  ...(env.PADOS_API_PORT ? { action: 'end the other program, or change the environment variable PADOS_API_PORT, which names this port' } : {}) });

// Between the look at the port and the moment when the server takes it there are seconds: another PADOS that starts now can be first.
// The words of the server count only for the port of PADOS: a version that fails at another port is broken.
async function portWasTaken(endpoint, said) {
  const refused = new RegExp(`\\b${endpoint.port}\\b.*(winerror 10048|address already in use)`, 'i');
  return refused.test(said) || !(await services.portIsFree(endpoint.host, endpoint.port));
}

// Checks the databases and the port, starts the API and waits until it is healthy. A failed start leaves nothing running.
async function startChecked(ctx, runtime, endpoint) {
  const check = runPython(runtime, ctx.home, ['migrate', '--check'], { env: ctx.env }).json;
  if (check.ok === false) throw new PadosError(check.code === 'CONFIG_MISSING' ? 'NOT_INITIALIZED' : 'CONFIG_INVALID', { details: check });
  const blocker = laneBlocker(check);
  if (blocker) throw blocker;
  if (!(await services.portIsFree(endpoint.host, endpoint.port))) throw portInUse(endpoint, ctx.env);
  const state = services.startApi(ctx.home, runtime, endpoint, ctx.env);
  const timeoutMs = Number(ctx.flags.timeout || 90) * 1000;
  const waited = await services.waitHealthy(state, { timeoutMs });
  if (!waited.healthy) {
    const stderr = fs.existsSync(state.logs.stderr) ? tail(fs.readFileSync(state.logs.stderr, 'utf8')) : '';
    if (!waited.exited) await services.stopApi(ctx.home).catch(() => undefined);
    services.clearState(ctx.home);
    if (waited.exited && await portWasTaken(endpoint, stderr)) throw portInUse(endpoint, ctx.env);
    throw new PadosError(waited.exited ? 'START_FAILED' : 'HEALTH_TIMEOUT', { details: { log: state.logs.stderr, stderr_tail: stderr } });
  }
  return state;
}

// The database stops last, and also when the API had ended by itself.
async function stopOwnDatabase(ctx) {
  let runtime;
  try {
    runtime = activeRuntime(ctx.home, ctx.env);
  } catch {
    // Missing or damaged: the server can run all the same, and nobody else would stop it.
    const answer = await stopServers(ctx.home);
    if (answer === 'STILL_RUNNING') throw new PadosError('DATABASE_NOT_STOPPED');
    return answer;
  }
  const answer = stopDatabase(ctx, runtime);
  return answer.managed ? answer.status : null;
}

const DATABASE_IN_USE = 'The database still serves another PADOS command and stops when that has finished.';

async function down(ctx) {
  return withLifecycle(ctx, 'down', () => stop(ctx));
}

// While the API runs, a refusal comes before anything ends. null: nothing to hold, the database is stopped after the API as it is.
async function holdOrRefuse(ctx) {
  const state = services.readState(ctx.home);
  if (!services.isOwned(state)) return null;
  let runtime;
  try {
    runtime = activeRuntime(ctx.home, ctx.env);
  } catch {
    return null; // missing or damaged: stopOwnDatabase does without it
  }
  const hold = await holdForStop(ctx, runtime, state.pid);
  if (!hold || hold.finish) return hold;
  if (hold.because === 'SERVER_BUSY') throw new PadosError('PADOS_BUSY', { cause: 'Another PADOS command starts or stops the database. Nothing was stopped.' });
  if (hold.because !== 'ANOTHER_COMMAND') throw new PadosError('DATABASE_WORK_RUNS');
  if (ctx.flags.unlessInUse) throw new PadosError('DATABASE_IN_USE');
  return null;
}

async function stop(ctx) {
  const hold = await holdOrRefuse(ctx);
  try {
    return await stopBoth(ctx, async () => (hold ? hold.finish() : stopOwnDatabase(ctx)));
  } finally {
    if (hold) await hold.release();
  }
}

// The server has ended by now, whatever happens to the database: a failure says so.
async function afterTheServer(stopTheDatabase) {
  try {
    return await stopTheDatabase();
  } catch (error) {
    if (!(error instanceof PadosError)) throw error;
    throw new PadosError(error.code, { cause: `PADOS is stopped, but its database may still run. ${error.message}`, action: error.action, details: error.details });
  }
}

async function stopBoth(ctx, stopTheDatabase) {
  let result;
  try {
    result = await services.stopApi(ctx.home);
  } catch (error) {
    if (error instanceof PadosError && error.code === 'NOT_RUNNING') {
      const database = await stopTheDatabase();
      return report(ctx, { status: 'NOT_RUNNING', database },
        ['PADOS is not running (nothing to stop).', ...(database === 'IN_USE' ? [DATABASE_IN_USE] : [])]);
    }
    throw error;
  }
  const database = await afterTheServer(stopTheDatabase);
  return report(ctx, { status: result.stale ? 'STALE_RECORD_CLEARED' : 'STOPPED', ...result, database }, [
    result.stale ? `No PADOS process was running (stale record for pid ${result.pid} cleared).` : `PADOS stopped (pid ${result.pid}).`,
    ...(database === 'IN_USE' ? [DATABASE_IN_USE] : [])]);
}

async function status(ctx) {
  const state = services.readState(ctx.home);
  const owned = state ? services.isOwned(state) : false;
  const result = { home: ctx.home, initialized: fs.existsSync(layout(ctx.home).configFile), running: owned };
  const moved = result.initialized ? addressChange(ctx.home, effectiveEndpoint(ctx.home, ctx.env).port) : null;
  if (moved) result.port_changed = moved;
  if (state) {
    result.pid = state.pid;
    result.endpoint = state.endpoint;
    result.runtime_version = state.runtime_version;
    result.started_at = state.started_at;
  }
  if (owned) {
    result.ui = services.personUrl(ctx.home, state);
    const health = await services.getJson(`${state.endpoint}/health`);
    const ready = await services.getJson(`${state.endpoint}/ready`);
    result.health = health.json;
    result.ready = ready.ok ? { http_status: ready.status, body: ready.json } : { error: ready.error };
  }
  if (ctx.json) write(JSON.stringify(result, null, 2));
  else if (!owned) write(state ? `PADOS is not running (stale record for pid ${state.pid}).` : 'PADOS is not running.');
  else {
    const db = result.health && result.health.database ? result.health.database.status : 'unknown';
    const readiness = result.ready.http_status === 200 ? 'ready' : 'not fully ready (see pados doctor)';
    write(`PADOS is running (pid ${state.pid}) at ${state.endpoint}`);
    write(`Health: ${result.health ? result.health.status : 'unreachable'}; database: ${db}; readiness: ${readiness}`);
    write(`UI: ${result.ui}`);
  }
  if (moved && !ctx.json) write(addressChangeText(moved));
  return owned ? 0 : 3;
}

module.exports = { doctor, up, down, status, laneBlocker, requireInitialized, startChecked };
