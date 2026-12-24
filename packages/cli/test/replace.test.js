'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const { tempDir } = require('./helpers');
const { replaceFile } = require('../lib/replace');
const { readCurrent, writeCurrent } = require('../lib/runtime');

function refuse(t, times, code) {
  const real = fs.renameSync;
  let left = times;
  t.mock.method(fs, 'renameSync', (from, to) => {
    if (left > 0) { left -= 1; throw Object.assign(new Error(code), { code }); }
    return real(from, to);
  });
}

test('a file that another program holds for a moment does not stop an update', { skip: process.platform !== 'win32' }, (t) => {
  const home = tempDir();
  fs.mkdirSync(path.join(home, 'runtime'));
  writeCurrent(home, { version: '1' });
  refuse(t, 3, 'EPERM');
  writeCurrent(home, { version: '2' });
  assert.equal(readCurrent(home).version, '2');
});

test('a refusal that lasts, another error and other systems are passed on at once or after the last try', (t) => {
  const home = tempDir();
  fs.writeFileSync(path.join(home, 'a'), 'new');
  fs.writeFileSync(path.join(home, 'b'), 'old');
  refuse(t, 1000, 'EPERM');
  assert.throws(() => replaceFile(path.join(home, 'a'), path.join(home, 'b'), 'win32'), { code: 'EPERM' });
  assert.throws(() => replaceFile(path.join(home, 'a'), path.join(home, 'b'), 'linux'), { code: 'EPERM' });
  assert.equal(fs.renameSync.mock.callCount(), 11);
  assert.equal(fs.readFileSync(path.join(home, 'b'), 'utf8'), 'old');
});
