'use strict';
// The private PostgreSQL of an installation (src/pados/install/local_postgres.py does the work). A command that needs the
// database starts it when it does not run, and stops it again unless PADOS itself is running by then.

const { PadosError } = require('./errors');
const { readConfigValues } = require('./config');
const { runPython } = require('./runtime');
const services = require('./services');

function isManaged(home) {
  try {
    return String(readConfigValues(home).PADOS_DB_MANAGED || '').toLowerCase() === 'true';
  } catch {
    return false; // no configuration yet
  }
}

function call(ctx, runtime, action) {
  const { json } = runPython(runtime, ctx.home, ['postgres', action], { env: ctx.env, timeoutMs: 900000 });
  if (json.ok !== true) {
    throw new PadosError('PRIVATE_DATABASE_FAILED', { cause: `${json.message} (${json.code})`, details: json });
  }
  return json;
}

function startDatabase(ctx, runtime) {
  return isManaged(ctx.home) ? call(ctx, runtime, 'start') : { managed: false, started: false };
}

function stopDatabase(ctx, runtime) {
  return isManaged(ctx.home) ? call(ctx, runtime, 'stop') : { managed: false };
}

function apiRuns(home) {
  const state = services.readState(home);
  return Boolean(state && services.isOwned(state));
}

async function withDatabase(ctx, runtime, work) {
  const database = startDatabase(ctx, runtime);
  try {
    return await work();
  } finally {
    if (database.started && !apiRuns(ctx.home)) stopDatabase(ctx, runtime);
  }
}

module.exports = { isManaged, call, startDatabase, stopDatabase, withDatabase };
