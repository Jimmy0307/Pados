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
const { startChecked } = require('../lib/commands/lifecycle');

// A server that ends at once and wrote `said`; `meanwhile` runs after PADOS had looked at the port.
async function starting(said, meanwhile = () => undefined) {
  const home = tempDir();
  fs.mkdirSync(path.join(home, 'state'), { recursive: true });
  const stderr = path.join(home, 'start.err.log');
  fs.writeFileSync(stderr, said);
  const probe = net.createServer();
  await new Promise((resolve) => { probe.listen(0, '127.0.0.1', resolve); });
  const { port } = probe.address();
  await new Promise((resolve) => { probe.close(resolve); });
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
  await assert.rejects(starting("ERROR:    [Errno 10048] error while attempting to bind on address ('127.0.0.1', 8088): [winerror 10048] ..."), code('PORT_IN_USE'));
  await assert.rejects(starting("ERROR:    [Errno 98] error while attempting to bind on address ('127.0.0.1', 8088): address already in use"), code('PORT_IN_USE'));
});

test('every other end of the server is a failed start', async () => {
  await assert.rejects(starting('ImportError: broken'), code('START_FAILED'));
});
