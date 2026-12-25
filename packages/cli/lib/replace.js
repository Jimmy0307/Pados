'use strict';
// Rename over an existing file. On Windows this is refused while another program (a virus scanner, a search index, a reader)
// holds the file for a moment; then it is tried again. A refusal that lasts is passed on, and the earlier file stays.
// The same rule as src/pados/lifecycle/atomic_replace.py.

const fs = require('node:fs');

const TRANSIENT = new Set(['EPERM', 'EACCES', 'EBUSY']);
const WAITS = [10, 20, 40, 80, 160, 250, 250, 500, 1000];

function sleep(milliseconds) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, milliseconds);
}

// Windows refuses to rename a folder while any file in it is open, whatever the other program shares: a virus scanner or the
// telemetry service of Windows reads a new program. Nothing else goes on meanwhile, so this may take longer than for one file.
const FOLDER_WAITS = Array(60).fill(500);

// `unneeded()`: somebody else did it meanwhile. FALSE: so nothing was renamed.
function replaceFolder(from, to, unneeded = () => false) {
  for (const wait of process.platform === 'win32' ? FOLDER_WAITS : []) {
    try {
      fs.renameSync(from, to);
      return true;
    } catch (error) {
      if (!TRANSIENT.has(error.code)) throw error;
    }
    if (unneeded()) return false;
    sleep(wait);
  }
  fs.renameSync(from, to);
  return true;
}

function replaceFile(from, to, platform = process.platform) {
  for (const wait of platform === 'win32' ? WAITS : []) {
    try {
      fs.renameSync(from, to);
      return;
    } catch (error) {
      if (!TRANSIENT.has(error.code)) throw error;
    }
    sleep(wait);
  }
  fs.renameSync(from, to);
}

module.exports = { TRANSIENT, replaceFile, replaceFolder };
