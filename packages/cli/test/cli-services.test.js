'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');
const test = require('node:test');
const { spawn } = require('node:child_process');
const { parseArgs } = require('../lib/args');
const { PadosError, formatFailure } = require('../lib/errors');
const services = require('../lib/services');
const { tempDir, runCli } = require('./helpers');

test('argument parser handles values, booleans and rejects unknown options', () => {
  const parsed = parseArgs(['--storage', 'STANDARD', '--json', '--db-port=5433', 'extra'], { booleans: [], values: ['storage', 'db-port'] });
  assert.deepEqual(parsed.flags, { storage: 'STANDARD', json: true, dbPort: '5433' });
  assert.deepEqual(parsed.positionals, ['extra']);
  assert.throws(() => parseArgs(['--nope']), (e) => e.code === 'USAGE');
  assert.throws(() => parseArgs(['--storage'], { values: ['storage'] }), (e) => e.code === 'USAGE');
});

test('failure messages are plain by default and detailed only in debug', () => {
  const error = new PadosError('DATABASE_UNREACHABLE', { details: { lane: 'operational' } });
  const plain = formatFailure(error, { headline: 'PADOS could not start.' });
  assert.equal(plain, 'PADOS could not start.\nCause: PostgreSQL is not reachable.\nSuggested action: pados doctor\nCode: DATABASE_UNREACHABLE');
  assert.match(formatFailure(error, { debug: true }), /Details: [\s\S]*operational[\s\S]*at /);
  const unknown = formatFailure(new TypeError('boom'), {});
  assert.doesNotMatch(unknown, /boom|at /);
});

test('up on an uninitialized home fails with guidance and no stack trace', () => {
  const result = runCli(['up'], { PADOS_HOME: path.join(tempDir(), 'home') });
  assert.equal(result.status, 1);
  assert.match(result.stderr, /^PADOS could not start\.\nCause: PADOS has not been initialized/);
  assert.match(result.stderr, /Suggested action: pados init/);
  assert.doesNotMatch(result.stderr, /\n\s+at /);
  const debug = runCli(['up', '--debug'], { PADOS_HOME: path.join(tempDir(), 'home') });
  assert.match(debug.stderr, /\n\s+at /);
});

test('doctor without an installed runtime reports BLOCKED as JSON', () => {
  const result = runCli(['doctor', '--json'], { PADOS_HOME: path.join(tempDir(), 'home') });
  assert.equal(result.status, 1);
  const report = JSON.parse(result.stdout);
  assert.equal(report.status, 'BLOCKED');
  assert.equal(report.areas[0].code, 'RUNTIME_NOT_INSTALLED');
});

test('init without the platform runtime package explains how to fix it', () => {
  const home = path.join(tempDir(), 'home');
  const result = runCli(['init', '--non-interactive', '--json'], { PADOS_HOME: home, PADOS_RUNTIME_PACKAGE_DIR: path.join(tempDir(), 'missing') });
  assert.equal(result.status, 1);
  const body = JSON.parse(result.stdout);
  assert.equal(body.code, 'RUNTIME_PACKAGE_INVALID');
  assert.equal(fs.existsSync(path.join(home, 'config', 'pados.env')), false, 'nothing is written before the runtime is resolved');
});

test('init refuses a password on the command line', () => {
  const result = runCli(['init', '--db-password', 'x', '--non-interactive'], { PADOS_HOME: path.join(tempDir(), 'home') });
  assert.equal(result.status, 1);
  assert.match(result.stderr, /Credentials are never written to PADOS configuration/);
});

