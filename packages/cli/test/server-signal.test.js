'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { removeTree } = require('../lib/files');
const { serverOf, stopServers } = require('../lib/server-signal');

function homeWithServer(t, pid) {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'pados-signal-'));
  t.after(() => removeTree(home));
  const data = path.join(home, 'data', 'postgres', '18');
  fs.mkdirSync(data, { recursive: true });
  const file = path.join(data, 'postmaster.pid');
  fs.writeFileSync(file, [pid, data.replaceAll('\\', '/'), '1', '5432'].join('\n'));
  return { home, data, file };
}

// Stands in for the first process of the server: it ends when it gets the byte (Windows) or the signal of a fast shutdown.
const SERVER = `
const end = () => process.exit(0);
if (process.platform === 'win32') {
  require('node:net').createServer((pipe) => pipe.on('data', (data) => { if (data[0] === 2) { pipe.write(data); setTimeout(end, 100); } }))
    .listen('\\\\\\\\.\\\\pipe\\\\pgsignal_' + process.pid, () => console.log('ready'));
} else { process.on('SIGINT', end); setInterval(() => undefined, 1000); console.log('ready'); }`;

async function server(t) {
  const child = spawn(process.execPath, ['-e', SERVER], { stdio: ['ignore', 'pipe', 'inherit'] });
  t.after(() => child.kill('SIGKILL'));
  await new Promise((resolve) => child.stdout.once('data', resolve));
  return child;
}

test('the server of this data directory is stopped without the runtime', async (t) => {
  const child = await server(t);
  const { home, data } = homeWithServer(t, child.pid);
  const ended = new Promise((resolve) => child.once('exit', resolve));
  assert.equal(await stopServers(home, { lookup: () => `"C:\\x\\postgres.exe" "-D" "${data}"` }), 'STOPPED');
  assert.equal(await ended, 0);
});

test('a process id that belongs to somebody else is left alone', async (t) => {
  const child = await server(t);
  const { home, file, data } = homeWithServer(t, child.pid);
  for (const line of [null, 'notepad.exe', '"postgres.exe" "-D" "D:/another/data"', `editor "${data}"`]) {
    assert.equal(serverOf(file, () => line), null);
  }
  assert.equal(await stopServers(home, { lookup: () => 'notepad.exe' }), null);
  assert.equal(child.exitCode, null);
  assert.equal(await stopServers(path.join(home, 'nothing')), null);
});

test('a server that does not stop is not called stopped', async (t) => {
  const { home, data } = homeWithServer(t, process.pid);
  const ignore = () => undefined;
  process.on('SIGINT', ignore);
  t.after(() => process.off('SIGINT', ignore));
  assert.equal(await stopServers(home, { lookup: () => `postgres -D ${data}`, timeoutMs: 500 }), 'STILL_RUNNING');
});
