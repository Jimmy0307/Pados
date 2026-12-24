'use strict';
// What a command does before it uses the data folder. The runtime's answers come from a list; the way from the refusal to a
// start that works, with real folders, is in tests/install/test_closed_folders.py.

const assert = require('node:assert/strict');
const { test } = require('node:test');
const runtimeModule = require('../lib/runtime');
const { PadosError } = require('../lib/errors');

let answer;
runtimeModule.runPython = (runtime, home, args, options) => {
  assert.deepEqual([args, options.cwd], [['private-folders'], 'app'], 'not from the data folder: it can be a closed one');
  if (answer instanceof Error) throw answer;
  return answer;
};
const { openFolders } = require('../lib/private-folders');

const open = (platform = 'win32') => openFolders({ home: 'home', env: {} }, { appDir: 'app' }, platform);
const code = (expected) => (error) => { assert.equal(error.code, expected); return true; };

test('closed folders end the command, with their names', () => {
  answer = { status: 1, json: { ok: false, code: 'FOLDER_OF_ADMINISTRATORS', message: 'This account cannot open: C:\\\\x' } };
  assert.throws(() => open(), (error) => /cannot open: C:/.test(error.message) && code('FOLDER_OF_ADMINISTRATORS')(error));
  answer = { status: 0, json: { ok: true } };
  open();
});

test('any other failure ends it, too', () => {
  answer = { status: 1, json: { ok: false, code: 'INTERNAL_ERROR' } };
  assert.throws(() => open(), code('RUNTIME_COMMAND_FAILED'));
  answer = new PadosError('RUNTIME_COMMAND_FAILED', { details: { exit: 1, stderr: 'Traceback' } });
  assert.throws(() => open(), code('RUNTIME_COMMAND_FAILED'));
});

test('a runtime from before this command goes on, and other systems have no such folders', () => {
  answer = new PadosError('RUNTIME_COMMAND_FAILED', { details: { exit: 2, stderr: "error: argument command: invalid choice: 'private-folders' (choose from" } });
  open();
  answer = new Error('not asked');
  open('linux');
});
