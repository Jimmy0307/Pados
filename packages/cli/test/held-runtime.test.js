'use strict';
// Another program has a file of the runtime copy open (a virus scanner, the telemetry service of Windows): then Windows refuses to
// rename its folder, whatever that program shares. The copy is made again after a wait, or everything stays as it was.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { spawn, spawnSync } = require('node:child_process');
const { once } = require('node:events');
const { test } = require('node:test');
const { PadosError, answerFor } = require('../lib/errors');
const { copyTree } = require('../lib/files');
const { makeRuntime, temporary } = require('./helpers');
const { installRuntime, readManifest, runtimeAt } = require('../lib/runtime');
const { damagedFile, sound } = require('../lib/runtime-check');
const { cliPackage, runtimePackageFor } = require('../lib/platform');

const windows = { skip: process.platform !== 'win32' };

// Renames for which `held(from, to)` is true are refused `times` times. Nobody waits for real.
function hold(t, held, times = Infinity) {
  const real = fs.renameSync;
  let left = times;
  let waited = 0;
  t.mock.method(Atomics, 'wait', (_array, _index, _value, milliseconds) => { waited += milliseconds; return 'timed-out'; });
  t.mock.method(fs, 'renameSync', (from, to) => {
    if (left > 0 && held(String(from), String(to))) {
      left -= 1;
      throw Object.assign(new Error('EPERM'), { code: 'EPERM' });
    }
    return real(from, to);
  });
  return () => waited;
}

function damagedCopy(t) {
  const home = temporary(t);
  const runtimePackage = makeRuntime(home);
  const { dir } = installRuntime(home, runtimePackage);
  fs.truncateSync(path.join(dir, 'python', 'python312.dll'), 5);
  sound.delete(dir);
  return { home, runtimePackage, dir };
}

const repair = ({ home, runtimePackage }) => installRuntime(home, runtimePackage, '9.9.9', { repair: true });

test('a holder that stays for some seconds delays the repair and does not stop it', windows, (t) => {
  const copy = damagedCopy(t);
  const waited = hold(t, (from) => from === copy.dir, 20);
  repair(copy);
  assert.equal(damagedFile(copy.dir, copy.runtimePackage.manifest), null);
  assert.ok(waited() >= 5000, `it waited ${waited()} ms`);
});

test('for real: another program has the library open for three seconds, and shares everything', windows, async (t) => {
  const copy = damagedCopy(t);
  const code = "require('node:fs').openSync(process.argv[1]); console.log('open'); setTimeout(() => {}, 3000)";
  const holder = spawn(process.execPath, ['-e', code, path.join(copy.dir, 'python', 'python312.dll')]);
  const ended = once(holder, 'exit');
  await once(holder.stdout, 'data');
  const began = Date.now();
  repair(copy);
  assert.ok(Date.now() - began > 1500, `it took ${Date.now() - began} ms`);
  assert.equal(damagedFile(copy.dir, copy.runtimePackage.manifest), null);
  await ended;
});

test('a holder at the new copy that does not go: the earlier copy is back in its place, and the reason is said', windows, (t) => {
  const copy = damagedCopy(t);
  const waited = hold(t, (from) => from.includes('.partial-'));
  assert.throws(() => repair(copy), { code: 'RUNTIME_IN_USE' });
  assert.ok(waited() >= 25000 && waited() <= 35000, `it waited ${waited()} ms`);
  assert.equal(damagedFile(copy.dir, copy.runtimePackage.manifest).file, 'python/python312.dll');
  assert.deepEqual(fs.readdirSync(path.dirname(copy.dir)).filter((name) => name.includes('.replaced-')), []);
});

test('a holder at the earlier copy that does not go: nothing was moved, and the reason is said', windows, (t) => {
  const copy = damagedCopy(t);
  hold(t, (from) => from === copy.dir);
  assert.throws(() => repair(copy), { code: 'RUNTIME_IN_USE' });
  assert.ok(fs.existsSync(path.join(copy.dir, '.installed')));
});

