'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { copyTree } = require('../lib/files');
const { damagedFile } = require('../lib/runtime-check');
const { installRuntime, refuseLongPaths, runtimeAt } = require('../lib/runtime');
const { makeRuntime, temporary } = require('./helpers');

const DAMAGES = {
  cut: (file) => fs.truncateSync(file, 3),
  empty: (file) => fs.truncateSync(file, 0),
  'one byte': (file) => { const data = fs.readFileSync(file); data[1] ^= 1; fs.writeFileSync(file, data); },
  missing: (file) => fs.unlinkSync(file),
};

for (const [name, damage] of Object.entries(DAMAGES)) {
  test(`a file that is damaged (${name}) is named`, (t) => {
    const { runtimeDir, manifest } = makeRuntime(temporary(t));
    assert.equal(damagedFile(runtimeDir, manifest), null);
    damage(path.join(runtimeDir, 'python', 'python312.dll'));
    assert.equal(damagedFile(runtimeDir, manifest).file, 'python/python312.dll');
  });
}

test('a library that is not of PADOS is damage; another file is not', (t) => {
  const { runtimeDir, manifest } = makeRuntime(temporary(t));
  fs.writeFileSync(path.join(runtimeDir, 'python', 'my notes.txt'), 'x');
  assert.equal(damagedFile(runtimeDir, manifest), null);
  fs.writeFileSync(path.join(runtimeDir, 'python', 'Version.DLL'), 'x');
  assert.equal(damagedFile(runtimeDir, manifest).file, 'python/Version.DLL');
});

test('a list that was changed, or cannot be read, is damage too', (t) => {
  const { runtimeDir, manifest } = makeRuntime(temporary(t));
  const changed = structuredClone(manifest);
  changed.files.each['python/python.exe'][1] = '0'.repeat(64);
  assert.equal(damagedFile(runtimeDir, changed).file, 'app/runtime-manifest.json');
  assert.equal(damagedFile(runtimeDir, null).file, 'app/runtime-manifest.json');
});

test('a manifest of an earlier version names no files and is not judged', (t) => {
  const { runtimeDir, manifest } = makeRuntime(temporary(t), { each: false });
  assert.equal(damagedFile(runtimeDir, manifest), null);
});

test('no runtime is handed out from a damaged copy that cannot be repaired', (t) => {
  const home = temporary(t);
  const { dir } = installRuntime(home, makeRuntime(home));
  const other = path.join(home, 'runtime', '9.9.8');
  copyTree(dir, other);
  fs.truncateSync(path.join(other, 'python', 'python312.dll'), 5);
  assert.throws(() => runtimeAt(other, '9.9.8'), (error) => error.code === 'RUNTIME_DAMAGED' && error.message.includes('python/python312.dll'));
});

test('a repair makes the copy again and keeps the damaged one aside', (t) => {
  const home = temporary(t);
  const runtimePackage = makeRuntime(home);
  const { dir } = installRuntime(home, runtimePackage);
  fs.truncateSync(path.join(dir, 'python', 'python312.dll'), 5);
  assert.equal(installRuntime(home, runtimePackage, '9.9.9', { repair: true }).installed, true);
  assert.equal(damagedFile(dir, runtimePackage.manifest), null);
  assert.ok(fs.readdirSync(path.join(home, 'runtime')).some((name) => name.startsWith('9.9.9.replaced-')));
});

test('a data folder with too long a path is refused before anything is copied', (t) => {
  const { runtimeDir } = makeRuntime(temporary(t));
  const longest = 'app/runtime-manifest.json'.length - 2; // app/src/pados/config.py has 23 characters
  const room = 259 - `.partial-${process.pid}\\`.length - longest;
  refuseLongPaths('x'.repeat(room), runtimeDir, 'win32');
  assert.throws(() => refuseLongPaths('x'.repeat(room + 1), runtimeDir, 'win32'), { code: 'HOME_PATH_TOO_LONG' });
  refuseLongPaths('x'.repeat(4000), runtimeDir, 'linux');
});

test('a link in the folders of Python is damage: a program behind it would be loaded', (t) => {
  const { runtimeDir, manifest } = makeRuntime(temporary(t));
  const outside = temporary(t);
  fs.writeFileSync(path.join(outside, 'evil.py'), '');
  fs.symlinkSync(outside, path.join(runtimeDir, 'python', 'link'), 'junction');
  assert.equal(damagedFile(runtimeDir, manifest).file, 'python/link');
  fs.unlinkSync(path.join(runtimeDir, 'python', 'link'));
  fs.symlinkSync(outside, path.join(runtimeDir, 'app', 'of the owner'), 'junction');
  assert.equal(damagedFile(runtimeDir, manifest), null);
});
