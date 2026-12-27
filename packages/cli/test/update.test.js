'use strict';
// pados update without Python: the runtime directories are real, what the runtime answers comes from a list.

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test, beforeEach } = require('node:test');
const { fakeRuntimePackage, tempDir } = require('./helpers');
const runtimeModule = require('../lib/runtime');
const services = require('../lib/services');
const { PadosError } = require('../lib/errors');
const { cliPackage, platformKey, runtimePackageFor } = require('../lib/platform');

const VERSION = cliPackage().version;
const PLATFORM = platformKey();
let calls;
let answers;

// Before update.js is loaded: it takes these functions once.
runtimeModule.runPython = (runtime, home, args) => {
  if (args[0] === 'private-folders') return { status: 0, json: { ok: true } }; // before everything: test/private-folders.test.js
  const name = args.slice(0, 2).join(' ');
  calls.push(name);
  const list = answers[name] || answers[args[0]];
  if (list[0] instanceof Error) throw list[0];
  return { json: list.length > 1 ? list.shift() : list[0] };
};
const said = [];
require('../lib/output').write = (text) => { said.push(text); };
const lifecycle = require('../lib/commands/lifecycle'); // it loads what takes runPython once
lifecycle.startChecked = async () => {
  calls.push('start');
  if (answers.start) throw answers.start;
};
services.portIsFree = async () => true;
services.stopApi = async () => undefined;
const update = require('../lib/commands/update');

const CURRENT = { ok: true, status: 'CURRENT', lanes: [] };
const PENDING = { ok: true, status: 'UPGRADE_AVAILABLE', lanes: [{ lane: 'operational', database: 'pados_app', state: 'UPGRADE_AVAILABLE', revisions: ['a'], target_revision: 'b' }] };

beforeEach(() => {
  calls = [];
  answers = { 'migrate --check': [CURRENT], migrate: [CURRENT], 'update-data save': [{ ok: true, path: 'BACKUP' }],
    'backup --verify': [{ ok: true, status: 'VERIFIED' }], 'update-data check': [{ ok: true, status: 'SAME_DATABASES' }], 'update-data undo': [{ ok: true, kept_aside: { operational: 'pados_app_later' } }] };
});

// An installation of `installed`, and a package of this CLI's version with other files.
function installation(installed) {
  const root = tempDir();
  const home = path.join(root, 'home');
  for (const name of ['config', 'runtime', 'state']) fs.mkdirSync(path.join(home, name), { recursive: true });
  fs.writeFileSync(path.join(home, 'config', 'pados.env'), 'PADOS_API_PORT=8088\n');
  const { name } = runtimePackageFor();
  const old = fakeRuntimePackage(path.join(root, 'old'), { name, version: installed, platform: PLATFORM });
  const offered = fakeRuntimePackage(path.join(root, 'new'), { name, version: VERSION, platform: PLATFORM });
  runtimeModule.installRuntime(home, { ...old, version: installed });
  runtimeModule.writeCurrent(home, { version: installed, previous: null });
  const run = (flags = {}) => update.run({ home, flags, json: true, interactive: false, env: { PADOS_RUNTIME_PACKAGE_DIR: offered.dir } });
  return { home, old, offered, run, current: () => runtimeModule.readCurrent(home) };
}

const code = (expected) => (error) => { assert.equal(error.code, expected); return true; };

test('another build with the same version is installed beside the old one, not called up to date', async () => {
  const { run, current, home, offered } = installation(VERSION);
  assert.equal(await run(), 0);
  const record = current();
  assert.equal(record.version, VERSION);
  assert.notEqual(record.directory, VERSION);
  assert.equal(record.previous, VERSION);
  assert.equal(runtimeModule.readManifest(path.join(home, 'runtime', record.directory)).files.digest, offered.manifest.files.digest);
  calls = [];
  assert.equal(await run(), 0);
  assert.deepEqual(calls, []); // now the same content: nothing to do
});

test('an older package is refused', async () => {
  const { run, current } = installation('9.0.0');
  await assert.rejects(run(), code('DOWNGRADE_REFUSED'));
  assert.equal(current().version, '9.0.0');
});

test('a migration comes after the backup, and the first start decides', async () => {
  const { run, current } = installation('0.0.1');
  answers['migrate --check'] = [PENDING];
  await assert.rejects(run(), code('MIGRATION_CONSENT_REQUIRED'));
  assert.equal(calls.includes('update-data save'), false);
  calls = [];
  assert.equal(await run({ migrate: true }), 0);
  assert.deepEqual(calls, ['migrate --check', 'update-data save', 'migrate', 'start']);
  assert.equal(current().backup, 'BACKUP');
});

test('without a backup nothing is migrated', async () => {
  const { run, current } = installation('0.0.1');
  answers['migrate --check'] = [PENDING];
  answers['update-data save'] = [{ ok: false, code: 'PG_TOOL_FAILED' }];
  await assert.rejects(run({ migrate: true }), code('UPDATE_BACKUP_FAILED'));
  assert.equal(calls.includes('migrate'), false);
  assert.equal(current().version, '0.0.1');
});

