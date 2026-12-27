'use strict';
// `pados uninstall --apply` removes what PADOS made and nothing else, whatever folder PADOS_HOME names.

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { makeRuntime, runCli, temporary } = require('./helpers');

const VERSION = '9.9.9';
const COPY = `python-${'0a'.repeat(12)}`;

function put(file, content = '') {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, content);
  return file;
}

// What src/pados/execution/contained_program.py makes.
function programCopy(folder, files = ['python.exe', 'Lib/json/__init__.py']) {
  for (const name of files) put(path.join(folder, name), name);
  put(path.join(folder, 'pados-copy.json'), JSON.stringify(Object.fromEntries(files.map((name) => [name, 'a'.repeat(64)]))));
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
  fs.mkdirSync(path.join(home, 'cache', 'undo-20261226010000', 'files'), { recursive: true }); // an earlier version made no mark, and left no file
  const undo = path.join(home, 'cache', 'undo-20261227010000');
  put(path.join(undo, 'pados-undo.json'), JSON.stringify({ schema: 'pados.install.undo-folder.v1', folder: 'undo-20261227010000', undo: 'a'.repeat(32) }));
  fs.mkdirSync(path.join(undo, 'files'));
  programCopy(path.join(home, 'cache', 'contained', COPY));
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

test('a folder of the cache is only ours with what PADOS writes into it', (t) => {
  const home = installation(temporary(t));
  const cache = path.join(home, 'cache');
  const mine = [put(path.join(cache, 'contained', 'customer-original.bin'), 'mine'), put(path.join(cache, 'contained', 'data-things', 'a.txt'), 'mine')];
  mine.push(put(path.join(cache, 'undo-20261227010101', 'notes.txt'), 'mine'));
  mine.push(put(path.join(cache, 'undo-20261227010102', 'pados-undo.json'), JSON.stringify({ schema: 'pados.install.undo-folder.v1', folder: 'undo-20261227010000' })));
  const other = path.join(cache, 'contained', `data-${'0b'.repeat(12)}`);
  programCopy(other); // and somebody put a file into it
  mine.push(put(path.join(other, 'Lib', 'my-notes.txt'), 'mine'));
  const half = path.join(cache, 'contained', `${COPY}.4000000.building`);
  mine.push(put(path.join(half, 'python.exe'), 'a copy that was killed has no list yet'));
  const plan = uninstall(home, '--apply');
  for (const file of mine) assert.ok(fs.existsSync(file), file);
  assert.deepEqual(plan.not_made_by_pados.sort(), [mine[0], path.dirname(mine[1]), path.dirname(mine[2]), path.dirname(mine[3]), other, half].sort());
  assert.ok(!fs.existsSync(path.join(cache, 'contained', COPY)));
  assert.ok(!fs.existsSync(path.join(cache, 'undo-20261227010000')) && !fs.existsSync(path.join(cache, 'undo-20261226010000')));
});

test('a folder that is named like something of JavaScript is no folder of PADOS', (t) => {
  for (const home of [path.join(temporary(t), 'project'), installation(temporary(t))]) {
    const mine = ['constructor', 'toString', '__proto__', 'hasOwnProperty'].map((name) => put(path.join(home, 'cache', name, 'source.txt'), 'mine'));
    const plan = uninstall(home, '--apply');
    for (const file of mine) assert.ok(fs.existsSync(file), file);
    assert.deepEqual(plan.not_made_by_pados.sort(), mine.map((file) => path.dirname(file)).sort());
  }
  for (const word of ['constructor', '__proto__']) {
    const answer = runCli([word]);
    assert.equal(answer.status, 2);
    assert.match(answer.stderr, /^PADOS could not complete the command\.\n[^]*Unknown command/);
  }
});

test('a note or a number of somebody else stays in an installation too', (t) => {
  const home = installation(temporary(t));
  const file = put(path.join(home, 'state', 'lifecycle.json'), '{"mine": true}');
  const copy = put(path.join(home, 'state', '.lifecycle.json.0123456789ab.tmp'), 'mine');
  assert.deepEqual(uninstall(home, '--apply').not_made_by_pados.sort(), [copy, file].sort());
  assert.equal(fs.readFileSync(file, 'utf8'), '{"mine": true}');
  assert.deepEqual(fs.readdirSync(path.join(home, 'state')).sort(), [path.basename(copy), 'lifecycle.json']);
});

test('an uninstall writes nothing into a folder that is not of PADOS', (t) => {
  const root = temporary(t);
  for (const [name, content] of [['lifecycle.json', '{"mine": true}'], ['lifecycle.json', '{"command": "build", "pid": 4, "mine": 1}'], ['lifecycle.id', 'my own number']]) {
    const home = path.join(root, `project-${content.length}`);
    const file = put(path.join(home, 'state', name), content);
    assert.deepEqual(uninstall(home, '--apply').not_made_by_pados, [file]);
    assert.equal(fs.readFileSync(file, 'utf8'), content);
    assert.deepEqual(fs.readdirSync(path.join(home, 'state')), [name]);
  }
});

test('the note of the command that runs is never written over a file or through a link of somebody else', (t) => {
  const root = temporary(t);
  const home = installation(root);
  const file = put(path.join(home, 'state', 'lifecycle.json'), '{"mine": true}');
  const { withLifecycle } = require('../lib/lifecycle-lock');
  return withLifecycle({ home }, 'up', () => assert.equal(fs.readFileSync(file, 'utf8'), '{"mine": true}')).then(async () => {
    fs.rmSync(file);
    const outside = put(path.join(root, 'outside.json'), 'mine');
    try {
      fs.symlinkSync(outside, file, 'file');
    } catch (error) {
      if (error.code === 'EPERM') return t.diagnostic('this Windows account may not make links to files');
      throw error;
    }
    await withLifecycle({ home }, 'up', () => undefined);
    return assert.equal(fs.readFileSync(outside, 'utf8'), 'mine');
  });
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
