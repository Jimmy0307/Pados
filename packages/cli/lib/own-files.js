'use strict';
// What PADOS itself made in PADOS_HOME/runtime, cache and state. PADOS_HOME can name a folder that was there before, for example
// a project with a `cache` of its own, so an uninstall removes only what is recognized here; everything else is named and stays.
// A new name in one of these folders belongs into this list. Without it the file is kept, which loses nothing.

const fs = require('node:fs');
const path = require('node:path');
const { layout } = require('./home');
const { isId, isInfo } = require('./lifecycle-lock');
const { readManifestOrNull } = require('./runtime');

const TEMPORARY = String.raw`\.(?:NAME)\.[0-9a-f]{12}\.tmp`; // src/pados/install/config_edit.py
const STATE = ['services\\.json', 'services\\.json\\.tmp', 'api\\.stop', 'api\\.localhost', 'desktop\\.stop',
  '(?:desktop|postgres|data-work|migration)\\.lock', 'setup-unfinished', 'address-changed\\.json', 'new-place\\.json',
  'database-exchange\\.json', 'database-undo\\.json'].join('|');
const STATE_FILE = new RegExp(`^(?:${STATE}|${TEMPORARY.replace('NAME', STATE)})$`);
const RUNTIME_FILE = /^current\.json(?:\.tmp)?$/;
const HALF_COPY = /^\d+\.\d+[0-9A-Za-z.+-]{0,60}\.(?:partial-\d+|replaced-\d+-\d+)$/; // runtime.js and exchange.js
const PROGRAM_PARTS = new Set(['app', 'python', 'licenses', 'sources', '.installed']); // packages/scripts/build_runtime.py
const PROGRAM_COPY = /^(?:python|engine|data)-[0-9a-f]{24}(?:\.\d+\.(?:building|gone))?$/; // src/pados/execution/contained_program.py
const COPY_LIST = 'pados-copy.json'; // the same: every file of the copy, written last
const UNDO_FOLDER = /^undo-\d{14}$/; // update_safety.py
const UNDO_MARK = 'pados-undo.json';

function readJson(file) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8')) || {};
  } catch {
    return {};
  }
}

const lstat = (target) => fs.lstatSync(target, { throwIfNoEntry: false });
const isFolder = (target) => Boolean(lstat(target)?.isDirectory());
const isFile = (target) => Boolean(lstat(target)?.isFile());

// PADOS was set up here: its mark, its settings or its record of the version in use.
function isHomeOfPados(home) {
  const paths = layout(home);
  return readJson(path.join(home, 'pados-home.json')).schema === 'pados.home.v1' || isFile(paths.configFile)
    || readJson(paths.current).schema === 'pados.cli.runtime-current.v1';
}

function holdsNothing(folder) {
  return fs.readdirSync(folder).every((name) => isFolder(path.join(folder, name)) && holdsNothing(path.join(folder, name)));
}

function isProgramCopy(folder) {
  const manifest = readManifestOrNull(folder);
  return Boolean(manifest && manifest.files && manifest.python_executable);
}

// The folders of versions that current.json names: a damaged one may have lost its manifest.
function namedVersions(home) {
  const current = readJson(layout(home).current);
  const history = Array.isArray(current.history) ? current.history : [];
  return new Set([current.version, current.directory, current.previous, ...history.flatMap((item) => [item?.version, item?.directory])].filter(Boolean));
}

// The files that a command makes for its lock (lifecycle-lock.js), in whatever folder it was pointed at. A project can have files of
// these names, so the content decides. An empty note is what a killed command leaves in an installation.
function isLockFile(file, known) {
  return (path.basename(file) === 'lifecycle.id' && isId(file)) || (path.basename(file) === 'lifecycle.json' && (isInfo(file) || (known && isFile(file) && lstat(file).size === 0)));
}

// A copy of the program that was not finished, or was put aside. It can lack its manifest.
const isHalfCopy = (folder, name) => HALF_COPY.test(name) && fs.readdirSync(folder).every((part) => PROGRAM_PARTS.has(part));

// Every file, and every link, below the folder, as the lists of PADOS write it.
function filesBelow(folder, prefix = '') {
  return fs.readdirSync(folder).flatMap((name) => {
    const target = path.join(folder, name);
    return isFolder(target) ? filesBelow(target, `${prefix}${name}/`) : [prefix + name];
  });
}

// The list names every file in it. A copy that a killed process left without a list cannot be told from other files: it is named.
function isContainedCopy(folder, name) {
  if (!PROGRAM_COPY.test(name)) return false;
  const made = readJson(path.join(folder, COPY_LIST));
  return Object.keys(made).length > 0 && filesBelow(folder).every((file) => file === COPY_LIST || Object.hasOwn(made, file));
}

// An undo leaves its mark in it and no other file.
function isUndoFolder(folder, name) {
  const mark = readJson(path.join(folder, UNDO_MARK));
  return UNDO_FOLDER.test(name) && mark.schema === 'pados.install.undo-folder.v1' && mark.folder === name
    && filesBelow(folder).every((file) => file === UNDO_MARK);
}

function rules(home) {
  const known = isHomeOfPados(home);
  const versions = known ? namedVersions(home) : new Set();
  return {
    runtime: (target, name, folder) => (folder ? isProgramCopy(target) || versions.has(name) || (known && isHalfCopy(target, name)) : known && RUNTIME_FILE.test(name)),
    cache: (target, name, folder) => known && folder && isUndoFolder(target, name),
    'cache/contained': (target, name, folder) => known && folder && isContainedCopy(target, name),
    state: (target, name, folder) => (folder ? known && name === 'postgres-users' && filesBelow(target).every((file) => /^\d+-\d+$/.test(file)) : (known && STATE_FILE.test(name)) || isLockFile(target, known)),
  };
}

// { own, others } of one folder: full paths. A folder of which everything is ours is one entry. A link is never ours, and nothing
// behind it is looked at. `inside`: a folder in it that has rules of its own.
function look(root, isOwn, inside = {}) {
  if (!lstat(root)) return { own: [], others: [] };
  if (!isFolder(root)) return { own: [], others: [root] };
  const entries = fs.readdirSync(root).sort().map((name) => {
    const target = path.join(root, name);
    const folder = isFolder(target);
    if (folder && holdsNothing(target)) return { own: [target], others: [] };
    if (folder && Object.hasOwn(inside, name)) return look(target, inside[name]);
    return (folder || isFile(target)) && isOwn(target, name, folder) ? { own: [target], others: [] } : { own: [], others: [target] };
  });
  const others = entries.flatMap((item) => item.others);
  return { own: others.length ? entries.flatMap((item) => item.own) : [root], others };
}

function programFiles(home) {
  const { runtime, cache, state } = layout(home);
  const isOwn = rules(home);
  const found = [look(runtime, isOwn.runtime), look(cache, isOwn.cache, { contained: isOwn['cache/contained'] }), look(state, isOwn.state)];
  return { own: found.flatMap((item) => item.own), others: found.flatMap((item) => item.others) };
}

module.exports = { isHomeOfPados, programFiles };
