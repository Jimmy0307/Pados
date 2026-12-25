'use strict';
// Copy and remove a folder with the simple calls of Node. On Windows fs.cpSync ends the whole process, without a message, when a path
// has a letter outside ASCII (Node 22.17 and later, 24.2 to 24.14), and so does fs.rmSync, even for one file (Node 24.0 to 24.13).

const fs = require('node:fs');
const path = require('node:path');

const WINDOWS = process.platform === 'win32';

// Files with their rights, folders and links; no times, as fs.cpSync does it. `to` must not exist; a link stays a link.
function copyTree(from, to) {
  fs.mkdirSync(path.dirname(to), { recursive: true });
  copyFolder(from, to);
}

function copyFolder(from, to) {
  fs.mkdirSync(to);
  for (const entry of fs.readdirSync(from, { withFileTypes: true })) {
    const source = path.join(from, entry.name);
    const target = path.join(to, entry.name);
    if (entry.isDirectory()) copyFolder(source, target);
    else if (entry.isSymbolicLink()) copyLink(source, target);
    else if (entry.isFile()) fs.copyFileSync(source, target, fs.constants.COPYFILE_EXCL);
    else throw new Error(`Neither a file nor a folder: ${source}`);
  }
}

function copyLink(source, target) {
  const goal = path.resolve(path.dirname(source), fs.readlinkSync(source));
  const folder = WINDOWS && fs.existsSync(goal) && fs.statSync(goal).isDirectory();
  fs.symlinkSync(goal, target, folder ? 'junction' : undefined);
}

// A file, a link or a folder with everything in it; nothing when it is not there. A link is removed, never what it points to.
// Throws when something stays.
function removeTree(target) {
  try {
    if (fs.lstatSync(target).isDirectory()) {
      for (const name of fs.readdirSync(target)) removeTree(path.join(target, name));
      fs.rmdirSync(target);
    } else {
      fs.unlinkSync(target);
    }
  } catch (error) {
    if (error.code !== 'ENOENT') throw error; // somebody else removed it
  }
}

module.exports = { copyTree, removeTree };
