'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { keyArguments, BACKUP_SPEC } = require('../lib/commands/backup');
const { terminalStdio } = require('../lib/runtime');
const { parseArgs } = require('../lib/args');

test('there is no option that takes a passphrase or recovery key itself', () => {
  for (const name of ['passphrase', 'recovery-key=ABCD', 'password']) {
    assert.throws(() => parseArgs([`--${name}`, 'x'], BACKUP_SPEC), (error) => error.code === 'USAGE');
  }
});

test('only the places of a key are handed to the runtime', () => {
  const { flags } = parseArgs(['--to', 'b.padosbackup', '--encrypt', '--recovery-key', '--passphrase-file', 'p.txt'], BACKUP_SPEC);
  assert.deepEqual(keyArguments(flags), ['--passphrase-file', path.resolve('p.txt'), '--encrypt', '--recovery-key']);
  assert.throws(() => keyArguments({ passphraseFd: 'x' }), (error) => error.code === 'USAGE');
});

test('the runtime shares the terminal and exactly the named descriptor', () => {
  assert.deepEqual(terminalStdio(null), ['inherit', 'pipe', 'inherit']);
  assert.deepEqual(terminalStdio(0), ['inherit', 'pipe', 'inherit']);
  assert.deepEqual(terminalStdio(4), ['inherit', 'pipe', 'inherit', 'ignore', 4]);
});
