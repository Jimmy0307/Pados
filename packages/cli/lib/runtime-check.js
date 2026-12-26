'use strict';
// Is an installed runtime still what the build made? Compared before Python starts from it, once for each command.
// Other files that are not in the manifest are not judged: earlier versions let owners put files beside the program. A program or
// library is: Windows loads a DLL beside python.exe before its own. So is a script in the folders of Python itself, which runs a .pth
// or a sitecustomize.py there at every start (with -B it writes no .pyc there).

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const MANIFEST = 'app/runtime-manifest.json';
const sound = new Set(); // directories that this command has checked

function digestOf(data) {
  return crypto.createHash('sha256').update(data).digest('hex');
}

function reasonFor(file, size, digest) {
  let data;
  try {
    data = fs.readFileSync(file);
  } catch (error) {
    return error.code === 'ENOENT' ? 'the file is missing' : 'the file cannot be read';
  }
  if (data.length !== size) return `it has ${data.length} bytes instead of ${size}`;
  return digestOf(data) === digest ? null : 'its content was changed';
}

// { file, reason } of the first damaged file, or null. Manifests of versions before 0.1.0-alpha.2 name no single files; there
// only installRuntime compared the whole copy, and null means "not known to be damaged".
function damagedFile(dir, manifest) {
  if (!manifest || !manifest.files) return { file: MANIFEST, reason: 'the file is missing or cannot be read' };
  const each = manifest.files.each;
  if (!each) return null;
  const index = crypto.createHash('sha256'); // the list itself is protected by the digest that covers it
  for (const [name, [size, digest]] of Object.entries(each)) index.update(`${name}\0${size}\0${digest}\n`);
  if (index.digest('hex') !== manifest.files.digest) return { file: MANIFEST, reason: 'its content was changed' };
  for (const [name, [size, digest]] of Object.entries(each)) {
    const reason = reasonFor(path.join(dir, ...name.split('/')), size, digest);
    if (reason) return { file: name, reason };
  }
  const stray = strayProgram(dir, '', new Set(Object.keys(each).map((name) => name.toLowerCase())));
  return stray && { file: stray, reason: 'it does not belong to PADOS' };
}

function strayProgram(root, below, known) {
  for (const entry of fs.readdirSync(path.join(root, below), { withFileTypes: true })) {
    const name = below ? `${below}/${entry.name}` : entry.name;
    if (entry.isDirectory()) {
      const found = strayProgram(root, name, known);
      if (found) return found;
    } else if (entry.isSymbolicLink() && name.startsWith('python/')) {
      return name; // the build makes no links, and Python would load what lies behind one
    } else if ((/\.(exe|dll|pyd|node)$/i.test(name) || /^python\/.*\.(py|pyc|pth|_pth)$/i.test(name)) && !known.has(name.toLowerCase())) {
      return name;
    }
  }
  return null;
}

module.exports = { damagedFile, sound };
