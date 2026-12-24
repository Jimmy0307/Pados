'use strict';
// Is an installed runtime still what the build made? Compared before Python starts from it, once for each command.
// Files that are not in the manifest are not judged here: earlier versions let owners put files beside the program.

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
  return null;
}

module.exports = { damagedFile, sound };
