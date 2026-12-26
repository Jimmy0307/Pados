'use strict';
// Installed runtimes live in PADOS_HOME/runtime/<version>/ (copied and verified from the platform package so
// that npm upgrades never remove the version in use and the previous version stays available for rollback).
// runtime/current.json names the active version. The CLI only launches the PADOS Python runtime; it never
// interprets PADOS state itself.

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { PadosError } = require('./errors');
const { copyTree, removeTree } = require('./files');
const { layout } = require('./home');
const { CLI_ROOT, resolveRuntimePackage } = require('./platform');
const { bringIn, inUse, isHeld, takeBack } = require('./exchange');
const { replaceFile } = require('./replace');
const { damagedFile, sound } = require('./runtime-check');

const MANIFEST_RELATIVE = 'app/runtime-manifest.json';

function listFiles(root) {
  const files = [];
  const walk = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) walk(full);
      else if (entry.isFile()) files.push(path.relative(root, full).split(path.sep).join('/'));
      else throw new PadosError('RUNTIME_PACKAGE_INVALID', { cause: `Unexpected non-regular file: ${entry.name}` });
    }
  };
  walk(root);
  return files.filter((name) => name !== MANIFEST_RELATIVE && name !== '.installed').sort();
}

// Digest over (path, size, sha256) of every runtime file; the build records it in runtime-manifest.json.
function treeDigest(root) {
  const index = crypto.createHash('sha256');
  let bytes = 0;
  const files = listFiles(root);
  for (const name of files) {
    const data = fs.readFileSync(path.join(root, ...name.split('/')));
    bytes += data.length;
    index.update(`${name}\0${data.length}\0${crypto.createHash('sha256').update(data).digest('hex')}\n`);
  }
  return { count: files.length, bytes, digest: index.digest('hex') };
}

function readCurrent(home) {
  try {
    return JSON.parse(fs.readFileSync(layout(home).current, 'utf8'));
  } catch {
    return null;
  }
}

function writeCurrent(home, record) {
  const target = layout(home).current;
  const temporary = `${target}.tmp`;
  const file = fs.openSync(temporary, 'w');
  try {
    fs.writeFileSync(file, `${JSON.stringify(record, null, 2)}\n`);
    fs.fsyncSync(file); // an update relies on it after a power failure
  } finally {
    fs.closeSync(file);
  }
  replaceFile(temporary, target);
  return record;
}

function versionDir(home, version) {
  if (!/^[0-9A-Za-z.+-]{1,64}$/.test(version)) throw new PadosError('RUNTIME_PACKAGE_INVALID');
  return path.join(layout(home).runtime, version);
}

function readManifest(runtimeDir) {
  return JSON.parse(fs.readFileSync(path.join(runtimeDir, ...MANIFEST_RELATIVE.split('/')), 'utf8'));
}

function isInstalled(home, version, expectedDigest) {
  const dir = versionDir(home, version);
  try {
    const manifest = readManifest(dir);
    return fs.existsSync(path.join(dir, '.installed')) && manifest.files.digest === expectedDigest;
  } catch {
    return false;
  }
}

// The directory that current.json names. Records of earlier versions have none: there it is the version.
function directoryOf(current) {
  return current.directory || current.version;
}

// Another build with the version of the one in use gets its own directory, so the way back stays open.
function directoryFor(home, current, { version, manifest }) {
  const taken = current && directoryOf(current) === version && !isInstalled(home, version, manifest.files.digest);
  return taken ? `${version.slice(0, 40)}+${manifest.files.digest.slice(0, 12)}` : version;
}

// Copy runtimePackage.runtimeDir into PADOS_HOME/runtime/<directory>, verifying the manifest digest of the copy.
// `repair`: the copy that is there is known to be damaged.
function installRuntime(home, runtimePackage, directory = runtimePackage.version, { repair = false } = {}) {
  const { manifest } = runtimePackage;
  const finalDir = versionDir(home, directory);
  if (!repair && isInstalled(home, directory, manifest.files.digest)) return { dir: finalDir, installed: false };
  refuseLongPaths(finalDir, runtimePackage.runtimeDir);
  const staging = `${finalDir}.partial-${process.pid}`;
  removeHalfCopies(finalDir);
  const actual = copyAndCompare(runtimePackage.runtimeDir, staging, finalDir);
  if (actual.digest !== manifest.files.digest || actual.count !== manifest.files.count) {
    removeTree(staging);
    throw new PadosError('RUNTIME_PACKAGE_INVALID', {
      cause: 'The runtime package contents do not match its manifest.',
      details: { expected: manifest.files.digest, actual, file: (damagedFile(staging, manifest) || {}).file },
    });
  }
  if (process.platform !== 'win32') fs.chmodSync(path.join(staging, ...manifest.python_executable.split('/')), 0o755);
  fs.writeFileSync(path.join(staging, '.installed'), `${new Date().toISOString()}\n`);
  if (!bringIn(staging, finalDir, (dir) => isWhole(dir, manifest.files.digest))) discard(staging);
  sound.add(finalDir);
  return { dir: finalDir, installed: true };
}

