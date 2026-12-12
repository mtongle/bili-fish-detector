'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');
const {createFixture} = require('../../browser-extension/test/fixture.cjs');
const root = path.resolve(__dirname, '..');
const artifact = path.join(root, 'dist', 'bili-fish-detector.user.js');
async function waitFor(predicate, timeout = 5000) {
  const start = Date.now();
  while (Date.now() - start < timeout) {
    if (predicate()) return;
    await new Promise(resolve => setTimeout(resolve, 20));
  }
  throw new Error('waitFor timeout');
}
test('build produces an installable, self-contained userscript artifact', () => {
  execFileSync('node', [path.join(root, 'scripts', 'build.cjs')], {cwd: root, stdio: 'pipe'});
  const body = readFileSync(artifact, 'utf8');
  const header = body.slice(0, body.indexOf('// ==/UserScript=='));
  assert.match(header, /^\/\/ ==UserScript==/);
  assert.match(header, /\/\/ @version\s+0\.1\.0/);
  assert.match(header, /\/\/ @match\s+https:\/\/www\.bilibili\.com\/video\/\*/);
  assert.match(header, /\/\/ @grant\s+GM_xmlhttpRequest/);
  assert.match(header, /\/\/ @connect\s+127\.0\.0\.1/);
  assert.match(header, /\/\/ @connect\s+localhost/);
  assert.match(header, /\/\/ @noframes/);
  assert.equal(/[^.\w]require\s*\(/.test(body), false);
  assert.equal(/\beval\s*\(/.test(body), false);
  assert.equal(/\bchrome\./.test(body), false);
  assert.equal(/\blocalStorage\s*[.[]|\bsessionStorage\s*[.[]/.test(body), false);
  assert.equal(/cdn\.|unpkg\.com|jsdelivr/.test(body), false);
});
test('built artifact runs end to end without a page panel and auto-scores', async t => {
  const dom = new JSDOM('<!doctype html><html><body></body></html>', {
    url: 'https://www.bilibili.com/video/BV1GJ411x7h7/', runScripts: 'outside-only', pretendToBeVisual: true
  });
  const values = new Map();
  const requests = [];
  dom.window.__BILI_FISH_TEST_HOOK__ = true;
  dom.window.GM_getValue = (key, fallback) => values.has(key) ? values.get(key) : fallback;
  dom.window.GM_setValue = (key, value) => values.set(key, value);
  dom.window.GM_registerMenuCommand = (text, fn) => { dom.window.__menu = {text, fn}; };
  dom.window.GM_xmlhttpRequest = options => {
    requests.push(options);
    return {abort() { options.onabort?.(); }};
  };
  const fixture = createFixture(dom.window.document, {count: 1, replies: 1});
  dom.window.eval(readFileSync(artifact, 'utf8'));
  await new Promise(resolve => setTimeout(resolve, 250));
  assert.equal(typeof dom.window.__menu?.fn, 'function', 'manager menu entry must be registered');
  assert.equal(dom.window.document.querySelector('[data-bili-fish-owned="panel"]'), null,
    'no persistent floating panel may be rendered');
  const app = dom.window.__biliFishTest;
  assert.ok(app, 'test hook must be exposed');
  const discovered = app.controller.inspect().records;
  assert.equal(discovered.length, 2);
  assert.ok(discovered.every(record => record.row.isConnected), 'compact rows attach inside comment shadows');
  const state = JSON.parse(values.get('biliFish.state.v1'));
  assert.equal(state.config.autoScore, false);
  dom.window.__menu.fn();
  const {fields} = app.settings;
  fields.autoScore.checked = true;
  fields.apiBase.value = 'http://127.0.0.1:8790';
  fields.serviceKey.value = 'bundle-key';
  fields.enabled.form.dispatchEvent(new dom.window.Event('submit', {cancelable: true}));
  await waitFor(() => requests.length === 1);
  assert.equal(requests[0].headers['X-API-Key'], 'bundle-key');
  const payload = JSON.parse(requests[0].data);
  assert.equal(payload.comments.length, 2);
  requests[0].onload({status: 200, responseText: JSON.stringify({
    results: payload.comments.map(comment => ({id: comment.id, p_fish: 0.91}))})});
  await waitFor(() => app.controller.inspect().records.every(record => record.score === 0.91));
  assert.ok(app.controller.inspect().records.every(record => record.action === 'collapse'));
  assert.equal(dom.window.document.documentElement.outerHTML.includes('bundle-key'), false);
  app.settings.open();
  fields.autoScore.checked = false;
  fields.enabled.form.dispatchEvent(new dom.window.Event('submit', {cancelable: true}));
  await new Promise(resolve => setTimeout(resolve, 200));
  assert.ok(app.controller.inspect().records.every(record => record.action === null));
  const before = requests.length;
  fixture.addComment({text: '关闭自动评分后的合成评论'});
  await new Promise(resolve => setTimeout(resolve, 400));
  assert.equal(requests.length, before, 'automatic mode off must not request scores');
  app.controller.dispose(); dom.window.close();
});
