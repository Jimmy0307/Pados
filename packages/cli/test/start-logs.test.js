'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { tempDir } = require('./helpers');
const { dropOldStartLogs } = require('../lib/services');

test('only the start logs of this version are bounded, oldest first', () => {
  const logs = tempDir();
  const names = [];
  for (let day = 10; day < 15; day += 1) {
    names.push(`start-2026-12-${day}T01-02-03-004Z.out.log`, `start-2026-12-${day}T01-02-03-004Z.err.log`);
  }
  const others = ['api-2025-01-01T01-02-03-004Z.err.log', 'pados-api.000001.log', 'start-notes.txt', 'start-mine.out.log'];
  for (const name of [...names, ...others]) fs.writeFileSync(path.join(logs, name), 'x');
  dropOldStartLogs(logs, 2);
  assert.deepEqual(fs.readdirSync(logs).sort(), [...names.slice(-4), ...others].sort());
});
