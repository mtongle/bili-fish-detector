'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
globalThis.BiliFishCore = require('../../browser-extension/src/shared.js');
const C = globalThis.BiliFishCore;
const Client = require('../src/client.js');
const comments = [{id: 'c1', text: '合成评论一'}, {id: 'c2', text: '合成评论二'}];
function mock() {
  const seen = [];
  let options;
  globalThis.GM_xmlhttpRequest = value => { options = value; seen.push(value); return {abort() { value.onabort?.(); }}; };
  return {seen, options: () => options};
}
test('request uses loopback /v1/score, X-API-Key and the exact comments payload', async () => {
  const m = mock();
  const promise = Client.scoreComments({apiBase: 'http://127.0.0.1:8790', serviceKey: 'k-1', comments});
  const options = m.options();
  assert.equal(options.method, 'POST');
  assert.equal(options.url, 'http://127.0.0.1:8790/v1/score');
  assert.equal(options.headers['X-API-Key'], 'k-1');
  assert.equal(options.headers['Content-Type'], 'application/json');
  assert.deepEqual(JSON.parse(options.data), {comments});
  options.onload({status: 200, responseText: JSON.stringify({results: [
    {id: 'c2', p_fish: 0.7, model: 'ignored'}, {id: 'c1', p_fish: 0.2}]})});
  assert.deepEqual(await promise, [{id: 'c1', p_fish: 0.2}, {id: 'c2', p_fish: 0.7}]);
});
test('non-loopback endpoints are rejected before any request', async () => {
  const m = mock();
  for (const apiBase of ['http://example.com', 'https://127.0.0.1:8790', 'http://localhost/path'])
    await assert.rejects(Client.scoreComments({apiBase, serviceKey: 'k', comments}), {code: 'INVALID_URL'});
  assert.equal(m.seen.length, 0);
});
test('HTTP failures map to fixed codes and never parse the error body', async () => {
  const m = mock();
  const promise = Client.scoreComments({apiBase: 'http://localhost', serviceKey: 'k', comments});
  m.options().onload({status: 401, responseText: '{"message":"k"}', responseHeaders: ''});
  await assert.rejects(promise, {code: 'API_401'});
  const m2 = mock();
  const promise2 = Client.scoreComments({apiBase: 'http://localhost', serviceKey: 'k', comments});
  m2.options().onload({status: 503, responseText: 'secret'});
  await assert.rejects(promise2, {code: 'API_HTTP'});
});
test('oversized and malformed payloads fail closed', async () => {
  const m = mock();
  const p1 = Client.scoreComments({apiBase: 'http://localhost', serviceKey: 'k', comments});
  m.options().onload({status: 200, responseHeaders: 'content-length: 999999', responseText: '{}'});
  await assert.rejects(p1, {code: 'API_PROTOCOL'});
  const m2 = mock();
  const p2 = Client.scoreComments({apiBase: 'http://localhost', serviceKey: 'k', comments});
  m2.options().onload({status: 200, responseText: 'x'.repeat(Client.MAX_RESPONSE_BYTES + 1)});
  await assert.rejects(p2, {code: 'API_PROTOCOL'});
  const m3 = mock();
  const p3 = Client.scoreComments({apiBase: 'http://localhost', serviceKey: 'k', comments});
  m3.options().onload({status: 200, responseText: JSON.stringify({results: [{id: 'c1', p_fish: 0.1}]})});
  await assert.rejects(p3, {code: 'API_PROTOCOL'});
  const m4 = mock();
  const p4 = Client.scoreComments({apiBase: 'http://localhost', serviceKey: 'k', comments});
  m4.options().onprogress({loaded: Client.MAX_RESPONSE_BYTES + 1});
  await assert.rejects(p4, {code: 'API_PROTOCOL'});
});
test('timeouts, network errors and explicit cancellation stay distinguishable', async () => {
  const m = mock();
  await assert.rejects(Client.scoreComments({apiBase: 'http://localhost', serviceKey: 'k', comments, timeoutMs: 20}),
    {code: 'API_TIMEOUT'});
  const m2 = mock();
  const p2 = Client.scoreComments({apiBase: 'http://localhost', serviceKey: 'k', comments});
  m2.options().onerror();
  await assert.rejects(p2, {code: 'API_NETWORK'});
  const m3 = mock();
  let abort;
  const p3 = Client.scoreComments({apiBase: 'http://localhost', serviceKey: 'k', comments,
    register: fn => { abort = fn; return () => {}; }});
  assert.equal(typeof abort, 'function');
  abort();
  await assert.rejects(p3, {code: 'STALE'});
});
