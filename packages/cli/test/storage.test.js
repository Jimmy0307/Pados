'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { storageArguments, text } = require('../lib/commands/storage');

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

test('a copy that others may read is not called private', () => {
  const moved = { status: 'MOVED', to: 'E:/cold/monday' };
  assert.equal(text(moved), 'Moved to E:/cold/monday.');
  assert.match(text({ ...moved, others_may_read: true }), /others? .*may be able to read[^]*--encrypt[^]*未加密/);
});

test('the preview says that others may read the copy, before the command that moves it', () => {
  const plan = { name: 'monday', from: 'a', to: 'b', files: [], bytes: 0, plan_hash: HASH, others_may_read: false };
  assert.doesNotMatch(text(plan), /may be able to read/);
  assert.match(text({ ...plan, others_may_read: true }), /may be able to read[^]*未加密[^]*move-backup "monday" --confirm/);
});
