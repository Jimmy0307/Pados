'use strict';
// A person is sent to localhost only while that name belongs to the PADOS server that runs: the server records it.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { removeTree } = require('../lib/files');
const { layout } = require('../lib/home');
const { personUrl } = require('../lib/services');

const state = { instance_id: 'instance-a', endpoint: 'http://127.0.0.1:8088' };
const page = (name) => `http://${name}:8088/ui/operator.html`;

test('the page is named under localhost only when this very server holds the name', (t) => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'pados-name-'));
  t.after(() => removeTree(home));
  const file = path.join(layout(home).state, 'api.localhost');
  fs.mkdirSync(path.dirname(file), { recursive: true });
  assert.equal(personUrl(home, state), page('127.0.0.1'));
  for (const [text, name] of [['instance-a ours', 'localhost'], ['instance-a taken', '127.0.0.1'], ['instance-b ours', '127.0.0.1']]) {
    fs.writeFileSync(file, text);
    assert.equal(personUrl(home, state), page(name), text);
  }
});
