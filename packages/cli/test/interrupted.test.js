'use strict';
// An update that is killed, and commands that run at the same time. The runtime's answers come from a list.

const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const crypto = require('node:crypto');
const path = require('node:path');
const { test, beforeEach } = require('node:test');
const { fakeRuntimePackage, tempDir } = require('./helpers');
const runtimeModule = require('../lib/runtime');
const services = require('../lib/services');
const { PadosError } = require('../lib/errors');
const { cliPackage, platformKey, runtimePackageFor } = require('../lib/platform');

const { isInstance } = services;
let calls;
let answers;

runtimeModule.runPython = (runtime, home, args) => {
  if (args[0] === 'private-folders') return { status: 0, json: { ok: true } }; // before everything: test/private-folders.test.js
  const name = args.slice(0, 2).join(' ');
  calls.push(name);
  const answer = answers[name] || answers[args[0]];
  if (answer instanceof Error) throw answer;
  if (typeof answer === 'function') return { json: answer(runtimeModule.readCurrent(home), args) };
  return { json: answer || { ok: true } };
};
const lifecycle = require('../lib/commands/lifecycle'); // it loads recovery.js, which takes runPython once

lifecycle.startChecked = async () => { calls.push('start'); };
services.portIsFree = async () => true;
services.stopApi = async () => { calls.push('stop api'); };
const update = require('../lib/commands/update');
const recovery = require('../lib/recovery');
const { withLifecycle } = require('../lib/lifecycle-lock');

const PENDING = { ok: true, status: 'UPGRADE_AVAILABLE', lanes: [{ lane: 'operational', database: 'x', state: 'UPGRADE_AVAILABLE' }] };
const code = (expected) => (error) => { assert.equal(error.code, expected); return true; };

beforeEach(() => {
  calls = [];
  answers = { 'migrate --check': PENDING, migrate: { ok: true, status: 'CURRENT' }, 'update-data save': { ok: true, path: 'BACKUP' },
    'update-data undo': { ok: true, kept_aside: {} }, 'update-data recover': { ok: true, status: 'UNDONE' } };
});

function installation() {
  const root = tempDir();
  const home = path.join(root, 'home');
  for (const name of ['config', 'runtime', 'state']) fs.mkdirSync(path.join(home, name), { recursive: true });
  fs.writeFileSync(path.join(home, 'config', 'pados.env'), 'PADOS_API_PORT=8088\n');
  const { name } = runtimePackageFor();
  const old = fakeRuntimePackage(path.join(root, 'old'), { name, version: '0.0.1', platform: platformKey() });
  const offered = fakeRuntimePackage(path.join(root, 'new'), { name, version: cliPackage().version, platform: platformKey() });
  runtimeModule.installRuntime(home, { ...old, version: '0.0.1' });
  runtimeModule.writeCurrent(home, { version: '0.0.1', previous: null });
  const ctx = { home, json: true, interactive: false, env: { PADOS_RUNTIME_PACKAGE_DIR: offered.dir } };
  return { home, ctx, run: (flags = {}) => update.run({ ...ctx, flags }), current: () => runtimeModule.readCurrent(home) };
}

test('a migration that is killed or answers nothing is taken back', async () => {
  const { run, current } = installation();
  answers.migrate = new PadosError('RUNTIME_COMMAND_FAILED');
  await assert.rejects(run({ migrate: true }), code('UPDATE_ROLLED_BACK'));
  assert.equal(calls.at(-1), 'update-data undo');
  assert.equal(current().version, '0.0.1');
  assert.equal(current().pending, undefined);
});

test('before the migration the record names the backup and the version that can undo it', async () => {
  const { run, current } = installation();
  let seen;
  answers.migrate = (record) => { seen = record; return { ok: true, status: 'CURRENT' }; };
  await run({ migrate: true });
  assert.equal(seen.version, '0.0.1');
  assert.equal(seen.pending.backup, 'BACKUP');
  assert.equal(seen.pending.runtime.version, cliPackage().version);
  assert.equal(current().pending, undefined);
});

test('a way back that fails, also without an answer, keeps the record, and the next command finishes it', async () => {
  const { ctx, run, current } = installation();
  answers.migrate = { ok: true, status: 'FAILED' };
  answers['update-data undo'] = new PadosError('RUNTIME_COMMAND_FAILED');
  await assert.rejects(run({ migrate: true }), code('UPDATE_NOT_UNDONE'));
  assert.equal(current().pending.backup, 'BACKUP');
  calls = [];
  answers['update-data recover'] = { ok: false, code: 'X' };
  await assert.rejects(recovery.recover(ctx), code('UPDATE_NOT_UNDONE'));
  assert.equal(current().pending.backup, 'BACKUP');
  answers['update-data recover'] = { ok: true, status: 'UNDONE' };
  assert.equal(await recovery.recover(ctx), 'UPDATE_TAKEN_BACK');
  assert.equal(current().pending, undefined);
  assert.equal(await recovery.recover(ctx), null);
});

test('an update after a killed one first takes that back and only then makes a new backup', async () => {
  const { home, run, current } = installation();
  recovery.begin(home, current(), { kind: 'update', backup: 'OLD-BACKUP', runtime: { version: '0.0.1', directory: '0.0.1' } });
  let args;
  answers['update-data recover'] = (record, given) => { args = given; return { ok: true, status: 'UNDONE' }; };
  await run({ migrate: true });
  assert.deepEqual(args, ['update-data', 'recover', '--backup', 'OLD-BACKUP']);
  assert.deepEqual(calls, ['stop api', 'update-data recover', 'migrate --check', 'update-data save', 'migrate', 'start', 'stop api']);
});

