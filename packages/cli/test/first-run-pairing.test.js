'use strict';
// The first start asks about browser pairing where a person can answer, and names the page under localhost, the only
// address at which a security key works.
const test = require('node:test');
const assert = require('node:assert/strict');
const net = require('node:net');
const { choosePairing } = require('../lib/commands/init');
const { pageUrl } = require('../lib/config');
const { localhostIsFree } = require('../lib/services');

const ctx = (interactive, browserPairing) => ({ interactive, flags: { browserPairing } });
const answering = (text) => { const asked = []; return { asked, question: async (words, fallback) => { asked.push(words); return text || fallback; } }; };

test('a person is asked, and only a clear no turns pairing off', async () => {
  for (const [text, wanted] of [['', true], ['y', true], ['yes', true], ['n', undefined], ['No', undefined]]) {
    const { asked, question } = answering(text);
    assert.equal(await choosePairing(ctx(true), true, question), wanted, text);
    assert.equal(asked.length, 1);
  }
});

test('nothing is asked or turned on without a terminal, for an existing configuration, or when the option is given', async () => {
  const { asked, question } = answering('y');
  assert.equal(await choosePairing(ctx(false), true, question), undefined);
  assert.equal(await choosePairing(ctx(true), false, question), undefined);
  assert.equal(await choosePairing(ctx(true, true), true, question), true);
  assert.equal(asked.length, 0);
});

test('the page for a person is opened at localhost', () => {
  assert.equal(pageUrl('http://127.0.0.1:8088'), 'http://localhost:8088/ui/operator.html');
  assert.equal(pageUrl('http://192.168.0.10:8088'), 'http://192.168.0.10:8088/ui/operator.html');
});

test('another program at the name localhost is noticed', async (t) => {
  const other = net.createServer();
  const started = await new Promise((resolve) => { other.once('error', () => resolve(false)); other.listen({ host: '::1', port: 0 }, () => resolve(true)); });
  if (!started) return t.skip('no IPv6 loopback on this computer');
  const { port } = other.address();
  assert.equal(await localhostIsFree(port), false);
  await new Promise((resolve) => other.close(resolve));
  assert.equal(await localhostIsFree(port), true);
});
