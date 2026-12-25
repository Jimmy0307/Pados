'use strict';
// The launcher took another port because another program had the one of PADOS (src/pados/install/address_notice.py writes the file).

const fs = require('node:fs');
const path = require('node:path');
const { layout } = require('./home');

// { from, to, at }, or null when PADOS uses another port by now.
function addressChange(home, port) {
  try {
    const { from, to, at } = JSON.parse(fs.readFileSync(path.join(layout(home).state, 'address-changed.json'), 'utf8'));
    return Number.isInteger(from) && to === port && !Number.isNaN(Date.parse(at)) ? { from, to, at } : null;
  } catch {
    return null;
  }
}

const addressChangeText = ({ from, to, at }) => `Since ${at.slice(0, 10)} PADOS uses port ${to} and not ${from}, because another program had that port. `
  + 'Renew your bookmarks: the old address can lead to another program.';

module.exports = { addressChange, addressChangeText };