test('a killed rollback is completed', async () => {
  const { home, ctx, current } = installation();
  recovery.begin(home, { version: '9', directory: '9', previous: '0.0.1', previous_version: '0.0.1' },
    { kind: 'rollback', backup: 'B', runtime: { version: '0.0.1', directory: '0.0.1' }, next: { version: '0.0.1', directory: '0.0.1' } });
  assert.equal(await recovery.recover(ctx), 'ROLLBACK_COMPLETED');
  assert.equal(current().version, '0.0.1');
  assert.equal(current().pending, undefined);
});

test('a rollback of an earlier version whose backup was moved away says what to put back', async () => {
  const { home, ctx, current } = installation();
  const backup = path.join(home, 'backups', 'before-update-1');
  recovery.begin(home, current(), { kind: 'rollback', backup, runtime: { version: '0.0.1', directory: '0.0.1' }, next: { version: '0.0.1', directory: '0.0.1' } });
  answers['update-data recover'] = { ok: false, code: 'BACKUP_MANIFEST_INVALID' };
  await assert.rejects(recovery.recover(ctx), (error) => /not at its place.*put it back.*請放回/.test(error.message) && error.message.includes(backup));
  fs.mkdirSync(backup, { recursive: true });
  await assert.rejects(recovery.recover(ctx), (error) => !/put it back/.test(error.message));
  answers['update-data recover'] = { ok: true, status: 'UNDONE' };
  assert.equal(await recovery.recover(ctx), 'ROLLBACK_COMPLETED');
});

// Versions before wrote `pending` without a look at the names; then not even `restore --switch-back` got past it.
test('a rollback that never fitted the databases in use is given up, a killed update is not', async () => {
  const { home, ctx, current } = installation();
  const before = current();
  const runtime = { version: '0.0.1', directory: '0.0.1' };
  answers['update-data recover'] = { ok: false, code: 'BACKUP_OF_OTHER_DATABASES' };
  recovery.begin(home, before, { kind: 'rollback', backup: 'B', runtime, next: { version: '0.0.0', directory: '0.0.0' } });
  answers.restore = { ok: true, status: 'SWITCHED_BACK', next: '' };
  const { restore } = require('../lib/commands/backup');
  assert.equal(await restore({ ...ctx, flags: { switchBack: true } }), 0);
  assert.equal(calls.at(-1), 'restore --switch-back');
  assert.deepEqual(current(), before);
  recovery.begin(home, before, { kind: 'update', backup: 'B', runtime });
  await assert.rejects(recovery.recover(ctx), code('UPDATE_NOT_UNDONE'));
  assert.ok(current().pending);
});

test('no other command uses the databases before that', async () => {
  const { home, ctx, current } = installation();
  recovery.begin(home, current(), { kind: 'update', backup: 'B', runtime: { version: '0.0.1', directory: '0.0.1' } });
  const { withDatabase } = require('../lib/database');
  await assert.rejects(withDatabase(ctx, null, () => assert.fail('used')), code('UPDATE_NOT_FINISHED'));
});

// Another process that holds the lifecycle lock until it is killed.
function holder(home) {
  const lib = path.resolve(__dirname, '..', 'lib', 'lifecycle-lock.js');
  const script = `require(${JSON.stringify(lib)}).withLifecycle({ home: ${JSON.stringify(home)} }, 'update', () => { console.log('held'); return new Promise(() => setInterval(() => {}, 1000)); })`;
  const child = spawn(process.execPath, ['-e', script], { stdio: ['ignore', 'pipe', 'inherit'] });
  return new Promise((resolve) => { child.stdout.once('data', () => resolve(child)); });
}

test('one command at a time; a killed one holds nothing', { skip: !['win32', 'linux'].includes(process.platform) }, async () => {
  const { home, ctx } = installation();
  const child = await holder(home);
  await assert.rejects(withLifecycle(ctx, 'down', () => assert.fail('ran'), { waitMs: 400 }),
    (error) => code('PADOS_BUSY')(error) && error.message.includes('pados update'));
  child.kill('SIGKILL');
  assert.equal(await withLifecycle(ctx, 'down', () => 'ran', { waitMs: 10000 }), 'ran');
  assert.equal(await withLifecycle(ctx, 'up', () => withLifecycle(ctx, 'down', () => 'nested')), 'nested');
});

test('only the server that PADOS started can prove its instance', async () => {
  const instance = 'secret-instance-id';
  const server = http.createServer((request, response) => {
    const challenge = new URL(request.url, 'http://x').searchParams.get('challenge');
    response.end(JSON.stringify({ status: 'ok', proof: crypto.createHmac('sha256', instance).update(challenge || '').digest('hex') }));
  });
  await new Promise((resolve) => { server.listen(0, '127.0.0.1', resolve); });
  const endpoint = `http://127.0.0.1:${server.address().port}`;
  assert.equal(await isInstance({ endpoint, instance_id: instance, proves: true }), true);
  assert.equal(await isInstance({ endpoint, instance_id: 'another', proves: true }), false);
  server.close();
});

test('the first setup takes no folder with files of somebody', () => {
  const { claimHome } = require('../lib/home');
  const home = tempDir();
  fs.writeFileSync(path.join(home, 'mine.txt'), 'x');
  assert.throws(() => claimHome(home), code('HOME_NOT_EMPTY'));
  assert.deepEqual(fs.readdirSync(home), ['mine.txt']);
  claimHome(path.join(home, 'new'));
  fs.mkdirSync(path.join(home, 'only-models', 'models'), { recursive: true }); // the default place of local models
  claimHome(path.join(home, 'only-models'));
  assert.ok(fs.existsSync(path.join(home, 'new', 'pados-home.json')));
});
