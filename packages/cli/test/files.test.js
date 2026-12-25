'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { spawn, spawnSync } = require('node:child_process');
const { copyTree, removeTree } = require('../lib/files');
const { layout } = require('../lib/home');
const { installRuntime, runtimeAt, treeDigest } = require('../lib/runtime');
const { tempDir, fakeRuntimePackage } = require('./helpers');

const NAMES = ['王 小明', 'Jörg é', 'plain name'];
const LIB = path.resolve(__dirname, '..', 'lib');

// Some versions of Node end the whole process here, so the work is done in another one.
function inAnotherProcess(script, ...args) {
  return spawnSync(process.execPath, ['-e', script, ...args], { encoding: 'utf8', timeout: 60000, cwd: LIB });
}

const INSTALL = `
  const { installRuntime } = require('./runtime');
  const [home, runtimeDir, manifest, version] = process.argv.slice(1);
  process.stdout.write(JSON.stringify(installRuntime(home, { runtimeDir, manifest: JSON.parse(manifest), version })));`;

for (const name of NAMES) {
  test(`a runtime is installed, repaired and removed below "${name}"`, (t) => {
    const root = path.join(tempDir(), name);
    t.after(() => removeTree(root));
    const home = path.join(root, name === NAMES[2] ? 'PADOS home' : 'PADOS 資料');
    fs.mkdirSync(layout(home).runtime, { recursive: true });
    const pkg = fakeRuntimePackage(root); // the npm package can lie below the same name
    const made = inAnotherProcess(INSTALL, home, pkg.runtimeDir, JSON.stringify(pkg.manifest), pkg.version);
    assert.equal(made.status, 0, `ended with ${made.status} ${made.stderr}`);
    const { dir, installed } = JSON.parse(made.stdout);
    assert.equal(installed, true);
    assert.equal(treeDigest(dir).digest, pkg.manifest.files.digest);
    const removed = inAnotherProcess("require('./files').removeTree(process.argv[1])", dir);
    assert.equal(removed.status, 0, removed.stderr);
    assert.equal(fs.existsSync(dir), false);
  });
}

test('a copy has the same files, folders and rights of files, and refuses a place that is taken', (t) => {
  const root = tempDir();
  t.after(() => removeTree(root));
  const from = path.join(root, 'from');
  fs.mkdirSync(path.join(from, 'empty'), { recursive: true });
  fs.mkdirSync(path.join(from, 'a', 'b'), { recursive: true });
  fs.writeFileSync(path.join(from, 'a', 'b', 'run'), 'program', { mode: 0o755 });
  fs.writeFileSync(path.join(from, 'a', 'text'), '', { mode: 0o600 });
  const to = path.join(root, 'new', 'to');
  copyTree(from, to);
  assert.equal(treeDigest(to).digest, treeDigest(from).digest);
  assert.equal(fs.statSync(path.join(to, 'empty')).isDirectory(), true);
  if (process.platform !== 'win32') {
    for (const name of ['a/b/run', 'a/text']) assert.equal(fs.statSync(path.join(to, name)).mode, fs.statSync(path.join(from, name)).mode, name);
  }
  assert.throws(() => copyTree(from, to), { code: 'EEXIST' });
});

test('a link is copied as a link, and never followed when a tree is removed', (t) => {
  const root = tempDir();
  t.after(() => removeTree(root));
  const from = path.join(root, 'from');
  const kept = path.join(root, 'kept');
  for (const folder of [from, kept]) fs.mkdirSync(folder);
  fs.writeFileSync(path.join(kept, 'mine.txt'), 'x');
  fs.symlinkSync(kept, path.join(from, 'link'), 'junction');
  if (process.platform !== 'win32') fs.symlinkSync('../kept', path.join(from, 'relative'));
  const to = path.join(root, 'to');
  copyTree(from, to);
  for (const name of fs.readdirSync(from)) {
    assert.equal(fs.lstatSync(path.join(to, name)).isSymbolicLink(), true);
    assert.equal(fs.realpathSync(path.join(to, name)), fs.realpathSync(kept));
  }
  removeTree(to);
  removeTree(path.join(from, 'link')); // a link itself
  assert.equal(fs.existsSync(to), false);
  assert.deepEqual(fs.readdirSync(kept), ['mine.txt']);
});

test('removing takes read-only files and what is not there, and reports what stays', (t) => {
  const root = tempDir();
  t.after(() => removeTree(root));
  const tree = path.join(root, 'tree');
  fs.mkdirSync(path.join(tree, 'a'), { recursive: true });
  fs.writeFileSync(path.join(tree, 'a', 'read-only'), 'x');
  fs.chmodSync(path.join(tree, 'a', 'read-only'), 0o444);
  removeTree(tree);
  removeTree(tree);
  assert.equal(fs.existsSync(tree), false);
  fs.mkdirSync(tree);
  const real = fs.rmdirSync;
  fs.rmdirSync = () => { throw Object.assign(new Error('busy'), { code: 'EBUSY' }); };
  try {
    assert.throws(() => removeTree(tree), { code: 'EBUSY' });
  } finally {
    fs.rmdirSync = real;
  }
});

test('a copy that was killed is never taken for an installation, and the next one removes it', async (t) => {
  const root = path.join(tempDir(), NAMES[0]);
  t.after(() => removeTree(root));
  const home = path.join(root, 'home');
  const { runtime } = layout(home);
  fs.mkdirSync(runtime, { recursive: true });
  const pkg = fakeRuntimePackage(root);
  const child = spawn(process.execPath, ['-e', `
    const fs = require('node:fs'); const real = fs.copyFileSync; let done = 0;
    fs.copyFileSync = (...args) => { if (done++) { process.stdout.write('half'); Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 60000); } return real(...args); };
    ${INSTALL}`, home, pkg.runtimeDir, JSON.stringify(pkg.manifest), pkg.version], { cwd: LIB, stdio: ['ignore', 'pipe', 'inherit'] });
  await new Promise((resolve) => { child.stdout.once('data', resolve); });
  const waiting = fs.readdirSync(runtime);
  assert.deepEqual(waiting, [`${pkg.version}.partial-${child.pid}`]);
  assert.throws(() => runtimeAt(path.join(runtime, pkg.version), pkg.version), { code: 'RUNTIME_NOT_INSTALLED' });
  // While its process works, another one leaves it alone.
  assert.equal(installRuntime(home, pkg, '0.0.9').installed, true);
  assert.equal(installRuntime(home, pkg).installed, true);
  assert.ok(fs.existsSync(path.join(runtime, waiting[0])));
  child.kill('SIGKILL');
  await new Promise((resolve) => { child.once('exit', resolve); });
  removeTree(path.join(runtime, pkg.version));
  assert.equal(installRuntime(home, pkg).installed, true);
  assert.deepEqual(fs.readdirSync(runtime).sort(), ['0.0.9', pkg.version].sort());
  assert.equal(treeDigest(path.join(runtime, pkg.version)).digest, pkg.manifest.files.digest);
});

test('no code calls the functions of Node that end the process at such a name', () => {
  const root = path.resolve(__dirname, '..', '..');
  const files = ['cli/bin', 'cli/lib', 'cli/lib/commands', 'scripts'].flatMap((folder) => fs.readdirSync(path.join(root, folder))
    .filter((name) => name.endsWith('.js')).map((name) => path.join(root, folder, name)));
  assert.ok(files.length > 20);
  const found = files.filter((file) => /\.(?:cp|cpSync|rm|rmSync)\(|fs\/promises/.test(fs.readFileSync(file, 'utf8')));
  assert.deepEqual(found, []);
});
