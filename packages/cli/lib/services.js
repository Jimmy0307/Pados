'use strict';
// Background service management for `pados up/down/status`. The service is Core's API (served by
// `python -m pados.install serve`, i.e. pados.api.app). State lives in PADOS_HOME/state/services.json; a
// random instance id on the command line lets `down` verify that a pid is the process this CLI started.

const crypto = require('node:crypto');
const fs = require('node:fs');
const http = require('node:http');
const net = require('node:net');
const path = require('node:path');
const { spawn, spawnSync } = require('node:child_process');
const { PadosError } = require('./errors');
const { removeTree } = require('./files');
const { layout, systemProgram, SYSTEM_TOOL_MS } = require('./home');
const { pageUrl } = require('./config');
const { replaceFile } = require('./replace');
const { childEnv, pythonArgs, workingDirectory } = require('./runtime');

function readState(home) {
  try {
    return JSON.parse(fs.readFileSync(layout(home).services, 'utf8'));
  } catch {
    return null;
  }
}

function writeState(home, state) {
  const file = layout(home).services;
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(`${file}.tmp`, `${JSON.stringify(state, null, 2)}\n`, { mode: 0o600 });
  replaceFile(`${file}.tmp`, file);
}

function clearState(home) {
  removeTree(layout(home).services);
}

// Command line of a live pid, or null when the process does not exist.
function commandLineOf(pid, platform = process.platform) {
  if (!Number.isInteger(pid) || pid <= 0) return null;
  if (platform === 'linux') {
    try {
      return fs.readFileSync(`/proc/${pid}/cmdline`, 'utf8').split('\0').join(' ').trim();
    } catch {
      return null;
    }
  }
  if (platform === 'win32') {
    const script = `$p = Get-CimInstance Win32_Process -Filter "ProcessId=${pid}"; if ($p) { $p.CommandLine }`;
    const result = spawnSync(systemProgram('WindowsPowerShell', 'v1.0', 'powershell.exe'), ['-NoProfile', '-NonInteractive', '-Command', script],
      { encoding: 'utf8', windowsHide: true, timeout: 20000 });
    const text = (result.stdout || '').trim();
    return result.status === 0 && text ? text : null;
  }
  const result = spawnSync('ps', ['-o', 'command=', '-p', String(pid)], { encoding: 'utf8', timeout: SYSTEM_TOOL_MS });
  const text = (result.stdout || '').trim();
  return result.status === 0 && text ? text : null;
}

function isOwned(state, lookup = commandLineOf) {
  if (!state || !state.pid || !state.instance_id) return false;
  const line = lookup(state.pid);
  return Boolean(line && line.includes(state.instance_id) && line.includes('pados.install'));
}

function portIsFree(host, port) {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.once('error', () => resolve(false));
    server.listen({ host: host === 'localhost' ? '127.0.0.1' : host, port, exclusive: true }, () => {
      server.close(() => resolve(true));
    });
  });
}

// The address for a person: a security key works only under the name localhost, and that name is given only while the
// running server itself holds it (it records that at its start).
function personUrl(home, state) {
  let recorded = '';
  try { recorded = fs.readFileSync(path.join(layout(home).state, 'api.localhost'), 'utf8').trim(); } catch { recorded = ''; }
  return recorded === `${state.instance_id} ours` ? pageUrl(state.endpoint) : `${state.endpoint}/ui/operator.html`;
}

