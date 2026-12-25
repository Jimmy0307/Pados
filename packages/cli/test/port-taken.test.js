'use strict';
// Two PADOS that start in the same seconds can both find the same port free. The second one must say so: then another port is taken.

const assert = require('node:assert/strict');
const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');
const { test } = require('node:test');
const { tempDir } = require('./helpers');
const runtimeModule = require('../lib/runtime');
const services = require('../lib/services');

runtimeModule.runPython = () => ({ json: { ok: true, status: 'CURRENT', lanes: [] } }); // before lifecycle.js takes it
const printed = [];
require('../lib/output').write = (text) => { printed.push(text); };
const { startChecked, status } = require('../lib/commands/lifecycle');

// A server that ends at once and wrote `said`; `meanwhile` runs after PADOS had looked at the port.
async function starting(said, meanwhile = () => undefined) {
  const home = tempDir();
  fs.mkdirSync(path.join(home, 'state'), { recursive: true });
  const stderr = path.join(home, 'start.err.log');
  const probe = net.createServer();
  await new Promise((resolve) => { probe.listen(0, '127.0.0.1', resolve); });
  const { port } = probe.address();
  await new Promise((resolve) => { probe.close(resolve); });
  fs.writeFileSync(stderr, said.replaceAll('PORT', port));
  services.startApi = () => ({ pid: 0, endpoint: `http://127.0.0.1:${port}`, logs: { stderr } });
  services.waitHealthy = async () => { await meanwhile(port); return { healthy: false, exited: true }; };
  return startChecked({ home, env: {}, flags: {} }, {}, { host: '127.0.0.1', port });
}

const code = (expected) => (error) => { assert.equal(error.code, expected); return true; };

test('a port that another program took after the look at it is called in use', async () => {
  const other = net.createServer();
  try {
    await assert.rejects(starting('', (port) => new Promise((resolve) => { other.listen(port, '127.0.0.1', resolve); })), code('PORT_IN_USE'));
  } finally {
    other.close();
  }
});

test('the words of the server are enough when the port is free again', async () => {
  await assert.rejects(starting("ERROR:    [Errno 10048] error while attempting to bind on address ('127.0.0.1', PORT): [winerror 10048] ..."), code('PORT_IN_USE'));
  await assert.rejects(starting("ERROR:    [Errno 98] error while attempting to bind on address ('127.0.0.1', PORT): address already in use"), code('PORT_IN_USE'));
});

test('every other end of the server is a failed start', async () => {
  await assert.rejects(starting('ImportError: broken'), code('START_FAILED'));
  // A version that fails at a port of its own is broken: an update must not keep it.
  await assert.rejects(starting("OSError: [Errno 98] error while attempting to bind on address ('127.0.0.1', 1PORT): address already in use"), code('START_FAILED'));
});

test('a port from the environment is changed there, not in the settings', async () => {
  const other = net.createServer();
  await new Promise((resolve) => { other.listen(0, '127.0.0.1', resolve); });
  const { port } = other.address();
  const start = (env) => startChecked({ home: tempDir(), env, flags: {} }, {}, { host: '127.0.0.1', port });
  try {
    await assert.rejects(start({ PADOS_API_PORT: String(port) }), (error) => code('PORT_IN_USE')(error) && /variable PADOS_API_PORT/.test(error.action));
    await assert.rejects(start({}), (error) => code('PORT_IN_USE')(error) && /--api-port/.test(error.action));
  } finally {
    other.close();
  }
});

test('status names the port that PADOS had before, as long as the new one is in use', async () => {
  const home = tempDir();
  for (const name of ['config', 'state']) fs.mkdirSync(path.join(home, name));
  const settings = (port) => fs.writeFileSync(path.join(home, 'config', 'pados.env'), `PADOS_API_PORT=${port}\n`);
  const record = { schema: 'pados.install.address-changed.v1', from: 8088, to: 50001, at: '2026-12-25T10:00:00+00:00', shown: true };
  fs.writeFileSync(path.join(home, 'state', 'address-changed.json'), JSON.stringify(record));
  const said = async (json) => {
    printed.length = 0;
    await status({ home, env: {}, flags: {}, json });
    return printed.join('\n');
  };
  settings(50001);
  assert.match(await said(false), /Since 2026-12-25 PADOS uses port 50001 and not 8088/);
  assert.deepEqual(JSON.parse(await said(true)).port_changed, { from: 8088, to: 50001, at: record.at });
  settings(50002);
  assert.doesNotMatch(await said(false), /50001/);
});
