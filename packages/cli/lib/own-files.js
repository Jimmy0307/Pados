'use strict';
// What PADOS itself made in PADOS_HOME/runtime, cache and state. PADOS_HOME can name a folder that was there before, for example
// a project with a `cache` of its own, so an uninstall removes only what is recognized here; everything else is named and stays.
// A new name in one of these folders belongs into this list. Without it the file is kept, which loses nothing.

const fs = require('node:fs');
const path = require('node:path');
const { layout } = require('./home');
const { readManifestOrNull } = require('./runtime');

const TEMPORARY = String.raw`\.(?:NAME)\.[0-9a-f]{12}\.tmp`; // src/pados/install/config_edit.py
const STATE = ['lifecycle\\.id', 'lifecycle\\.json', 'services\\.json', 'services\\.json\\.tmp', 'api\\.stop', 'api\\.localhost', 'desktop\\.stop',
  '(?:desktop|postgres|data-work|migration)\\.lock', 'setup-unfinished', 'address-changed\\.json', 'new-place\\.json',
  'database-exchange\\.json', 'database-undo\\.json'].join('|');
const STATE_FILE = new RegExp(`^(?:${STATE}|${TEMPORARY.replace('NAME', STATE)})$`);
const RUNTIME_FILE = /^current\.json(?:\.tmp)?$/;
const HALF_COPY = /^[0-9A-Za-z.+-]{1,64}\.(?:partial-\d+|replaced-\d+-\d+)$/; // runtime.js and exchange.js
const CACHE_FOLDER = /^(?:undo-\d{14}|contained)$/; // update_safety.py and contained_program.py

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

// The files that this very command makes for its lock (lifecycle-lock.js), in whatever folder it was pointed at.
function isLockFile(file) {
  if (path.basename(file) === 'lifecycle.id') return /^[0-9a-f]{32}\s*$/.test(fs.readFileSync(file, 'latin1').slice(0, 64));
  const { command, pid } = path.basename(file) === 'lifecycle.json' ? readJson(file) : {};
  return typeof command === 'string' && Number.isInteger(pid);
}

function rules(home) {
  const known = isHomeOfPados(home);
  const versions = known ? namedVersions(home) : new Set();
  return {
    runtime: (target, name, folder) => (folder ? isProgramCopy(target) || versions.has(name) || (known && HALF_COPY.test(name)) : known && RUNTIME_FILE.test(name)),
    cache: (_target, name, folder) => known && folder && CACHE_FOLDER.test(name),
    state: (target, name, folder) => (folder ? known && name === 'postgres-users' : (known && STATE_FILE.test(name)) || isLockFile(target)),
  };
}

// { own, others }: full paths. A folder of which everything is ours is one entry. A link is never ours, and nothing behind it is looked at.
function programFiles(home) {
  const own = [];
  const others = [];
  for (const [part, isOwn] of Object.entries(rules(home))) {
    const root = layout(home)[part];
    if (!lstat(root)) continue;
    if (!isFolder(root)) {
      others.push(root);
      continue;
    }
    const entries = fs.readdirSync(root).sort().map((name) => {
      const target = path.join(root, name);
      const folder = isFolder(target);
      return { target, ours: (folder && holdsNothing(target)) || ((folder || isFile(target)) && isOwn(target, name, folder)) };
    });
    others.push(...entries.filter((item) => !item.ours).map((item) => item.target));
    own.push(...(entries.every((item) => item.ours) ? [root] : entries.filter((item) => item.ours).map((item) => item.target)));
  }
  return { own, others };
}

module.exports = { isHomeOfPados, programFiles };