// Whoever reads a file without sharing it with anybody stops both steps.
function copyAndCompare(from, staging, finalDir) {
  try {
    removeTree(staging);
    copyTree(from, staging);
    return treeDigest(staging);
  } catch (error) {
    throw isHeld(error) ? inUse(finalDir) : error;
  }
}

// The unfinished copy of this very command.
function discard(staging) {
  try {
    removeTree(staging);
  } catch { /* held by another program: the next start tries it again, and `pados doctor` names it */ }
}

// Complete, of the build with this digest, and not damaged since.
function isWhole(dir, expectedDigest) {
  const manifest = readManifestOrNull(dir);
  return Boolean(manifest && manifest.files) && (!expectedDigest || manifest.files.digest === expectedDigest)
    && fs.existsSync(path.join(dir, '.installed')) && damagedFile(dir, manifest) === null;
}

// What a killed copy left. It has another name and no mark, so it is never used; but it is as large as the program.
function removeHalfCopies(finalDir) {
  const start = `${path.basename(finalDir)}.partial-`;
  const folder = path.dirname(finalDir);
  if (!fs.existsSync(folder)) return;
  for (const name of fs.readdirSync(folder).filter((item) => item.startsWith(start))) {
    const pid = Number(name.slice(start.length));
    if (!Number.isInteger(pid) || pid <= 0 || isRunning(pid)) continue;
    try {
      removeTree(path.join(folder, name));
    } catch { /* held by another program: `pados doctor` names it */ }
  }
}

function isRunning(pid) {
  try {
    process.kill(pid, 0); // asks only
    return true;
  } catch (error) {
    return error.code !== 'ESRCH';
  }
}

// Windows starts no program and loads no library with a longer path. Said before anything is copied.
const WINDOWS_MAX_PATH = 259;
function refuseLongPaths(finalDir, runtimeDir, platform = process.platform) {
  if (platform !== 'win32') return;
  const longest = Math.max(...listFiles(runtimeDir).map((name) => name.length));
  const over = `${finalDir}.partial-${process.pid}\\`.length + longest - WINDOWS_MAX_PATH;
  if (over > 0) throw new PadosError('HOME_PATH_TOO_LONG', { details: { characters_too_many: over } });
}

// No Python starts from a copy with a missing or changed file: Windows would answer a damaged library with an error, and the
// person with nothing to do about it. When this command line brings the very same version, the copy is made again.
function ensureSound(dir) {
  if (sound.has(dir)) return;
  // PADOS was ended, or could not go back, while it exchanged the copy (exchange.js).
  if (!fs.existsSync(dir) && !bringBack(dir)) return;
  const damage = !fs.existsSync(dir) ? { file: path.basename(dir), reason: 'the folder is missing' } : damagedFile(dir, readManifestOrNull(dir));
  if (!damage) {
    sound.add(dir);
    return;
  }
  const refusal = new PadosError('RUNTIME_DAMAGED', {
    cause: `A program file of the installed PADOS is damaged: ${damage.file} (${damage.reason}). Your data is not affected.`,
    details: { ...damage, dir } });
  const runtimePackage = sameVersion(dir);
  if (!runtimePackage) throw refusal;
  try {
    installRuntime(path.dirname(path.dirname(dir)), runtimePackage, path.basename(dir), { repair: true });
  } catch (error) {
    if (error instanceof PadosError) throw error;
    throw refusal; // the disk is full
  }
  process.stderr.write(`PADOS repaired its program files (${damage.file}: ${damage.reason}).\n`);
}

// FALSE: there is neither an earlier copy nor a package that a new one could be made from. A known package decides which build it is.
function bringBack(dir) {
  const runtimePackage = sameVersion(dir);
  if (!runtimePackage) return takeBack(dir, (copy) => isWhole(copy), { anyCopy: true });
  takeBack(dir, (copy) => isWhole(copy, runtimePackage.manifest.files.digest));
  return true;
}

function readManifestOrNull(dir) {
  try {
    return readManifest(dir);
  } catch {
    return null;
  }
}

function sameVersion(dir) {
  let runtimePackage;
  try {
    runtimePackage = resolveRuntimePackage();
  } catch {
    return null;
  }
  const { version, manifest } = runtimePackage;
  const installed = readManifestOrNull(dir);
  const same = installed && installed.files ? installed.files.digest === manifest.files.digest
    : [version, `${version.slice(0, 40)}+${manifest.files.digest.slice(0, 12)}`].includes(path.basename(dir));
  return same ? runtimePackage : null;
}

function verifyInstalled(runtimeDir) {
  const manifest = readManifest(runtimeDir);
  const actual = treeDigest(runtimeDir);
  if (actual.digest !== manifest.files.digest) {
    throw new PadosError('RUNTIME_VERIFY_FAILED', { details: { expected: manifest.files.digest, actual: actual.digest } });
  }
  return manifest;
}

