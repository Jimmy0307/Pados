'use strict';
// The program folder that the Windows installer makes: cli/, package/, node/ and postgres/ next to install.txt.
// install.txt has "key=value" lines in UTF-16 and names another PADOS_HOME if the installer was given one.

const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { PadosError } = require('./errors');
const { CLI_ROOT, resolveRuntimePackage } = require('./platform');
const { childEnv } = require('./runtime');

const RECORD = path.resolve(CLI_ROOT, '..', 'install.txt');

function installationRecord(file = RECORD) {
  let text;
  try {
    text = fs.readFileSync(file, 'utf16le').replace(/^\uFEFF/, '');
  } catch {
    return {};
  }
  return Object.fromEntries(text.split(/\r?\n/).filter((line) => line.includes('='))
    .map((line) => [line.slice(0, line.indexOf('=')), line.slice(line.indexOf('=') + 1).trim()]));
}

// The portable ZIP keeps its data beside the program when its owner made this folder (src/pados/install/moved_home.py).
function besideProgram(file) {
  const folder = path.join(path.dirname(file), 'PADOS-Data');
  const portable = !fs.existsSync(file) && fs.existsSync(path.join(path.dirname(file), 'PADOS.exe'));
  return portable && fs.statSync(folder, { throwIfNoEntry: false })?.isDirectory() ? { home: folder } : {};
}

// PADOS_HOME of the environment comes first, as everywhere else.
function withInstallation(env, file = RECORD) {
  const { home } = String(env.PADOS_HOME || '').trim() ? {} : { ...besideProgram(file), ...installationRecord(file) };
  return home ? { ...env, PADOS_HOME: home } : env;
}

// Data beside the program may come from somebody else. Before anything in it is read or run, the runtime of the PROGRAM folder says whether
// this place used it before (src/pados/install/data_place.py). Only the window of PADOS.exe can ask the person.
function checkPlace(home, env, { claim = false, run = spawnSync } = {}) {
  const program = path.dirname(home);
  if (path.basename(home).toLowerCase() !== 'pados-data' || !fs.existsSync(path.join(program, 'PADOS.exe')) || fs.existsSync(path.join(program, 'install.txt'))) return;
  const { dir, manifest } = resolveRuntimePackage({ env });
  const runtime = path.join(dir, 'runtime');
  const python = path.join(runtime, ...manifest.python_executable.split('/'));
  const result = run(python, ['-I', '-B', '-X', 'utf8', '-m', 'pados.install', 'place', ...(claim ? ['--claim'] : []), '--home', home],
    { cwd: runtime, env: childEnv(home, env), encoding: 'utf8', timeout: 120000, windowsHide: true });
  let answer = {};
  try {
    answer = JSON.parse(result.stdout);
  } catch { /* refused below */ }
  if (answer.ok === true) return;
  if (answer.code === 'DATA_FROM_ANOTHER_PLACE') throw new PadosError(answer.code);
  throw new PadosError('DATA_FOLDER_NOT_USABLE', { cause: `${answer.message || 'PADOS could not look at the folder PADOS-Data.'} (${answer.code || 'NO_ANSWER'})` });
}

module.exports = { checkPlace, installationRecord, withInstallation };