test('an error that is no holder is passed on at once, with the earlier copy in its place', (t) => {
  const copy = damagedCopy(t);
  const real = fs.renameSync;
  t.mock.method(fs, 'renameSync', (from, to) => {
    if (String(from).includes('.partial-')) throw Object.assign(new Error('EIO'), { code: 'EIO' });
    return real(from, to);
  });
  assert.throws(() => repair(copy), { code: 'EIO' });
  assert.ok(fs.existsSync(path.join(copy.dir, '.installed')));
});

// As an installation has it: the command line brings the package of the same version.
function installed(t) {
  const home = temporary(t);
  const { version } = cliPackage();
  const runtimePackage = makeRuntime(home, { version });
  const name = runtimePackageFor(process.platform, process.arch).name;
  fs.writeFileSync(path.join(home, 'package', 'package.json'), JSON.stringify({ name, version }));
  const { dir } = installRuntime(home, runtimePackage);
  sound.delete(dir);
  const before = process.env.PADOS_RUNTIME_PACKAGE_DIR;
  process.env.PADOS_RUNTIME_PACKAGE_DIR = path.join(home, 'package');
  t.after(() => { if (before === undefined) delete process.env.PADOS_RUNTIME_PACKAGE_DIR; else process.env.PADOS_RUNTIME_PACKAGE_DIR = before; });
  return { home, runtimePackage, version, dir };
}

const quiet = (t) => t.mock.method(process.stderr, 'write', () => true);
const besides = (dir) => fs.readdirSync(path.dirname(dir)).filter((name) => name !== path.basename(dir));

test('PADOS was ended between the two steps: the next start makes the copy again from the package', (t) => {
  const { runtimePackage, version, dir } = installed(t);
  fs.truncateSync(path.join(dir, 'python', 'python312.dll'), 5);
  fs.renameSync(dir, `${dir}.replaced-1`);
  quiet(t);
  assert.equal(runtimeAt(dir, version).version, version);
  assert.equal(damagedFile(dir, runtimePackage.manifest), null);
});

test('the earlier copy is whole: the next start takes it back, and nothing is left beside it', (t) => {
  const { runtimePackage, version, dir } = installed(t);
  fs.renameSync(dir, `${dir}.replaced-1`);
  quiet(t);
  runtimeAt(dir, version);
  assert.equal(damagedFile(dir, runtimePackage.manifest), null);
  assert.deepEqual(besides(dir), []);
});

test('the newest earlier copy is damaged and an older one is whole: the whole one comes back', (t) => {
  const { version, dir } = installed(t);
  copyTree(dir, `${dir}.replaced-20`);
  fs.truncateSync(path.join(`${dir}.replaced-20`, 'python', 'python312.dll'), 5);
  fs.renameSync(dir, `${dir}.replaced-10`);
  quiet(t);
  runtimeAt(dir, version);
  assert.deepEqual(besides(dir), [`${path.basename(dir)}.replaced-20`]);
});

test('the package has another version by now: a whole earlier copy still comes back, a damaged one is named as damaged', (t) => {
  const { dir, version } = installed(t);
  process.env.PADOS_RUNTIME_PACKAGE_DIR = path.join(dir, 'nothing');
  fs.renameSync(dir, `${dir}.replaced-1`);
  quiet(t);
  assert.equal(runtimeAt(dir, version).version, version);
  sound.delete(dir);
  fs.truncateSync(path.join(dir, 'python', 'python312.dll'), 5);
  fs.renameSync(dir, `${dir}.replaced-2`);
  assert.throws(() => runtimeAt(dir, version), { code: 'RUNTIME_DAMAGED' });
});