test('a failed migration and a failed start take the databases back and keep the old version', async () => {
  for (const wrong of [{ migrate: [{ status: 'FAILED' }] }, { start: new PadosError('START_FAILED') }]) {
    const { run, current, offered } = installation('0.0.1');
    answers = { ...answers, start: undefined, migrate: [CURRENT], 'migrate --check': [PENDING], ...wrong };
    calls = [];
    await assert.rejects(run({ migrate: true }), code('UPDATE_ROLLED_BACK'));
    assert.equal(calls.at(-1), 'update-data undo');
    assert.equal(current().version, '0.0.1');
    assert.deepEqual(current().refused, [offered.manifest.files.digest]);
  }
});

test('a way back that fails says so and names the backup', async () => {
  const { run } = installation('0.0.1');
  answers = { ...answers, 'migrate --check': [PENDING], migrate: [{ status: 'FAILED' }], 'update-data undo': [{ ok: false, code: 'X' }] };
  await assert.rejects(run({ migrate: true }), (error) => code('UPDATE_NOT_UNDONE')(error) && error.message.includes('BACKUP'));
});

test('rollback with the backup needs a clear yes, then takes the databases back too', async () => {
  const { run, current } = installation('0.0.1');
  answers['migrate --check'] = [PENDING];
  await run({ migrate: true });
  answers['migrate --check'] = [CURRENT];
  calls = [];
  await assert.rejects(run({ rollback: true, withBackup: true }), code('CONSENT_REQUIRED'));
  assert.deepEqual(calls, []);
  assert.equal(await run({ rollback: true, withBackup: true, yes: true }), 0);
  assert.deepEqual(calls.slice(0, 3), ['backup --verify', 'update-data check', 'update-data undo']);
  assert.equal(current().version, '0.0.1');
  assert.equal(current().refused.length, 1); // the launcher does not put the refused version back
});

test('a rollback whose backup is gone or damaged is refused before anything is written down', async () => {
  const { run, current } = installation('0.0.1');
  answers['migrate --check'] = [PENDING];
  await run({ migrate: true });
  const before = current();
  answers['backup --verify'] = [{ ok: false, code: 'BACKUP_MANIFEST_INVALID' }];
  calls = [];
  await assert.rejects(run({ rollback: true, withBackup: true, yes: true }),
    (error) => code('ROLLBACK_BACKUP_NOT_USABLE')(error) && error.message.includes('BACKUP'));
  assert.deepEqual([calls, current()], [['backup --verify'], before]);
});

test('a rollback while a restored copy is in use is refused before anything is written down', async () => {
  const { run, current } = installation('0.0.1');
  answers['migrate --check'] = [PENDING];
  await run({ migrate: true });
  const before = current();
  answers['update-data check'] = [{ ok: false, code: 'BACKUP_OF_OTHER_DATABASES' }];
  calls = [];
  await assert.rejects(run({ rollback: true, withBackup: true, yes: true }), (error) => code('ROLLBACK_OTHER_DATABASES')(error)
    && /Nothing was changed[^]*沒有變更/.test(error.message) && error.action.includes('pados restore --switch-back'));
  assert.deepEqual([calls, current()], [['backup --verify', 'update-data check'], before]);
});

test('a check of the databases that gives no answer refuses the rollback, but a version that does not know the check goes on', async () => {
  const { run, current } = installation('0.0.1');
  answers['migrate --check'] = [PENDING];
  await run({ migrate: true });
  const before = current();
  answers['migrate --check'] = [CURRENT];
  answers['update-data check'] = [new PadosError('RUNTIME_COMMAND_FAILED', { details: { exit: 1, stderr: '' } })];
  await assert.rejects(run({ rollback: true, withBackup: true, yes: true }), code('ROLLBACK_BACKUP_NOT_USABLE'));
  assert.deepEqual(current(), before);
  answers['update-data check'] = [new PadosError('RUNTIME_COMMAND_FAILED', { details: { exit: 2, stderr: "invalid choice: 'check'" } })];
  assert.equal(await run({ rollback: true, withBackup: true, yes: true }), 0);
  assert.equal(current().version, '0.0.1');
});

// What `run` printed.
async function printed(run) {
  said.length = 0;
  await run();
  return said.join('\n');
}

test('a port that is taken during the trial start says nothing about the new version', async () => {
  const { run, current, home, offered } = installation('0.0.1');
  answers = { ...answers, 'migrate --check': [PENDING], start: new PadosError('PORT_IN_USE') };
  const result = JSON.parse(await printed(() => run({ migrate: true })));
  assert.deepEqual([result.status, result.trial], ['UPDATED', 'NOT_TRIED_PORT_IN_USE']);
  assert.equal(calls.includes('update-data undo'), false);
  assert.equal(current().version, VERSION);
  assert.deepEqual([current().refused, current().pending], [[], undefined]);
  // The same while only the databases of the current version are migrated, and in words.
  const text = await printed(() => update.run({ home, flags: { migrate: true }, json: false, interactive: false,
    env: { PADOS_RUNTIME_PACKAGE_DIR: offered.dir } }));
  assert.match(text, /were migrated/);
  assert.match(text, /not started for a test, because another program uses port 8088/);
  assert.equal(calls.includes('update-data undo'), false);
});
