'use strict';
// A new copy of the runtime comes to its place, and the earlier one gets another name. Windows refuses both steps while any program
// has a file in the folder open, and PADOS can be ended between them. So: wait; put the earlier copy back when the new one cannot
// come; and at the next start look for the earlier copy when the place is empty. Two commands can do this at the same moment, for
// a command that only reads takes no lock: a whole copy that is there by then is used.

const fs = require('node:fs');
const path = require('node:path');
const { PadosError } = require('./errors');
const { TRANSIENT, replaceFolder } = require('./replace');

const WHAT = 'Another program has files of PADOS open, so PADOS could not renew its program files.';

// `isWhole(folder)`: it is a complete copy of the wanted version.
function bringIn(staging, place, isWhole) {
  if (isWhole(place)) return;
  const aside = `${place}.replaced-${Date.now()}-${process.pid}`;
  let moved = false;
  try {
    moved = moveAside(place, aside);
    replaceFolder(staging, place);
  } catch (error) {
    if (isWhole(place)) return;
    const back = !moved || putBack(aside, place);
    if (process.platform !== 'win32' || !TRANSIENT.has(error.code)) throw error;
    if (back) throw new PadosError('RUNTIME_IN_USE', { details: { dir: place } });
    throw new PadosError('RUNTIME_IN_USE', {
      cause: `${WHAT} Your data is not affected. The earlier copy is now in ${aside}; the next start uses it or makes a new one.`,
      details: { dir: place, earlier_copy: aside } });
  }
}

// An incomplete or different copy is never deleted, only moved aside for inspection. FALSE: nothing is there.
function moveAside(place, aside) {
  try {
    replaceFolder(place, aside);
    return true;
  } catch (error) {
    if (error.code === 'ENOENT') return false; // or another command was faster
    throw error;
  }
}

function putBack(aside, place) {
  try {
    replaceFolder(aside, place);
    return true;
  } catch {
    return false; // the caller names the folder
  }
}

// The names of earlier copies of this place, the newest first.
function earlierCopies(place) {
  const start = `${path.basename(place)}.replaced-`;
  const folder = path.dirname(place);
  if (!fs.existsSync(folder)) return [];
  const when = (name) => Number.parseInt(name.slice(start.length), 10) || 0;
  return fs.readdirSync(folder).filter((name) => name.startsWith(start)).sort((a, b) => when(b) - when(a)).map((name) => path.join(folder, name));
}

// The place is empty. A whole earlier copy comes back; without one, `anyCopy` takes the newest, so that its damage can be named.
function takeBack(place, isWhole, { anyCopy = false } = {}) {
  const copies = earlierCopies(place);
  const chosen = copies.find((copy) => isWhole(copy)) || (anyCopy ? copies[0] : undefined);
  return Boolean(chosen) && (putBack(chosen, place) || fs.existsSync(place));
}

module.exports = { bringIn, takeBack };
