'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { storageArguments } = require('../lib/commands/storage');

const HASH = 'a'.repeat(64);

test('a cleanup without the values of a preview only previews', () => {
  assert.deepEqual(storageArguments(['cleanup'], {}), ['storage', 'cleanup']);
  assert.deepEqual(storageArguments(['cleanup'], { confirm: HASH, at: 't' }), ['storage', 'cleanup', '--confirm', HASH, '--at', 't']);
  assert.throws(() => storageArguments(['cleanup'], { confirm: HASH }), (error) => error.code === 'USAGE');
});

test('a move names one backup', () => {
  assert.deepEqual(storageArguments(['move-backup', 'b1'], { confirm: HASH }), ['storage', 'move-backup', '--name', 'b1', '--confirm', HASH]);
  for (const words of [[], ['move-backup'], ['move-backup', 'a', 'b'], ['delete']]) {
    assert.throws(() => storageArguments(words, {}), (error) => error.code === 'USAGE');
  }
});
