'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const { fakeRuntimePackage, tempDir } = require('./helpers');
const { checkPlace, withInstallation } = require('../lib/installation');
const { resolveRuntimePackage } = require('../lib/platform');
const { compareVersions } = require('../lib/version-order');
const { databaseCode } = require('../lib/database-codes');
const { isManaged } = require('../lib/database');
const { assertUnreleased } = require('../../scripts/pack');

test('the installer names another PADOS_HOME; the environment still comes first', () => {
  const file = path.join(tempDir(), 'install.txt');
  assert.deepEqual(withInstallation({ A: '1' }, file), { A: '1' });
  fs.writeFileSync(file, '\uFEFFversion=1\r\nhome=C:\\資料 夾\\PADOS\r\n', 'utf16le');
  assert.equal(withInstallation({}, file).PADOS_HOME, 'C:\\資料 夾\\PADOS');
  assert.equal(withInstallation({ PADOS_HOME: 'D:\\x' }, file).PADOS_HOME, 'D:\\x');
  fs.writeFileSync(file, '\uFEFFversion=1\r\n', 'utf16le');
  assert.deepEqual(withInstallation({}, file), {});
});

test('the portable folder uses its own data folder when there is one; an installed program never does', () => {
  const root = tempDir();
  const [file, data] = ['install.txt', 'PADOS-Data'].map((name) => path.join(root, name));
  fs.mkdirSync(data);
  assert.deepEqual(withInstallation({}, file), {}, 'a checkout or an npm package has no PADOS.exe');
  fs.writeFileSync(path.join(root, 'PADOS.exe'), '');
  assert.equal(withInstallation({}, file).PADOS_HOME, data);
  assert.equal(withInstallation({ PADOS_HOME: 'D:\\x' }, file).PADOS_HOME, 'D:\\x');
  fs.writeFileSync(file, '\uFEFFversion=1\r\n', 'utf16le');
  assert.deepEqual(withInstallation({}, file), {});
  fs.rmSync(file);
  fs.rmdirSync(data);
  fs.writeFileSync(data, 'a file');
  assert.deepEqual(withInstallation({}, file), {});
});

test('the runtime package beside the CLI is used, and an override of a developer comes first', () => {
  const root = tempDir();
  const pkg = fakeRuntimePackage(root);
  const options = { cliVersion: pkg.version, platform: 'linux', arch: 'x64', beside: pkg.dir, searchFrom: [tempDir()] };
  assert.equal(resolveRuntimePackage({ ...options, env: {} }).dir, pkg.dir);
  const other = fakeRuntimePackage(tempDir());
  assert.equal(resolveRuntimePackage({ ...options, env: { PADOS_RUNTIME_PACKAGE_DIR: other.dir } }).dir, other.dir);
});

test('versions are ordered as SemVer orders them', () => {
  const ordered = ['0.1.0-alpha.1', '0.1.0-alpha.2', '0.1.0-alpha.10', '0.1.0-beta.1', '0.1.0-rc.1', '0.1.0', '0.1.1', '0.10.0', '1.0.0'];
  for (let i = 1; i < ordered.length; i += 1) {
    assert.ok(compareVersions(ordered[i - 1], ordered[i]) < 0, ordered[i]);
    assert.ok(compareVersions(ordered[i], ordered[i - 1]) > 0, ordered[i]);
  }
  assert.equal(compareVersions('1.0.0', '1.0.0'), 0);
});

test('a version that was given out cannot be built again, and this one was not given out', () => {
  assert.throws(() => assertUnreleased('0.1.0-alpha.1'), /VERSION_ALREADY_RELEASED/);
  const current = require('../package.json');
  assert.equal(assertUnreleased(current.version), current.version);
  for (const name of Object.keys(current.optionalDependencies)) assert.equal(current.optionalDependencies[name], current.version);
  const python = fs.readFileSync(path.resolve(__dirname, '../../../src/pados/versions.py'), 'utf8').match(/PRODUCT_VERSION = "([^"]+)"/)[1];
  assert.equal(current.version, python.replace(/a(\d+)$/, '-alpha.$1').replace(/b(\d+)$/, '-beta.$1').replace(/rc(\d+)$/, '-rc.$1'));
});

test('an installation without its own database is left to its owner', () => {
  const home = tempDir();
  assert.equal(isManaged(home), false);
  fs.mkdirSync(path.join(home, 'config'));
  fs.writeFileSync(path.join(home, 'config', 'pados.env'), 'PADOS_DB_MANAGED=true\n');
  assert.equal(isManaged(home), true);
  assert.equal(typeof databaseCode, 'function');
});

test('data beside the program is used only after the program folder said that this place knows it', () => {
  const root = tempDir();
  const home = path.join(root, 'PADOS-Data');
  fs.mkdirSync(home);
  const pkg = fakeRuntimePackage(path.join(root, 'made'), { name: '@pados-ai/runtime-win32-x64', platform: 'win32-x64', version: require('../package.json').version });
  const calls = [];
  const answers = (answer) => (program, args, options) => { calls.push({ program, args, options }); return { stdout: JSON.stringify(answer) }; };
  const env = { PADOS_RUNTIME_PACKAGE_DIR: pkg.dir };
  checkPlace(home, env, { run: answers({ ok: false }) });
  assert.equal(calls.length, 0, 'no portable program is there');
  fs.writeFileSync(path.join(root, 'PADOS.exe'), '');
  if (process.platform !== 'win32') return; // the package of the helper is one for this platform and version
  const look = (answer, more) => checkPlace(home, env, { run: answers(answer), ...more });
  assert.throws(() => look({ ok: false, code: 'DATA_FROM_ANOTHER_PLACE' }), (error) => error.code === 'DATA_FROM_ANOTHER_PLACE'
    && /PADOS\.exe/.test(error.action) && /請開啟/.test(error.action));
  assert.throws(() => look({ ok: false, code: 'DATA_ON_NETWORK_FOLDER', message: 'x' }), (error) => /DATA_ON_NETWORK_FOLDER/.test(error.message));
  assert.throws(() => checkPlace(home, env, { run: () => ({ stdout: 'broken' }) }), (error) => error.code === 'DATA_FOLDER_NOT_USABLE');
  look({ ok: true, place: 'KNOWN' }, { claim: true });
  for (const { program, args, options } of calls) {
    assert.ok(program.startsWith(pkg.dir) && options.cwd.startsWith(pkg.dir), 'nothing of the data folder runs, and it is not the current folder');
    assert.ok(args.includes('-I'));
  }
  assert.ok(calls.at(-1).args.includes('--claim'));
  assert.deepEqual(fs.readdirSync(home), []);
});