test('commands of Core run in the installed runtime, keep their arguments and exit code, and refuse before init', () => {
  const { CORE_GROUPS } = require('../lib/commands/core');
  const cli = fs.readFileSync(path.join(__dirname, '..', '..', '..', 'src', 'pados', 'install', 'cli.py'), 'utf8');
  const python = /CORE_GROUPS = \(([^)]*)\)/.exec(cli)[1].match(/"[a-z-]+"/g).map((item) => item.slice(1, -1));
  assert.deepEqual([...CORE_GROUPS].sort(), python.sort());
  // What the guides of an installation tell a person to type is a command of this program.
  const guides = path.join(__dirname, '..', '..', '..', 'docs', 'install');
  const own = ['init', 'doctor', 'up', 'down', 'status', 'update', 'backup', 'restore', 'storage', 'version', 'uninstall'];
  for (const name of fs.readdirSync(guides).filter((file) => file.endsWith('.md'))) {
    const named = [...fs.readFileSync(path.join(guides, name), 'utf8').matchAll(/(?:^|`)pados ([a-z][a-z-]*)/gm)].map((item) => item[1]);
    assert.deepEqual(named.filter((item) => !own.includes(item) && !CORE_GROUPS.includes(item)), [], name);
  }
  // The operating guide is for a checkout too, where `serve` starts PADOS; an installation has `up`.
  const guide = fs.readFileSync(path.join(guides, '..', 'product', 'OPERATING_GUIDE_zh-TW.md'), 'utf8');
  const told = [...guide.matchAll(/\bpados ([a-z][a-z-]*)/g)].map((item) => item[1]).filter((item) => item !== 'serve');
  assert.deepEqual([...new Set(told)].filter((item) => !own.includes(item) && !CORE_GROUPS.includes(item)), [], 'operating guide');
  const { stdout } = runCli(['--help']);
  for (const group of CORE_GROUPS) assert.match(stdout, new RegExp(`\\b${group}\\b`), group);
  const home = path.join(tempDir(), 'home');
  const early = runCli(['device', 'list'], { PADOS_HOME: home });
  assert.equal(early.status, 1);
  assert.match(early.stderr, /has not been initialized/);
  // Node stands in for Python: it does not know -X and fails, so a preloaded script answers instead.
  const app = tempDir();
  const record = path.join(app, 'record.js');
  fs.writeFileSync(record, 'process.stdout.write(JSON.stringify({ args: process.execArgv.concat(process.argv.slice(1)), cwd: process.cwd() })); process.exit(7);');
  const script = path.join(app, process.platform === 'win32' ? 'python.cmd' : 'python');
  if (process.platform === 'win32') return; // a .cmd cannot be spawned without a shell; the acceptance test covers Windows
  fs.writeFileSync(script, `#!/bin/sh\nexec "${process.execPath}" "${record}" "$@"\n`, { mode: 0o755 });
  const result = runCli(['model', 'authorize', 'm-1', '--project', 'p 1', '--help'],
    { PADOS_HOME: home, PADOS_CLI_DEV_PYTHON: script, PADOS_CLI_DEV_APP: app });
  assert.equal(result.status, 7, result.stderr);
  const seen = JSON.parse(result.stdout);
  assert.deepEqual(seen.args.slice(-9), ['pados.install', 'core', '--home', home, 'model', 'authorize', 'm-1', '--project', 'p 1', '--help'].slice(-9));
  assert.equal(seen.cwd, process.cwd());
});

test('after the guided AI setup PADOS restarts only when Core says that the person agreed', async () => {
  const { RESTART, restart } = require('../lib/commands/ai');
  const setup = fs.readFileSync(path.join(__dirname, '..', '..', '..', 'src', 'pados', 'cli', 'ai_setup', 'cli.py'), 'utf8');
  assert.equal(RESTART, Number(/^RESTART = (\d+)/m.exec(setup)[1]));
  assert.match(setup, /CAN_RESTART = "PADOS_CLI_CAN_RESTART"/);
  assert.match(fs.readFileSync(path.join(__dirname, '..', 'lib', 'commands', 'ai.js'), 'utf8'), /PADOS_CLI_CAN_RESTART: '1'/);
  const done = [];
  const steps = { running: () => true, down: async () => { done.push('down'); return 0; }, up: async () => { done.push('up'); return 0; } };
  assert.equal(await restart({}, steps), 0);
  assert.deepEqual(done, ['down', 'up']);
  await assert.rejects(restart({}, { ...steps, down: async () => { throw new PadosError('PADOS_BUSY'); } }), /./);
  assert.deepEqual(done, ['down', 'up'], 'a refused stop starts nothing');
  await assert.rejects(restart({}, { ...steps, up: async () => { throw new PadosError('PORT_IN_USE'); } }), (error) => {
    assert.equal(error.code, 'PORT_IN_USE');
    assert.match(error.message, /PADOS is stopped and did not start again.*PADOS 已停止/s);
    assert.match(error.action, /Start menu.*pados up.*開始功能表/s);
    return true;
  });
  const early = runCli(['ai', 'setup'], { PADOS_HOME: path.join(tempDir(), 'home') });
  assert.equal(early.status, 1);
  assert.match(early.stderr, /has not been initialized/);
});

test('the guided AI setup does not start a PADOS that was not running', async () => {
  const { restart, startEnv } = require('../lib/commands/ai');
  const home = path.join(tempDir(), 'home');
  assert.deepEqual(startEnv({ home }), {}, 'then Core does not offer a restart');
  const done = [];
  const step = (name) => async () => { done.push(name); return 0; };
  assert.equal(await restart({ home }, { running: () => false, down: step('down'), up: step('up'), say: (text) => done.push(text) }), 0);
  assert.equal(done.length, 1);
  assert.match(done[0], /was not running.*沒有在執行/s);
});

test('an installed runtime never works in its program directory', () => {
  const { workingDirectory } = require('../lib/runtime');
  const home = path.join(tempDir(), 'home');
  const folder = workingDirectory({ dev: false, appDir: path.join(home, 'runtime', '1', 'app') }, home);
  assert.equal(folder, path.join(home, 'data'));
  assert.ok(fs.statSync(folder).isDirectory());
});

test('uninstall refuses while owner files of an earlier version lie in the program directory', () => {
  const home = path.join(tempDir(), 'home');
  const mine = path.join(home, 'runtime', '0.1.0', 'app', 'runtime', 'local', 'providers.json');
  fs.mkdirSync(path.dirname(mine), { recursive: true });
  fs.writeFileSync(mine, '{}');
  const result = runCli(['uninstall', '--apply'], { PADOS_HOME: home });
  assert.equal(result.status, 1);
  assert.match(result.stderr, /OWNER_FILES_IN_RUNTIME/);
  assert.ok(fs.existsSync(mine));
});

test('unknown commands', () => {
  const unknown = runCli(['frobnicate']);
  assert.equal(unknown.status, 2);
  assert.match(unknown.stderr, /Unknown command "frobnicate"/);
});

test('reserved PADOS_HOME is refused', { skip: process.platform !== 'win32' }, () => {
  const result = runCli(['status'], { PADOS_HOME: 'c:\\pados' });
  assert.equal(result.status, 1);
  assert.match(result.stderr, /reserved location/);
});

test('uninstall is a dry run by default and keeps data', () => {
  const home = path.join(tempDir(), 'home');
  for (const sub of ['runtime/0.1.0', 'data', 'config', 'cache']) fs.mkdirSync(path.join(home, sub), { recursive: true });
  const dry = JSON.parse(runCli(['uninstall', '--json'], { PADOS_HOME: home }).stdout);
  assert.equal(dry.applied, false);
  assert.ok(fs.existsSync(path.join(home, 'runtime')));
  const applied = JSON.parse(runCli(['uninstall', '--apply', '--json'], { PADOS_HOME: home }).stdout);
  assert.equal(applied.applied, true);
  assert.ok(!fs.existsSync(path.join(home, 'runtime')) && !fs.existsSync(path.join(home, 'cache')));
  assert.ok(fs.existsSync(path.join(home, 'data')) && fs.existsSync(path.join(home, 'config')));
  const plan = JSON.parse(runCli(['uninstall', '--all-data', '--apply', '--json'], { PADOS_HOME: home }).stdout);
  assert.equal(plan.mode, 'ALL_DATA_PLAN_ONLY');
  assert.equal(plan.applied, false);
  assert.ok(fs.existsSync(path.join(home, 'data')));
});

test('ownership check requires the instance id and the PADOS module on the command line', () => {
  const state = { pid: 4242, instance_id: 'abc-123' };
  assert.equal(services.isOwned(state, () => 'python -m pados.install serve --instance-id abc-123'), true);
  assert.equal(services.isOwned(state, () => 'python -m pados.install serve --instance-id other'), false);
  assert.equal(services.isOwned(state, () => 'notepad.exe abc-123'), false);
  assert.equal(services.isOwned(state, () => null), false);
});

test('port probe detects a listener', async () => {
  const server = net.createServer();
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address();
  assert.equal(await services.portIsFree('127.0.0.1', port), false);
  await new Promise((resolve) => server.close(resolve));
  assert.equal(await services.portIsFree('127.0.0.1', port), true);
});

function sleeper(marker) {
  return spawn(process.execPath, ['-e', 'setInterval(() => {}, 1000)', 'pados.install', marker], { stdio: 'ignore' });
}

test('down stops only a process it can identify, and never a foreign pid', async () => {
  const home = path.join(tempDir(), 'home');
  const foreign = sleeper('someone-else');
  services.writeState(home, { pid: foreign.pid, instance_id: 'not-this-one', endpoint: 'http://127.0.0.1:1' });
  await assert.rejects(services.stopApi(home), (e) => e.code === 'NOT_OWNED');
  assert.equal(services.isAlive(foreign.pid), true, 'foreign process untouched');
  assert.equal(services.readState(home), null, 'stale record cleared');
  foreign.kill();

  const owned = sleeper('instance-xyz');
  await services.sleep(300);
  services.writeState(home, { pid: owned.pid, instance_id: 'instance-xyz', endpoint: 'http://127.0.0.1:1' });
  const result = await services.stopApi(home);
  assert.equal(result.stopped, true);
  assert.equal(services.isAlive(owned.pid), false);
  await assert.rejects(services.stopApi(home), (e) => e.code === 'NOT_RUNNING');
});

test('on Windows, down asks the server to drain through the stop file before any forced kill (UX-2)', async () => {
  const dir = tempDir();
  const stopFile = path.join(dir, 'state', 'api.stop');
  // Stands in for `pados.install serve`: exits on its own when the stop file names its instance id.
  const watcher = spawn(process.execPath, ['-e', `
    const fs = require('node:fs');
    setInterval(() => {
      try { if (fs.readFileSync(${JSON.stringify(stopFile)}, 'utf8').trim() === 'instance-graceful') process.exit(0); }
      catch { /* not yet */ }
    }, 50);`], { stdio: 'ignore' });
  await services.sleep(300);
  const result = await services.stopProcess(watcher.pid, { platform: 'win32', stopFile, instanceId: 'instance-graceful',
    gracefulMs: 5000 });
  assert.deepEqual(result, { stopped: true, forced: false });
  assert.equal(fs.existsSync(stopFile), false, 'the stop request is removed after use');
});
