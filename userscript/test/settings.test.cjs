'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {JSDOM} = require('jsdom');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {createFixture} = require('../../browser-extension/test/fixture.cjs');
const sources = ['shared.js', 'selectors.js', 'controller.js'];
const own = ['gm-storage.js', 'client.js', 'settings-ui.js', 'main.js'];
function boot() {
  const dom = new JSDOM('<!doctype html><html><body></body></html>', {
    url: 'https://www.bilibili.com/video/BV1GJ411x7h7/', runScripts: 'outside-only'
  });
  const values = new Map();
  const requests = [];
  dom.window.GM_getValue = (key, fallback) => values.has(key) ? values.get(key) : fallback;
  dom.window.GM_setValue = (key, value) => values.set(key, value);
  dom.window.GM_registerMenuCommand = (text, fn) => { dom.window.__menu = {text, fn}; };
  dom.window.GM_xmlhttpRequest = options => { requests.push(options); return {abort() { options.onabort?.(); }}; };
  for (const file of sources) dom.window.eval(readFileSync(path.join(__dirname, '../../browser-extension/src', file), 'utf8'));
  for (const file of own) dom.window.eval(readFileSync(path.join(__dirname, '../src', file), 'utf8'));
  const fixture = createFixture(dom.window.document, {count: 2, replies: 0});
  const app = dom.window.BiliFishMain.start({document: dom.window.document, window: dom.window});
  const close = () => { app.controller.dispose(); dom.window.close(); };
  return {dom, window: dom.window, values, requests, fixture, app, close};
}
const settle = () => new Promise(resolve => setTimeout(resolve, 150));
async function waitFor(predicate, timeout = 5000) {
  const start = Date.now();
  while (Date.now() - start < timeout) {
    if (predicate()) return;
    await new Promise(resolve => setTimeout(resolve, 20));
  }
  throw new Error('waitFor timeout');
}
test('settings dialog saves inside GM storage only and applies to the page controller', async t => {
  const h = boot(); t.after(h.close);
  const {fields} = h.app.settings;
  h.app.settings.open();
  assert.equal(fields.enabled.checked, true);
  assert.equal(fields.autoScore.checked, false);
  assert.equal(fields.showScores.checked, true);
  fields.autoScore.checked = true;
  fields.showScores.checked = false;
  fields.threshold.value = '0.85';
  fields.apiBase.value = 'http://localhost:9999';
  fields.serviceKey.value = 'top-secret-key';
  fields.enabled.form.dispatchEvent(new h.window.Event('submit', {cancelable: true}));
  await settle();
  assert.equal(fields.serviceKey.value, '');
  assert.equal(h.window.document.body.textContent.includes('top-secret-key'), false);
  assert.equal(h.app.settings.status().includes('已保存'), true);
  const saved = JSON.parse(h.values.get(h.window.BiliFishStore.STATE_KEY));
  assert.equal(saved.config.autoScore, true);
  assert.equal(saved.config.showScores, false);
  assert.equal(saved.config.threshold, 0.85);
  assert.equal(saved.config.apiBase, 'http://localhost:9999');
  assert.equal(saved.serviceKey, 'top-secret-key');
  assert.equal(h.app.controller.inspect().revision, saved.revision);
  assert.equal(h.window.localStorage.length, 0);
  assert.equal(h.window.document.documentElement.outerHTML.includes('top-secret-key'), false);
});
test('saved settings survive a simulated manager restart', async t => {
  const first = boot(); t.after(first.close);
  const {fields} = first.app.settings;
  first.app.settings.open();
  fields.autoScore.checked = true;
  fields.apiBase.value = 'http://127.0.0.1:8899';
  fields.threshold.value = '0.7';
  fields.serviceKey.value = 'persisted-key';
  fields.enabled.form.dispatchEvent(new first.window.Event('submit', {cancelable: true}));
  await settle();
  const stored = JSON.stringify([...first.values.entries()]);
  const dom = new JSDOM('<!doctype html><html><body></body></html>', {
    url: 'https://www.bilibili.com/video/BV1GJ411x7h7/', runScripts: 'outside-only'
  });
  const values = new Map(JSON.parse(stored));
  dom.window.GM_getValue = (key, fallback) => values.has(key) ? values.get(key) : fallback;
  dom.window.GM_setValue = (key, value) => values.set(key, value);
  dom.window.GM_registerMenuCommand = () => {};
  dom.window.GM_xmlhttpRequest = () => ({abort() {}});
  for (const file of sources) dom.window.eval(readFileSync(path.join(__dirname, '../../browser-extension/src', file), 'utf8'));
  for (const file of own) dom.window.eval(readFileSync(path.join(__dirname, '../src', file), 'utf8'));
  createFixture(dom.window.document, {count: 1, replies: 0});
  const app = dom.window.BiliFishMain.start({document: dom.window.document, window: dom.window});
  const state = app.getState();
  assert.equal(state.config.autoScore, true);
  assert.equal(state.config.apiBase, 'http://127.0.0.1:8899');
  assert.equal(state.config.threshold, 0.7);
  assert.equal(state.serviceKey, 'persisted-key');
  app.controller.dispose(); dom.window.close();
});
test('settings changes invalidate in-flight scores and restore prior actions', async t => {
  const h = boot(); t.after(h.close);
  const {fields} = h.app.settings;
  h.app.settings.open();
  fields.serviceKey.value = 'k';
  fields.enabled.form.dispatchEvent(new h.window.Event('submit', {cancelable: true}));
  await settle();
  const record = h.app.controller.inspect().records[0];
  record.row.querySelector('[data-action="hide"]').click();
  assert.match(record.sheet.textContent, /display:none/);
  const scoring = h.app.controller.scoreRecord(record);
  assert.equal(h.requests.length, 1);
  fields.threshold.value = '0.5';
  fields.enabled.form.dispatchEvent(new h.window.Event('submit', {cancelable: true}));
  h.requests[0].onload({status: 200, responseText: JSON.stringify({results: [
    {id: record.id, p_fish: 0.99}]})});
  await scoring;
  await settle();
  const after = h.app.controller.inspect();
  assert.equal(after.running, false);
  assert.equal(after.records[0].score, null, 'stale score must not be applied');
  assert.equal(after.records[0].action, null, 'old manual actions must be restored');
});
test('malformed fields show a fixed error and keep the previous state', async t => {
  const h = boot(); t.after(h.close);
  const {fields} = h.app.settings;
  h.app.settings.open();
  const before = JSON.stringify(h.app.getState());
  fields.threshold.value = '2';
  fields.enabled.form.dispatchEvent(new h.window.Event('submit', {cancelable: true}));
  await settle();
  assert.match(h.app.settings.status(), /设置无效/);
  assert.equal(JSON.stringify(h.app.getState()), before);
});
test('automatic scoring in the userscript scores new comments and stops when disabled', async t => {
  const h = boot(); t.after(h.close);
  const {fields} = h.app.settings;
  h.app.settings.open();
  fields.autoScore.checked = true;
  fields.threshold.value = '0.9';
  fields.apiBase.value = 'http://127.0.0.1:8790';
  fields.serviceKey.value = 'auto-key';
  fields.enabled.form.dispatchEvent(new h.window.Event('submit', {cancelable: true}));
  await waitFor(() => h.requests.length === 1);
  const payload = JSON.parse(h.requests[0].data);
  assert.equal(payload.comments.length, 2);
  assert.equal(h.requests[0].headers['X-API-Key'], 'auto-key');
  h.requests[0].onload({status: 200, responseText: JSON.stringify({
    results: payload.comments.map(comment => ({id: comment.id, p_fish: 0.93}))})});
  await waitFor(() => h.app.controller.inspect().records.every(record => record.score === 0.93));
  assert.ok(h.app.controller.inspect().records.every(record => record.action === 'collapse'));
  assert.equal(h.requests.length, 1);
  const added = h.fixture.addComment({text: '自动评分的新评论'});
  await waitFor(() => h.requests.length === 2);
  const next = JSON.parse(h.requests[1].data);
  h.requests[1].onload({status: 200, responseText: JSON.stringify({
    results: next.comments.map(comment => ({id: comment.id, p_fish: 0.1}))})});
  await waitFor(() => {
    const record = h.app.controller.inspect().records.find(item => item.parsed.element === added);
    return record && record.score === 0.1;
  });
  h.app.settings.open();
  fields.autoScore.checked = false;
  fields.enabled.form.dispatchEvent(new h.window.Event('submit', {cancelable: true}));
  await settle();
  assert.ok(h.app.controller.inspect().records.every(record => record.action === null));
  const before = h.requests.length;
  h.fixture.addComment({text: '关闭后的评论'});
  await new Promise(resolve => setTimeout(resolve, 400));
  assert.equal(h.requests.length, before);
});
