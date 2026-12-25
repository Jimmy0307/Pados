'use strict';
// The program folder that the Windows installer makes: cli/, package/, node/ and postgres/ next to install.txt.
// install.txt has "key=value" lines in UTF-16 and names another PADOS_HOME if the installer was given one.

const fs = require('node:fs');
const path = require('node:path');
const { CLI_ROOT } = require('./platform');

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

module.exports = { installationRecord, withInstallation };
