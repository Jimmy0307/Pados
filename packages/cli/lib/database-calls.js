'use strict';
// How this command line talks to the private PostgreSQL of an installation (src/pados/install/postgres_cli.py).

const { spawn } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const { PadosError } = require('./errors');
const { readConfigValues } = require('./config');
const { childEnv, pythonArgs, runPython, workingDirectory } = require('./runtime');

const READY_MS = 90000; // the locks are waited for 30 seconds; the rest is for a slow start of Python
const STOP_MS = 900000;

function isManaged(home) {
  try {
    return String(readConfigValues(home).PADOS_DB_MANAGED || '').toLowerCase() === 'true';
  } catch {
    return false; // no configuration yet
  }
}

// How the runtime of an earlier version, which does not look at the server, says that it cannot read the configuration. The stop goes on
// as it did with that version: otherwise neither "Stop PADOS" nor the setup that repairs it could ever succeed.
const CANNOT_READ = new Set(['ConfigFileError', 'UnicodeDecodeError']);

// A missing file, or one that holds none of our settings (another encoding, for example), does not tell whose database runs.
function saysNothing(home) {
  try {
    return !Object.keys(readConfigValues(home)).some((name) => name.startsWith('PADOS_'));
  } catch {
    return true;
  }
}

// `start` and `stop` name this process: the server is stopped when nobody else uses it.
function call(ctx, runtime, action) {
  const unknown = action === 'stop' && saysNothing(ctx.home); // then Python looks at the server itself
  if (action !== 'create' && !unknown && !isManaged(ctx.home)) return { managed: false, started: false };
  const args = ['postgres', action, ...(action === 'create' ? [] : ['--user', String(process.pid)])];
  const { json } = runPython(runtime, ctx.home, args, { env: ctx.env, timeoutMs: 900000 });
  if (unknown && json.ok !== true && CANNOT_READ.has(json.message)) return { managed: false, started: false };
  return checked(json);
}

function checked(json) {
  if (json.ok !== true) {
    throw new PadosError('PRIVATE_DATABASE_FAILED', { cause: `${json.message} (${json.code})`, details: json });
  }
  return json;
}

// A runtime of an earlier version does not know it; then the database is stopped after the API, as that version did.
function canHold(runtime) {
  try {
    return fs.readFileSync(path.join(runtime.appDir, 'src', 'pados', 'install', 'postgres_cli.py'), 'utf8').includes('def stop_when_told');
  } catch {
    return false;
  }
}

// What the process says: the word READY, then one JSON document. `next` waits for either.
function conversation(child) {
  let text = '';
  let ended = false;
  const waiting = new Set();
  const look = () => { for (const one of waiting) one(); };
  child.stdout.setEncoding('utf8').on('data', (more) => { text += more; look(); });
  child.on('error', () => { ended = true; look(); });
  child.on('close', () => { ended = true; look(); });
  child.stdin.on('error', () => undefined); // it ended before the word: `close` tells
  const until = (done, timeoutMs) => new Promise((resolve) => {
    const one = () => { if (done()) { clearTimeout(timer); waiting.delete(one); resolve(true); } };
    const timer = setTimeout(() => { waiting.delete(one); resolve(false); }, timeoutMs);
    waiting.add(one);
    one();
  });
  const answer = () => { try { return JSON.parse(text.replace(/^READY\r?\n/, '')); } catch { return null; } };
  return { ready: () => /^READY\r?\n/.test(text), hasEnded: () => ended, until, answer };
}

// Takes the locks that a refusal depends on, and keeps them while the API ends (stop_when_told in postgres_cli.py). Returns null when
// this runtime cannot do it, the answer of a refusal (`because`), or { finish, release }. After `release` nothing is held.
async function holdForStop(ctx, runtime, apiPid, { readyMs = READY_MS } = {}) {
  if (!canHold(runtime)) return null;
  const env = childEnv(ctx.home, ctx.env);
  if (runtime.dev && ctx.env.PADOS_CLI_DEV_PYTHONPATH) env.PYTHONPATH = ctx.env.PADOS_CLI_DEV_PYTHONPATH;
  const child = spawn(runtime.python, pythonArgs(runtime, ['postgres', 'stop', '--when-told', '--user', String(apiPid), '--home', ctx.home]),
    { cwd: workingDirectory(runtime, ctx.home), env, stdio: ['pipe', 'pipe', 'ignore'], windowsHide: true });
  const talk = conversation(child);
  const release = async () => {
    child.stdin.end();
    if (!(await talk.until(talk.hasEnded, 10000))) child.kill();
  };
  if (!(await talk.until(() => talk.ready() || talk.hasEnded(), readyMs))) {
    child.kill();
    throw new PadosError('PADOS_BUSY', { cause: 'The database of PADOS gave no answer in time. Nothing was stopped.' });
  }
  if (!talk.ready()) return talk.answer() ? checked(talk.answer()) : null; // null: this Python does not run
  const finish = async () => {
    child.stdin.end('go\n');
    await talk.until(talk.hasEnded, STOP_MS);
    const json = talk.answer();
    if (!json) throw new PadosError('RUNTIME_COMMAND_FAILED', { cause: 'The PADOS runtime gave no answer.' });
    return checked(json).managed ? json.status : null;
  };
  return { finish, release };
}

module.exports = { isManaged, call, holdForStop };
