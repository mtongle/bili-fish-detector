'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const C = require('../src/shared.js');
const {createService} = require('../src/background-core.js');
const extensionId = 'test-extension';
const sender = {id: extensionId, url: 'https://www.bilibili.com/video/BV1GJ411x7h7/', frameId: 0, tab: {id: 7}};
function makeService(fetchImpl, timeoutMs = 100) {
  const values = {config: {...C.DEFAULTS, aiEnabled: true}, revision: 'rev-1', serviceKey: 'test-service-key'};
  const writes = [];
  const storage = {
    setAccessLevel: async args => { storage.accessLevel = args.accessLevel; },
    get: async keys => Object.fromEntries(keys.map(key => [key, values[key]])),
    set: async patch => { writes.push(patch); Object.assign(values, patch); }
  };
  const service = createService({storage, fetchImpl, extensionId, openOptions: async () => {}, timeoutMs,
    makeRevision: (() => { let i = 1; return () => 'rev-' + ++i; })()});
  return {service, storage, values, writes};
}
function response(body, status = 200) {
  const raw = JSON.stringify(body);
  const bytes = new TextEncoder().encode(raw);
  let offset = 0;
  return {ok: status >= 200 && status < 300, status,
    headers: {get: name => name === 'content-length' ? String(bytes.byteLength) : null},
    body: {getReader: () => ({read: async () => {
      if (offset) return {done: true, value: undefined};
      offset = bytes.byteLength;
      return {done: false, value: bytes};
    }, cancel: async () => {}, releaseLock: () => {}})}};
}
test('background alone sends the key in header and comments in bounded protocol body', async () => {
  let request;
  const {service, storage} = makeService(async (url, options) => {
    request = {url, options};
    return response({results: options.body && JSON.parse(options.body).comments.map(c => ({id: c.id, p_fish: .7, model: 'x'}))});
  });
  const message = {type: 'SCORE', revision: 'rev-1', comments: [{id: 'c1', text: '合成评论正文'}]};
  const result = await service.handle(message, sender);
  assert.equal(result.ok, true);
  assert.equal(storage.accessLevel, 'TRUSTED_CONTEXTS');
  assert.equal(request.url, 'http://127.0.0.1:8790/v1/score');
  assert.equal(request.options.headers['X-API-Key'], 'test-service-key');
  assert.equal(request.options.credentials, 'omit');
  assert.equal(request.options.redirect, 'error');
  assert.deepEqual(JSON.parse(request.options.body), {comments: message.comments});
  assert.equal(JSON.stringify(result).includes('test-service-key'), false);
  const publicResult = await service.handle({type: 'GET_PUBLIC'}, sender);
  assert.equal(JSON.stringify(publicResult).includes('test-service-key'), false);
});
test('wrong revision, disabled scoring and malformed senders do not make network requests', async () => {
  let calls = 0;
  const {service} = makeService(async () => { calls++; return response({results: []}); });
  assert.equal((await service.handle({type: 'SCORE', revision: 'stale', comments: [{id: 'x', text: 'x'}]}, sender)).code, 'STALE');
  assert.equal((await service.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'x'}]}, {...sender, frameId: 2})).code, 'INVALID_MESSAGE');
  assert.equal(calls, 0);
});
test('401, 400, 413, 502, server errors, timeouts and offline failures map to safe diagnostics', async () => {
  for (const [status, code] of [[401, 'API_401'], [400, 'API_400'], [413, 'API_413'], [429, 'API_429'], [502, 'API_502'], [500, 'API_HTTP']]) {
    const {service} = makeService(async () => response({error: 'secret echo'}, status));
    const result = await service.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'comment'}]}, sender);
    assert.equal(result.code, code);
    assert.equal(JSON.stringify(result).includes('secret'), false);
  }
  const {service: offline} = makeService(async () => { throw new Error('secret URL and key'); });
  assert.equal((await offline.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'comment'}]}, sender)).code, 'API_NETWORK');
  const {service: timeout} = makeService((url, options) => new Promise((resolve, reject) => {
    options.signal.addEventListener('abort', () => reject(new Error('aborted')));
  }), 10);
  assert.equal((await timeout.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'comment'}]}, sender)).code, 'API_TIMEOUT');
  const {service: badProtocol} = makeService(async () => response({results: [{id: 'someone-else', p_fish: .5}]}));
  assert.equal((await badProtocol.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'comment'}]}, sender)).code, 'API_PROTOCOL');
});
test('chunked responses without Content-Length stop at the byte cap and cancel the reader', async () => {
  let cancelled = false;
  const chunk = new Uint8Array(64 * 1024);
  const {service} = makeService(async () => {
    let index = 0;
    return {ok: true, status: 200, headers: {get: () => null}, body: {getReader: () => ({
      read: async () => index++ < 3 ? {done: false, value: chunk} : {done: true, value: undefined},
      cancel: async () => { cancelled = true; }, releaseLock: () => {}
    })}};
  });
  const result = await service.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'comment'}]}, sender);
  assert.equal(result.code, 'API_PROTOCOL');
  assert.equal(cancelled, true);
});
test('advertised oversized Content-Length cancels a real ReadableStream without reading it', async () => {
  let cancelled = false;
  const stream = new ReadableStream({
    pull(controller) {
      controller.enqueue(new Uint8Array([123]));
    },
    cancel() { cancelled = true; }
  });
  let realResponse;
  const {service} = makeService(async () => {
    realResponse = new Response(stream, {status: 200, headers: {'content-length': String(128 * 1024 + 1)}});
    return realResponse;
  });
  const result = await service.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'comment'}]}, sender);
  assert.equal(result.code, 'API_PROTOCOL');
  assert.equal(cancelled, true);
  const closed = await realResponse.body.getReader().read();
  assert.equal(closed.done, true);
});
test('saving options changes revision, restores storage/key and aborts prior revision', async () => {
  let release;
  const {service, values, writes} = makeService((url, options) => new Promise((resolve, reject) => {
    release = () => resolve(response({results: [{id: 'x', p_fish: .5}]}));
    options.signal.addEventListener('abort', () => reject(new Error('aborted')));
  }), 1000);
  const pending = service.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'comment'}]}, sender);
  await new Promise(resolve => setTimeout(resolve, 0));
  const next = {...C.DEFAULTS, aiEnabled: true, apiBase: 'http://localhost:8791'};
  const saved = await service.handle({type: 'SAVE_OPTIONS', config: next, keyAction: 'clear', key: ''},
    {id: extensionId, url: 'chrome-extension://' + extensionId + '/options.html', frameId: 0});
  assert.equal(saved.ok, true);
  assert.equal(saved.hasKey, false);
  assert.equal(values.revision, 'rev-2');
  assert.equal(values.serviceKey, '');
  assert.deepEqual(writes.at(-1), {config: next, revision: 'rev-2', serviceKey: ''});
  assert.equal((await pending).code, 'STALE');
  release?.();
});