test('the way back is refused, too: the error names the folder of the earlier copy, and the next start is whole', windows, (t) => {
  const { runtimePackage, version, dir } = installed(t);
  fs.truncateSync(path.join(dir, 'python', 'python312.dll'), 5);
  quiet(t);
  const waited = hold(t, (from) => from.includes('.partial-') || from.includes('.replaced-'));
  let said;
  assert.throws(() => runtimeAt(dir, version), (error) => { said = error; return error.code === 'RUNTIME_IN_USE'; });
  assert.ok(waited() <= 65000, `both waits together: ${waited()} ms`);
  const aside = besides(dir).find((name) => name.includes('.replaced-'));
  assert.ok(said.message.includes(aside), said.message);
  t.mock.restoreAll();
  quiet(t);
  runtimeAt(dir, version);
  assert.equal(damagedFile(dir, runtimePackage.manifest), null);
});

test('the second start after a refused repair is whole, and the unfinished copy of the first is gone', windows, (t) => {
  const { version, dir } = installed(t);
  fs.truncateSync(path.join(dir, 'python', 'python312.dll'), 5);
  quiet(t);
  hold(t, (from) => from.includes('.partial-'));
  assert.throws(() => runtimeAt(dir, version), { code: 'RUNTIME_IN_USE' });
  const [unfinished] = besides(dir);
  t.mock.restoreAll();
  quiet(t);
  const ended = spawnSync(process.execPath, ['-e', '']).pid; // the command that made it has ended by the next start
  fs.renameSync(path.join(path.dirname(dir), unfinished), `${dir}.partial-${ended}`);
  runtimeAt(dir, version);
  assert.deepEqual(besides(dir).filter((name) => name.includes('.partial-')), []);
});

test('the very first start: a holder that stays for some seconds delays it, one that does not go is named', windows, (t) => {
  const home = temporary(t);
  const runtimePackage = makeRuntime(home);
  const waited = hold(t, (from) => from.includes('.partial-'), 20);
  assert.equal(installRuntime(home, runtimePackage).installed, true);
  assert.ok(waited() >= 5000);
  t.mock.restoreAll();
  hold(t, (from) => from.includes('.partial-'));
  assert.throws(() => installRuntime(home, { ...runtimePackage, version: '9.9.10' }), { code: 'RUNTIME_IN_USE' });
});

test('an error that is not one of PADOS has an answer for the start program, too', () => {
  const answer = answerFor(Object.assign(new Error('EIO: i/o error, rename C:/private'), { code: 'EIO' }), false);
  assert.equal(answer.ok, false);
  assert.equal(answer.code, 'INTERNAL_ERROR');
  assert.match(answer.cause, /\(EIO\)$/);
  assert.ok(!JSON.stringify(answer).includes('private'), 'the message itself is only for --debug');
  assert.equal(answerFor(new PadosError('RUNTIME_IN_USE'), false).code, 'RUNTIME_IN_USE');
});

test('another command made the copy during the wait: it is used, and not moved away', windows, (t) => {
  const { home, runtimePackage, version, dir } = installed(t);
  fs.truncateSync(path.join(dir, 'python', 'python312.dll'), 5);
  const real = fs.renameSync;
  t.mock.method(Atomics, 'wait', () => 'timed-out');
  t.mock.method(fs, 'renameSync', (from, to) => {
    if (!String(from).includes('.partial-') || String(from).endsWith('.partial-other')) return real(from, to);
    if (!fs.existsSync(dir)) { // the other one is faster
      copyTree(runtimePackage.runtimeDir, `${dir}.partial-other`);
      fs.writeFileSync(path.join(`${dir}.partial-other`, '.installed'), 'by the other');
      real(`${dir}.partial-other`, dir);
    }
    throw Object.assign(new Error('EPERM'), { code: 'EPERM' });
  });
  installRuntime(home, runtimePackage, version, { repair: true });
  assert.equal(fs.readFileSync(path.join(dir, '.installed'), 'utf8'), 'by the other');
  assert.deepEqual(besides(dir).filter((name) => name.includes('.partial-')), [], 'the copy of this command is not needed any more');
});

