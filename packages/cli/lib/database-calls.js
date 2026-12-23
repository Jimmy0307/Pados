'use strict';
// How this command line talks to the private PostgreSQL of an installation (src/pados/install/postgres_cli.py).

const { PadosError } = require('./errors');
const { readConfigValues } = require('./config');
const { runPython } = require('./runtime');

function isManaged(home) {
  try {
    return String(readConfigValues(home).PADOS_DB_MANAGED || '').toLowerCase() === 'true';
  } catch {
    return false; // no configuration yet
  }
}

// `start` and `stop` name this process: the server is stopped when nobody else uses it.
function call(ctx, runtime, action) {
  if (action !== 'create' && !isManaged(ctx.home)) return { managed: false, started: false };
  const args = ['postgres', action, ...(action === 'create' ? [] : ['--user', String(process.pid)])];
  const { json } = runPython(runtime, ctx.home, args, { env: ctx.env, timeoutMs: 900000 });
  if (json.ok !== true) {
    throw new PadosError('PRIVATE_DATABASE_FAILED', { cause: `${json.message} (${json.code})`, details: json });
  }
  return json;
}

module.exports = { isManaged, call };