function getJson(url, timeoutMs = 3000) {
  return new Promise((resolve) => {
    const request = http.get(url, { timeout: timeoutMs }, (response) => {
      let body = '';
      response.setEncoding('utf8');
      response.on('data', (chunk) => { body += chunk; });
      response.on('end', () => {
        let json = null;
        try { json = JSON.parse(body); } catch { json = null; }
        resolve({ ok: true, status: response.statusCode, json });
      });
    });
    request.on('timeout', () => request.destroy(new Error('timeout')));
    request.on('error', (error) => resolve({ ok: false, error: error.code || error.message }));
  });
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Linux: a process that ended keeps its number until its parent asks how. In a container whose first program never asks, that is for ever.
function hasEnded(pid, platform = process.platform) {
  if (platform !== 'linux') return false;
  try {
    const stat = fs.readFileSync(`/proc/${pid}/stat`, 'utf8');
    return 'ZX'.includes(stat.slice(stat.lastIndexOf(')') + 2)[0]); // after the name, which may hold anything
  } catch {
    return false;
  }
}

function isAlive(pid) {
  try {
    process.kill(pid, 0);
    return !hasEnded(pid);
  } catch (error) {
    return error.code === 'EPERM';
  }
}

// What a start prints before the server has its own bounded log (pados-api.NNNNNN.log) goes to one pair of files per
// start; after 256 KiB the server stops writing there. Only files with this name are removed: `api-*` files of earlier
// versions stay until the owner confirms `pados storage cleanup`.
const KEPT_STARTS = 10;
const START_LOG = /^start-(\d{4}-\d\d-\d\dT[\dZ-]+)\.(?:out|err)\.log$/;

function dropOldStartLogs(logs, keep = KEPT_STARTS) {
  const names = fs.readdirSync(logs).filter((name) => START_LOG.test(name));
  const stamps = [...new Set(names.map((name) => START_LOG.exec(name)[1]))].sort().reverse();
  const old = new Set(stamps.slice(keep));
  for (const name of names.filter((item) => old.has(START_LOG.exec(item)[1]))) {
    try {
      fs.unlinkSync(path.join(logs, name));
    } catch { /* still open in another program: the next start tries again */ }
  }
}

function startApi(home, runtime, endpoint, env = process.env) {
  const paths = layout(home);
  const instanceId = crypto.randomUUID();
  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  const stdoutLog = path.join(paths.logs, `start-${stamp}.out.log`);
  const stderrLog = path.join(paths.logs, `start-${stamp}.err.log`);
  dropOldStartLogs(paths.logs, KEPT_STARTS - 1);
  const out = fs.openSync(stdoutLog, 'a', 0o600);
  const err = fs.openSync(stderrLog, 'a', 0o600);
  const runEnv = childEnv(home, env);
  if (runtime.dev && env.PADOS_CLI_DEV_PYTHONPATH) runEnv.PYTHONPATH = env.PADOS_CLI_DEV_PYTHONPATH;
  const child = spawn(runtime.python, pythonArgs(runtime, ['serve', '--home', home, '--instance-id', instanceId]), {
    cwd: workingDirectory(runtime, home), env: runEnv, detached: true, stdio: ['ignore', out, err], windowsHide: true,
  });
  child.unref();
  fs.closeSync(out);
  fs.closeSync(err);
  const state = {
    schema: 'pados.cli.services.v1', service: 'api', pid: child.pid, instance_id: instanceId,
    started_at: new Date().toISOString(), runtime_version: runtime.version, endpoint: endpoint.base,
    logs: { stdout: stdoutLog, stderr: stderrLog }, proves: canProve(runtime),
  };
  writeState(home, state);
  return state;
}

// Whether this version answers GET /health/instance (src/pados/install/serve.py).
function canProve(runtime) {
  try {
    return fs.readFileSync(path.join(runtime.appDir, 'src', 'pados', 'install', 'serve.py'), 'utf8').includes('/health/instance');
  } catch {
    return false;
  }
}

// Another program could have taken the port. Only our server knows the instance id, so nothing secret is sent before this.
async function isInstance(state) {
  if (!state.proves) return true;
  const challenge = crypto.randomBytes(24).toString('hex');
  const answer = await getJson(`${state.endpoint}/health/instance?challenge=${challenge}`);
  const expected = crypto.createHmac('sha256', state.instance_id).update(challenge).digest();
  const given = Buffer.from(String((answer.json && answer.json.proof) || ''), 'hex');
  return given.length === expected.length && crypto.timingSafeEqual(given, expected);
}

async function waitHealthy(state, { timeoutMs = 90000, intervalMs = 500 } = {}) {
  const deadline = Date.now() + timeoutMs;
  let last = null;
  while (Date.now() < deadline) {
    if (!isAlive(state.pid)) return { healthy: false, exited: true, last };
    last = await getJson(`${state.endpoint}/health`);
    if (last.ok && last.status === 200 && last.json && last.json.status === 'ok' && await isInstance(state)) return { healthy: true, last };
    await sleep(intervalMs);
  }
  return { healthy: false, exited: false, last };
}

async function waitExit(pid, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (!isAlive(pid)) return true;
    await sleep(250);
  }
  return !isAlive(pid);
}

// Windows has no SIGTERM for a detached console-less process: ask the server itself to drain (UX-2), and force
// termination only if it has not exited within gracefulMs.
async function stopProcess(pid, { timeoutMs = 15000, gracefulMs = 10000, platform = process.platform, stopFile,
  instanceId } = {}) {
  if (platform === 'win32') {
    if (stopFile && instanceId) {
      fs.mkdirSync(path.dirname(stopFile), { recursive: true });
      fs.writeFileSync(stopFile, instanceId, { mode: 0o600 });
      const graceful = await waitExit(pid, gracefulMs);
      removeTree(stopFile);
      if (graceful) return { stopped: true, forced: false };
    }
    spawnSync(systemProgram('taskkill.exe'), ['/PID', String(pid), '/T', '/F'], { windowsHide: true, encoding: 'utf8', timeout: SYSTEM_TOOL_MS });
    if (await waitExit(pid, timeoutMs)) return { stopped: true, forced: true };
  } else {
    try { process.kill(pid, 'SIGTERM'); } catch { /* already gone */ }
    if (await waitExit(pid, timeoutMs)) return { stopped: true, forced: false };
  }
  try { process.kill(pid, 'SIGKILL'); } catch { /* already gone */ }
  await sleep(500);
  return { stopped: !isAlive(pid), forced: true };
}

async function stopApi(home, { lookup = commandLineOf } = {}) {
  const state = readState(home);
  if (!state) throw new PadosError('NOT_RUNNING');
  if (!isOwned(state, lookup)) {
    clearState(home);
    const alive = isAlive(state.pid);
    if (!alive) return { stopped: false, stale: true, pid: state.pid };
    throw new PadosError('NOT_OWNED', { details: { pid: state.pid } });
  }
  const result = await stopProcess(state.pid, {
    stopFile: path.join(layout(home).state, 'api.stop'), instanceId: state.instance_id,
  });
  if (!result.stopped) {
    throw new PadosError('INTERNAL_ERROR', { cause: `PADOS process ${state.pid} did not stop.` });
  }
  clearState(home);
  return { stopped: true, pid: state.pid, forced: result.forced };
}

module.exports = {
  dropOldStartLogs, isInstance,
  stopProcess,
  readState, writeState, clearState, commandLineOf, isOwned, portIsFree, personUrl, getJson, startApi, waitHealthy,
  stopApi, isAlive, sleep,
};