test('another command finishes while this one waits: it stops waiting soon', windows, (t) => {
  const { home, runtimePackage, version, dir } = installed(t);
  fs.truncateSync(path.join(dir, 'python', 'python312.dll'), 5);
  const waited = hold(t, (from) => from === dir || from.includes('.partial-'));
  const waiting = Atomics.wait;
  t.mock.method(Atomics, 'wait', (...all) => {
    if (waited() === 5000) { // the other one was allowed to do it
      fs.writeFileSync(path.join(dir, '.installed'), 'by the other');
      fs.copyFileSync(path.join(runtimePackage.runtimeDir, 'python', 'python312.dll'), path.join(dir, 'python', 'python312.dll'));
    }
    return waiting(...all);
  });
  installRuntime(home, runtimePackage, version, { repair: true });
  assert.equal(fs.readFileSync(path.join(dir, '.installed'), 'utf8'), 'by the other');
  assert.ok(waited() < 10000, `it waited ${waited()} ms`);
  assert.deepEqual(besides(dir), []);
});

test('an earlier copy of another build with the same version does not come back when the package is known', windows, (t) => {
  const { home, version, dir } = installed(t);
  fs.renameSync(dir, `${dir}.replaced-1`);
  const { manifest } = makeRuntime(home, { version, library: 'a newer build' });
  quiet(t);
  runtimeAt(dir, version);
  assert.equal(readManifest(dir).files.digest, manifest.files.digest);
  assert.deepEqual(besides(dir), [`${version}.replaced-1`]);
});

test('a reader that shares nothing while the copy is made or compared is a file in use, not a full disk', windows, (t) => {
  for (const [name, wanted] of [['copyFileSync', 'python312.dll'], ['readFileSync', '.partial-']]) {
    const { version, dir } = installed(t);
    fs.truncateSync(path.join(dir, 'python', 'python312.dll'), 5);
    const real = fs[name];
    const mocked = t.mock.method(fs, name, (file, ...rest) => {
      if (String(file).includes(wanted) && !(name === 'readFileSync' && String(file).endsWith('.json'))) throw Object.assign(new Error('EBUSY'), { code: 'EBUSY' });
      return real(file, ...rest);
    });
    assert.throws(() => runtimeAt(dir, version), { code: 'RUNTIME_IN_USE' }, name);
    mocked.mock.restore();
    const full = t.mock.method(fs, 'copyFileSync', () => { throw Object.assign(new Error('ENOSPC'), { code: 'ENOSPC' }); });
    assert.throws(() => runtimeAt(dir, version), { code: 'RUNTIME_DAMAGED' }, 'a full disk');
    full.mock.restore();
  }
});

test('the reason also names missing rights, for then no further start helps', windows, (t) => {
  const copy = damagedCopy(t);
  hold(t, (from) => from === copy.dir);
  assert.throws(() => repair(copy), (error) => /may change the folder/.test(error.action) && error.message.includes(copy.dir)
    && !/that is enough/.test(error.action));
});

test('for real: three commands at the same moment repair one copy while another program holds it', windows, async (t) => {
  const { home, runtimePackage, version, dir } = installed(t);
  fs.truncateSync(path.join(dir, 'python', 'python312.dll'), 5);
  const holder = spawn(process.execPath, ['-e', "require('node:fs').openSync(process.argv[1]); console.log('open'); setTimeout(() => {}, 3000)", path.join(dir, 'python', 'python312.dll')]);
  await once(holder.stdout, 'data');
  const code = "const { runtimeAt } = require(process.argv[1]); runtimeAt(process.argv[2], process.argv[3]);";
  const starts = [1, 2, 3].map(() => {
    const start = spawn(process.execPath, ['-e', code, require.resolve('../lib/runtime'), dir, version]);
    let said = '';
    start.stderr.on('data', (data) => { said += data; });
    return once(start, 'close').then(([exit]) => ({ exit, said }));
  });
  for (const { exit, said } of await Promise.all(starts)) assert.equal(exit, 0, said);
  assert.equal(damagedFile(dir, runtimePackage.manifest), null);
  assert.ok(fs.existsSync(path.join(home, 'runtime', version, '.installed')));
});