// The active runtime: developer override (PADOS_CLI_DEV_PYTHON + PADOS_CLI_DEV_APP) or runtime/current.json.
function activeRuntime(home, env = process.env) {
  if (env.PADOS_CLI_DEV_PYTHON && env.PADOS_CLI_DEV_APP) {
    return { version: 'dev', python: env.PADOS_CLI_DEV_PYTHON, appDir: env.PADOS_CLI_DEV_APP, dev: true };
  }
  const current = readCurrent(home);
  if (!current || !current.version) throw new PadosError('RUNTIME_NOT_INSTALLED');
  return runtimeAt(versionDir(home, directoryOf(current)), current.version);
}

function runtimeAt(dir, version) {
  let manifest;
  ensureSound(dir);
  try {
    manifest = readManifest(dir);
  } catch {
    throw new PadosError('RUNTIME_NOT_INSTALLED', { details: { dir } });
  }
  return {
    version, dir, manifest, dev: false,
    python: path.join(dir, ...manifest.python_executable.split('/')),
    appDir: path.join(dir, 'app'),
  };
}

function childEnv(home, env = process.env) {
  const result = { ...env, PADOS_HOME: home, PYTHONNOUSERSITE: '1', PYTHONUTF8: '1', PYTHONDONTWRITEBYTECODE: '1' };
  // The PostgreSQL that the installer puts beside this command line; without one PADOS uses the owner's server.
  const bundled = path.join(CLI_ROOT, '..', 'postgres');
  if (fs.existsSync(path.join(bundled, 'component.json'))) result.PADOS_POSTGRES_DIR = bundled;
  delete result.PYTHONPATH;
  delete result.PYTHONHOME;
  delete result.PYTHONSTARTUP;
  return result;
}

// Not the program directory: a relative path must never put the owner's files where an update or uninstall removes them.
function workingDirectory(runtime, home) {
  if (runtime.dev) return runtime.appDir;
  const data = layout(home).data;
  fs.mkdirSync(data, { recursive: true });
  return data;
}

function pythonArgs(runtime, args) {
  // -I (isolated) and -B (never write bytecode: the installed runtime stays byte-identical to its manifest).
  return runtime.dev ? ['-X', 'utf8', '-m', 'pados.install', ...args] : ['-I', '-B', '-X', 'utf8', '-m', 'pados.install', ...args];
}

// Run `python -m pados.install <args> --home <home>` and parse its JSON output.
// `terminal`: the runtime asks its questions (a passphrase) at this terminal itself; `keyFd` is one more descriptor it reads.
function runPython(runtime, home, args, { timeoutMs = 300000, env = process.env, terminal = false, keyFd = null, cwd } = {}) {
  const runEnv = childEnv(home, env);
  if (runtime.dev && env.PADOS_CLI_DEV_PYTHONPATH) runEnv.PYTHONPATH = env.PADOS_CLI_DEV_PYTHONPATH;
  const result = spawnSync(runtime.python, pythonArgs(runtime, [...args, '--home', home]), {
    cwd: cwd || workingDirectory(runtime, home), env: runEnv, encoding: 'utf8', timeout: timeoutMs, windowsHide: !terminal, maxBuffer: 64 * 1024 * 1024,
    stdio: terminal ? terminalStdio(keyFd) : 'pipe',
  });
  if (result.error && result.error.code === 'ETIMEDOUT') {
    throw new PadosError('RUNTIME_COMMAND_FAILED', { cause: `The PADOS runtime gave no answer in ${Math.round(timeoutMs / 1000)} seconds and was ended.` });
  }
  if (result.error) {
    throw new PadosError('RUNTIME_COMMAND_FAILED', { cause: 'The PADOS runtime could not be started.', details: { error: String(result.error.message) } });
  }
  let json = null;
  try {
    json = JSON.parse(result.stdout);
  } catch {
    throw new PadosError('RUNTIME_COMMAND_FAILED', { details: { exit: result.status, stderr: tail(result.stderr) } });
  }
  return { status: result.status, json, stderr: result.stderr };
}

function terminalStdio(keyFd) {
  const stdio = ['inherit', 'pipe', 'inherit'];
  if (keyFd !== null && keyFd > 2) {
    while (stdio.length < keyFd) stdio.push('ignore');
    stdio.push(keyFd);
  }
  return stdio;
}

function tail(text, lines = 20) {
  return String(text || '').split(/\r?\n/).slice(-lines).join('\n');
}

module.exports = {
  MANIFEST_RELATIVE, listFiles, treeDigest, readCurrent, writeCurrent, versionDir, directoryOf, directoryFor, readManifest, readManifestOrNull, installRuntime,
  refuseLongPaths, verifyInstalled, activeRuntime, runtimeAt, childEnv, pythonArgs, workingDirectory, runPython, terminalStdio, tail,
};
