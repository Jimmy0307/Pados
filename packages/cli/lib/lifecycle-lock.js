'use strict';
// One command at a time starts, stops, updates or restores an installation. The lock is a named pipe (Windows) or an
// abstract socket (Linux) with a name that only this PADOS_HOME knows: it cannot be made twice, and the operating system
// takes it away when its owner ends, however that happens. src/pados/install/lifecycle_lock.py takes the same one.

const crypto = require('node:crypto');
const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');
const { PadosError } = require('./errors');
const { layout } = require('./home');

const WAIT_MS = 30000;
const held = new Set(); // a command that calls another one keeps its lock

function lockName(home) {
  const file = path.join(layout(home).state, 'lifecycle.id');
  fs.mkdirSync(path.dirname(file), { recursive: true });
  try {
    fs.writeFileSync(file, crypto.randomBytes(16).toString('hex'), { flag: 'wx', mode: 0o600 });
  } catch (error) {
    if (error.code !== 'EEXIST') throw error;
  }
  const id = fs.readFileSync(file, 'utf8').trim();
  if (!/^[0-9a-f]{32}$/.test(id)) {
    throw new PadosError('PADOS_BUSY', { cause: `The file ${file} is damaged.`, action: 'delete that file, then try again' });
  }
  return process.platform === 'win32' ? `\\\\.\\pipe\\pados-${id}` : `\0pados-${id}`;
}

function tryLock(name) {
  return new Promise((resolve, reject) => {
    const server = net.createServer((socket) => socket.destroy());
    server.once('error', (error) => (['EADDRINUSE', 'EACCES'].includes(error.code) ? resolve(null) : reject(error)));
    server.listen(name, () => resolve(server.unref()));
  });
}

const infoFile = (home) => path.join(layout(home).state, 'lifecycle.json');

function busy(home) {
  let command = 'another command';
  try {
    command = `"pados ${JSON.parse(fs.readFileSync(infoFile(home), 'utf8')).command}"`;
  } catch { /* its owner has not written it yet */ }
  return new PadosError('PADOS_BUSY', { cause: `PADOS is busy with ${command}. Nothing was done.` });
}

async function withLifecycle(ctx, command, work, { waitMs = WAIT_MS } = {}) {
  const { home } = ctx;
  if (held.has(home) || !fs.existsSync(home) || !['win32', 'linux'].includes(process.platform)) return work();
  const name = lockName(home);
  const deadline = Date.now() + waitMs;
  let server = await tryLock(name);
  while (!server) {
    if (Date.now() > deadline) throw busy(home);
    await new Promise((resolve) => { setTimeout(resolve, 250); });
    server = await tryLock(name);
  }
  held.add(home);
  try {
    fs.writeFileSync(infoFile(home), JSON.stringify({ command, pid: process.pid }));
    return await work();
  } finally {
    held.delete(home);
    await new Promise((resolve) => { server.close(resolve); });
  }
}

const holds = (home) => held.has(home);

module.exports = { withLifecycle, holds };
