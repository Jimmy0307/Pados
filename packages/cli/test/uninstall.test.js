'use strict';
// `pados uninstall --apply` removes what PADOS made and nothing else, whatever folder PADOS_HOME names.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { makeRuntime, runCli, temporary } = require('./helpers');

const VERSION = '9.9.9';

function put(file, content = '') {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, content);
  return file;
}

function uninstall(home, ...flags) {
  const result = runCli(['uninstall', ...flags, '--json'], { PADOS_HOME: home });
  assert.equal(result.status, 0, result.stderr);
  return JSON.parse(result.stdout);
}

// What an installation without the mark pados-home.json holds: every one that npm made.
function installation(root) {
  const home = path.join(root, 'home');
  const { runtimeDir } = makeRuntime(root, { version: VERSION });
  fs.cpSync(runtimeDir, path.join(home, 'runtime', VERSION), { recursive: true });
  put(path.join(home, 'config', 'pados.env'), 'PADOS_DB_NAME=pados\n');
  put(path.join(home, 'runtime', 'current.json'), JSON.stringify({ schema: 'pados.cli.runtime-current.v1', version: VERSION, history: [{ version: '1.0.0' }] }));
  put(path.join(home, 'runtime', '1.0.0', 'python', 'python.exe'), 'its manifest is lost');
  put(path.join(home, 'runtime', `${VERSION}.partial-4000000`, 'python', 'python.exe'));
  put(path.join(home, 'runtime', `${VERSION}.replaced-1798211562763-77`, 'python', 'python.exe'));
  for (const name of ['lifecycle.json', 'services.json', 'postgres.lock', 'setup-unfinished', '.new-place.json.0a1b2c3d4e5f.tmp', 'postgres-users/12-34']) put(path.join(home, 'state', name));
  put(path.join(home, 'cache', 'undo-20261227010000', 'x'));
  put(path.join(home, 'cache', 'contained', 'python-0a', 'python.exe'));
  put(path.join(home, 'data', 'mine.txt'), 'mine');
  return home;
}

test('uninstall leaves a folder alone that PADOS did not make', (t) => {
  const home = path.join(temporary(t), 'project');
  const mine = ['cache/only-copy.txt', 'runtime/engine/main.c', 'runtime/current.json', 'state/services.json', 'state/notes/day.txt', 'cache/undo-20261227010000/x']
    .map((name) => put(path.join(home, name), '{"mine": true}'));
  const plan = uninstall(home, '--apply');
  for (const file of mine) assert.equal(fs.existsSync(file) && fs.readFileSync(file, 'utf8'), '{"mine": true}', file);
  assert.deepEqual(plan.not_made_by_pados.length, 6);
  assert.deepEqual(fs.readdirSync(path.join(home, 'state')).sort(), ['notes', 'services.json'], 'its own lock files are gone');
});

test('an installation without the mark is removed whole, and its data stays', (t) => {
  const home = installation(temporary(t));
  const plan = uninstall(home, '--apply');
  assert.deepEqual(plan.not_made_by_pados, []);
  assert.deepEqual(fs.readdirSync(home).sort(), ['config', 'data']);
  assert.equal(fs.readFileSync(path.join(home, 'data', 'mine.txt'), 'utf8'), 'mine');
});

test('files of a person inside an installation are named and stay', (t) => {
  const home = installation(temporary(t));
  const mine = [put(path.join(home, 'cache', 'only-copy.txt'), 'x'), put(path.join(home, 'runtime', 'my-engine', 'main.c'), 'x'), put(path.join(home, 'state', 'paper.txt'), 'x')];
  assert.deepEqual(uninstall(home).not_made_by_pados.sort(), [...mine.slice(0, 1), path.dirname(mine[1]), mine[2]].sort());
  assert.ok(fs.existsSync(path.join(home, 'runtime', VERSION)), 'a dry run removes nothing');
  const said = runCli(['uninstall', '--apply'], { PADOS_HOME: home }).stdout;
  assert.match(said, /not made by PADOS[^]*不是 PADOS[^]*only-copy\.txt/i);
  for (const file of mine) assert.ok(fs.existsSync(file), file);
  assert.deepEqual(['cache', 'runtime', 'state'].map((name) => fs.readdirSync(path.join(home, name))), [['only-copy.txt'], ['my-engine'], ['paper.txt']]);
  assert.match(uninstall(home, '--all-data').all_data_steps.join('\n'), /look through/);
});

test('a linked folder is not followed', (t) => {
  const root = temporary(t);
  const home = installation(root);
  const outside = put(path.join(root, 'elsewhere', 'undo-20261227010000', 'x'), 'mine');
  fs.rmSync(path.join(home, 'cache'), { recursive: true });
  fs.symlinkSync(path.join(root, 'elsewhere'), path.join(home, 'cache'), 'junction');
  assert.deepEqual(uninstall(home, '--apply').not_made_by_pados, [path.join(home, 'cache')]);
  assert.equal(fs.readFileSync(outside, 'utf8'), 'mine');
});
