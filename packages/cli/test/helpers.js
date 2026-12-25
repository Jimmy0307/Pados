'use strict';

const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { removeTree } = require('../lib/files');
const { treeDigest } = require('../lib/runtime');

const BIN = path.resolve(__dirname, '..', 'bin', 'pados.js');

function tempDir(prefix = 'pados-cli-test-') {
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

// A minimal fake runtime package: package.json + runtime/{python stub, app/runtime-manifest.json}.
function fakeRuntimePackage(root, { name = '@pados-ai/runtime-linux-x64', version = '0.1.0-alpha.1', platform = 'linux-x64' } = {}) {
  const dir = path.join(root, 'node_modules', ...name.split('/'));
  const runtimeDir = path.join(dir, 'runtime');
  fs.mkdirSync(path.join(runtimeDir, 'python', 'bin'), { recursive: true });
  fs.mkdirSync(path.join(runtimeDir, 'app', 'src'), { recursive: true });
  fs.writeFileSync(path.join(runtimeDir, 'python', 'bin', 'python3.12'), '#!/bin/sh\n');
  fs.writeFileSync(path.join(runtimeDir, 'app', 'src', 'marker.txt'), crypto.randomBytes(16).toString('hex'));
  fs.writeFileSync(path.join(dir, 'package.json'), JSON.stringify({ name, version }));
  const manifest = {
    schema: 'pados.runtime-manifest.v1', platform, package_version: version, python_executable: 'python/bin/python3.12',
    files: treeDigest(runtimeDir),
  };
  fs.writeFileSync(path.join(runtimeDir, 'app', 'runtime-manifest.json'), JSON.stringify(manifest));
  return { dir, runtimeDir, manifest, name, version };
}

function runCli(args, env = {}) {
  const base = { ...process.env };
  for (const key of Object.keys(base)) if (key.startsWith('PADOS_')) delete base[key];
  return spawnSync(process.execPath, [BIN, ...args], { encoding: 'utf8', env: { ...base, ...env }, timeout: 120000 });
}

// A runtime package whose manifest names every file.
const FILES = { 'python/python.exe': 'program', 'python/python312.dll': 'library '.repeat(400), 'app/src/pados/config.py': 'X = 1\n' };

function makeRuntime(root, { each = true, version = '9.9.9', library = FILES['python/python312.dll'] } = {}) {
  const contents = { ...FILES, 'python/python312.dll': library };
  const runtimeDir = path.join(root, 'package', 'runtime');
  for (const [name, content] of Object.entries(contents)) {
    fs.mkdirSync(path.dirname(path.join(runtimeDir, name)), { recursive: true });
    fs.writeFileSync(path.join(runtimeDir, name), content);
  }
  const digest = (name) => crypto.createHash('sha256').update(contents[name]).digest('hex');
  const files = { ...treeDigest(runtimeDir), ...(each ? { each: Object.fromEntries(Object.keys(contents).sort().map((name) => [name, [contents[name].length, digest(name)]])) } : {}) };
  const manifest = { package_version: version, platform: `${process.platform}-${process.arch}`, python_executable: 'python/python.exe', files };
  fs.writeFileSync(path.join(runtimeDir, 'app', 'runtime-manifest.json'), JSON.stringify(manifest));
  return { runtimeDir, manifest, version };
}

function temporary(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'pados-check-'));
  t.after(() => removeTree(root));
  return root;
}

module.exports = { BIN, tempDir, fakeRuntimePackage, runCli, makeRuntime, temporary };
