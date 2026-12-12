'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');
const C = require('../src/shared.js');
const {createService} = require('../src/background-core.js');
const extensionId = 'test-extension';
const sender = {id: extensionId, url: 'https://www.bilibili.com/video/BV1GJ411x7h7/', frameId: 0, tab: {id: 7}};
function makeService(fetchImpl, timeoutMs = 100, configPatch = {}) {
  const values = {config: {...C.DEFAULTS, ...configPatch}, revision: 'rev-1', serviceKey: 'test-service-key'};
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
test('wrong revision, disabled assistant and malformed senders do not make network requests', async () => {
  let calls = 0;
  const {service} = makeService(async () => { calls++; return response({results: []}); });
  assert.equal((await service.handle({type: 'SCORE', revision: 'stale', comments: [{id: 'x', text: 'x'}]}, sender)).code, 'STALE');
  assert.equal((await service.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'x'}]}, {...sender, frameId: 2})).code, 'INVALID_MESSAGE');
  const {service: disabled} = makeService(async () => { calls++; return response({results: []}); }, 100, {enabled: false});
  assert.equal((await disabled.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'x'}]}, sender)).code, 'DISABLED');
  assert.equal(calls, 0);
});
test('401, 400, 413, 502, server errors, timeouts and offline failures map to safe diagnostics', async () => {
  for (const [status, code] of [[401, 'API_401'], [400, 'API_400'], [413, 'API_413'], [429, 'API_429'], [502, 'API_502'], [500, 'API_HTTP']]) {
    const {service} = makeService(async () => response({error: 'secret echo'}, status));
    const result = await service.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'comment'}]}, sender);
    assert.equal(result.code, code);
    assert.equal(JSON.stringify(result).includes('secret'), false);
  }
  let offlineSignal;
  const {service: offline} = makeService(async (url, options) => { offlineSignal = options.signal; throw new Error('secret URL and key'); });
  assert.equal((await offline.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'comment'}]}, sender)).code, 'API_NETWORK');
  assert.equal(offlineSignal.aborted, true);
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
test('oversized Content-Length aborts an actual HTTP Fetch stream before the server finishes', {timeout: 5000}, async t => {
  const totalBytes = 4 * 1024 * 1024;
  let bytesSent = 0;
  let interval;
  let closed;
  const connectionClosed = new Promise(resolve => { closed = resolve; });
  const server = http.createServer((request, response) => {
    request.resume();
    response.writeHead(200, {'Content-Type': 'application/json', 'Content-Length': String(totalBytes)});
    response.flushHeaders();
    response.on('close', () => { clearInterval(interval); closed(); });
    interval = setInterval(() => {
      bytesSent += 16 * 1024;
      response.write(Buffer.alloc(16 * 1024, 32));
      if (bytesSent >= totalBytes) { clearInterval(interval); response.end(); }
    }, 10);
  });
  t.after(async () => {
    clearInterval(interval);
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const url = 'http://127.0.0.1:' + server.address().port + '/v1/score';
  const {service} = makeService((unused, options) => fetch(url, options), 2000,
    {apiBase: 'http://127.0.0.1:' + server.address().port});
  const result = await service.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'synthetic protocol input'}]}, sender);
  assert.equal(result.code, 'API_PROTOCOL');
  await connectionClosed;
  assert.ok(bytesSent < totalBytes, 'server must stop before transmitting the advertised 4 MiB');
});
for (const ending of ['large', 'never-ending']) test('HTTP 500 cancels an actual ' + ending + ' Fetch body promptly', {timeout: 5000}, async t => {
  const totalBytes = 4 * 1024 * 1024;
  let bytesSent = 0;
  let interval;
  let closed;
  const connectionClosed = new Promise(resolve => { closed = resolve; });
  const server = http.createServer((request, response) => {
    request.resume();
    const headers = {'Content-Type': 'application/json'};
    if (ending === 'large') headers['Content-Length'] = String(totalBytes);
    response.writeHead(500, headers);
    response.flushHeaders();
    response.on('close', () => { clearInterval(interval); closed(); });
    interval = setInterval(() => {
      bytesSent += 16 * 1024;
      response.write(Buffer.alloc(16 * 1024, 101));
      if (ending === 'large' && bytesSent >= totalBytes) { clearInterval(interval); response.end(); }
    }, 10);
  });
  t.after(async () => {
    clearInterval(interval);
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const url = 'http://127.0.0.1:' + server.address().port + '/v1/score';
  const {service} = makeService((unused, options) => fetch(url, options), 2000,
    {apiBase: 'http://127.0.0.1:' + server.address().port});
  const started = Date.now();
  const result = await service.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'synthetic protocol input'}]}, sender);
  assert.equal(result.code, 'API_HTTP');
  assert.ok(Date.now() - started < 1000, 'fixed non-2xx error should return promptly');
  await connectionClosed;
  assert.ok(bytesSent < totalBytes, 'server must stop before transmitting the advertised 4 MiB error body');
});
test('locked or failing cancellation cannot mask the advertised-length protocol error', async () => {
  let signal;
  let cancelAttempts = 0;
  const {service} = makeService(async (unused, options) => {
    signal = options.signal;
    return {ok: true, status: 200, headers: {get: () => String(128 * 1024 + 1)}, body: {
      cancel: () => { cancelAttempts++; throw new Error('locked body'); },
      getReader: () => { throw new Error('locked body'); }
    }};
  });
  const result = await service.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'comment'}]}, sender);
  assert.equal(result.code, 'API_PROTOCOL');
  assert.equal(signal.aborted, true);
  assert.equal(cancelAttempts, 1);
});
test('non-2xx cancellation failures cannot mask fixed errors for 4xx, 5xx or redirects', async () => {
  for (const [status, code] of [[400, 'API_400'], [401, 'API_401'], [413, 'API_413'],
    [429, 'API_429'], [500, 'API_HTTP'], [502, 'API_502'], [302, 'API_HTTP']]) {
    let signal;
    let cancelAttempts = 0;
    const {service} = makeService(async (unused, options) => {
      signal = options.signal;
      return {ok: false, status, headers: {get: () => null}, body: {
        cancel: async () => { cancelAttempts++; throw new Error('locked body'); },
        getReader: () => { throw new Error('locked body'); }
      }};
    });
    const result = await service.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'comment'}]}, sender);
    assert.equal(result.code, code);
    assert.equal(signal.aborted, true);
    assert.equal(cancelAttempts, 1);
  }
});
test('fixed HTTP errors survive cancellation rejection after the timer fires', async () => {
  const {service} = makeService(async () => ({ok: false, status: 401, body: {
    cancel: async () => { await new Promise(resolve => setTimeout(resolve, 20)); throw new Error('cancel failed'); },
    getReader: () => { throw new Error('locked body'); }
  }}), 5);
  const result = await service.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'comment'}]}, sender);
  assert.equal(result.code, 'API_401');
});
test('success, HTTP failure, fetch rejection and timeout release the active slot and timer', async () => {
  const message = {type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'comment'}]};
  for (const outcome of ['success', 'http', 'rejected', 'timeout']) {
    let calls = 0;
    let firstSignal;
    let successResponse;
    const {service} = makeService(async (url, options) => {
      calls++;
      if (calls > 1) return new Response(JSON.stringify({results: [{id: 'x', p_fish: .4}]}));
      firstSignal = options.signal;
      if (outcome === 'http') return new Response('error', {status: 500});
      if (outcome === 'rejected') throw new TypeError('fetch rejected');
      if (outcome === 'timeout') return new Promise((resolve, reject) => {
        options.signal.addEventListener('abort', () => reject(new Error('aborted')), {once: true});
      });
      successResponse = new Response(JSON.stringify({results: [{id: 'x', p_fish: .4}]}));
      return successResponse;
    }, 20);
    const first = await service.handle(message, sender);
    if (outcome === 'success') {
      assert.equal(first.ok, true);
      assert.equal(successResponse.body.locked, false, 'successful bounded read releases its reader');
    } else {
      assert.equal(first.code, {http: 'API_HTTP', rejected: 'API_NETWORK', timeout: 'API_TIMEOUT'}[outcome]);
      assert.equal(firstSignal.aborted, true);
    }
    const second = await service.handle(message, sender);
    assert.equal(second.ok, true, 'same tab can score again after ' + outcome);
    await new Promise(resolve => setTimeout(resolve, 30));
    if (outcome === 'success') assert.equal(firstSignal.aborted, false, 'success clears its deadline timer');
  }
});
test('redirect rejection aborts Fetch and closes the error stream without following Location', {timeout: 5000}, async t => {
  let interval;
  let followed = 0;
  let closed;
  const connectionClosed = new Promise(resolve => { closed = resolve; });
  const server = http.createServer((request, response) => {
    request.resume();
    if (request.url === '/redirect-target') { followed++; response.end('unexpected'); return; }
    response.writeHead(302, {Location: '/redirect-target'});
    response.flushHeaders();
    response.on('close', () => { clearInterval(interval); closed(); });
    interval = setInterval(() => response.write('redirect body'), 10);
  });
  t.after(async () => {
    clearInterval(interval); server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  let signal;
  const {service} = makeService((url, options) => { signal = options.signal; return fetch(url, options); }, 2000,
    {apiBase: 'http://127.0.0.1:' + server.address().port});
  const result = await service.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'synthetic input'}]}, sender);
  assert.equal(result.code, 'API_NETWORK');
  assert.equal(signal.aborted, true);
  await connectionClosed;
  assert.equal(followed, 0);
});
test('saving options changes revision, restores storage/key and aborts prior revision', async () => {
  let release;
  const {service, values, writes} = makeService((url, options) => new Promise((resolve, reject) => {
    release = () => resolve(response({results: [{id: 'x', p_fish: .5}]}));
    options.signal.addEventListener('abort', () => reject(new Error('aborted')));
  }), 1000);
  const pending = service.handle({type: 'SCORE', revision: 'rev-1', comments: [{id: 'x', text: 'comment'}]}, sender);
  await new Promise(resolve => setTimeout(resolve, 0));
  const next = {...C.DEFAULTS, autoScore: true, apiBase: 'http://localhost:8791'};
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
test('saving a legacy 0.1 config migrates it to the single auto switch', async () => {
  const {service, values} = makeService(async () => response({results: []}));
  const legacy = {enabled: true, aiEnabled: true, autoEnabled: true, showScores: false,
    mode: 'hide', threshold: 0.8, apiBase: 'http://localhost:9000'};
  const saved = await service.handle({type: 'SAVE_OPTIONS', config: legacy, keyAction: 'keep', key: ''},
    {id: extensionId, url: 'chrome-extension://' + extensionId + '/options.html', frameId: 0});
  assert.equal(saved.ok, true);
  assert.deepEqual(saved.config, {enabled: true, autoScore: true, showScores: false,
    threshold: 0.8, apiBase: 'http://localhost:9000'});
  assert.deepEqual(values.config, saved.config);
  const publicState = await service.handle({type: 'GET_PUBLIC'}, sender);
  assert.equal(publicState.config.autoScore, true);
});
