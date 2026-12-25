'use strict';
// The private PostgreSQL of an installation (src/pados/install/local_postgres.py does the work). A command that needs the
// database starts it when it does not run, and stops it again unless PADOS itself or another command uses it by then.

const { PadosError } = require('./errors');
const { call, holdForStop, isManaged } = require('./database-calls');
const { holds } = require('./lifecycle-lock');
const recovery = require('./recovery');
const services = require('./services');

const startDatabase = (ctx, runtime) => call(ctx, runtime, 'start');
const stopDatabase = (ctx, runtime) => call(ctx, runtime, 'stop');

function apiRuns(home) {
  const state = services.readState(home);
  return Boolean(state && services.isOwned(state));
}

async function withDatabase(ctx, runtime, work) {
  // The commands that may repair it hold the lifecycle lock and did so before they came here.
  if (!holds(ctx.home) && recovery.interrupted(ctx.home)) throw new PadosError('UPDATE_NOT_FINISHED');
  const database = startDatabase(ctx, runtime);
  try {
    return await work();
  } finally {
    if (database.managed && !apiRuns(ctx.home)) stopDatabase(ctx, runtime);
  }
}

module.exports = { isManaged, call, holdForStop, startDatabase, stopDatabase, withDatabase };
