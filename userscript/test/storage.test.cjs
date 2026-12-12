'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
globalThis.BiliFishCore = require('../../browser-extension/src/shared.js');
const C = globalThis.BiliFishCore;
let values;
let Store;
function fresh() {
  values = new Map();
  globalThis.GM_getValue = (key, fallback) => values.has(key) ? values.get(key) : fallback;
  globalThis.GM_setValue = (key, value) => { values.set(key, value); };
  delete require.cache[require.resolve('../src/gm-storage.js')];
  Store = require('../src/gm-storage.js');
}
test('defaults keep automatic scoring off and persist across store instances', () => {
  fresh();
  const first = Store.ensure();
  assert.deepEqual(first.config, C.DEFAULTS);
  assert.equal(first.config.autoScore, false);
  assert.equal(first.serviceKey, '');
  const again = Store.ensure();
  assert.deepEqual(again, first);
  delete require.cache[require.resolve('../src/gm-storage.js')];
  const restarted = require('../src/gm-storage.js').ensure();
  assert.deepEqual(restarted, first);
});
test('save validates through the shared SAVE_OPTIONS validator and rotates the revision', () => {
  fresh();
  const first = Store.ensure();
  const next = Store.save({config: {...C.DEFAULTS, autoScore: true, showScores: false, threshold: 0.8},
    keyAction: 'replace', key: 'service-key-1'});
  assert.notEqual(next.revision, first.revision);
  assert.equal(next.config.autoScore, true);
  assert.equal(next.serviceKey, 'service-key-1');
  assert.deepEqual(Store.read(), next);
  const kept = Store.save({config: next.config, keyAction: 'keep', key: ''});
  assert.equal(kept.serviceKey, 'service-key-1');
  assert.notEqual(kept.revision, next.revision);
  const cleared = Store.save({config: kept.config, keyAction: 'clear', key: ''});
  assert.equal(cleared.serviceKey, '');
  for (const bad of [
    {config: {...C.DEFAULTS, threshold: 2}, keyAction: 'keep', key: ''},
    {config: {...C.DEFAULTS, autoScore: 'yes'}, keyAction: 'keep', key: ''},
    {config: {...C.DEFAULTS}, keyAction: 'replace', key: 'has space'},
    {config: {...C.DEFAULTS}, keyAction: 'other', key: ''},
    {config: {...C.DEFAULTS}, keyAction: 'keep', key: 'unexpected'}
  ]) assert.throws(() => Store.save(bad), {code: 'INVALID_SETTINGS'});
});
test('legacy 0.1 state migrates while tampered state fails closed', () => {
  fresh();
  values.set(Store.STATE_KEY, JSON.stringify({
    config: {enabled: true, aiEnabled: true, autoEnabled: true, showScores: false,
      mode: 'hide', threshold: 0.85, apiBase: 'http://localhost:9000'},
    revision: 'r1', serviceKey: 'secret'
  }));
  const migrated = Store.read();
  assert.equal(migrated.config.autoScore, true);
  assert.equal(migrated.config.showScores, false);
  assert.equal(migrated.config.apiBase, 'http://localhost:9000');
  assert.equal(migrated.serviceKey, 'secret');
  values.set(Store.STATE_KEY, JSON.stringify({config: {...C.DEFAULTS, threshold: 5}, revision: 'r1', serviceKey: 'secret'}));
  assert.equal(Store.read(), null);
  values.set(Store.STATE_KEY, '{not json');
  assert.equal(Store.read(), null);
  values.set(Store.STATE_KEY, JSON.stringify({config: C.DEFAULTS, revision: '', serviceKey: ''}));
  assert.equal(Store.read(), null);
  assert.deepEqual(Store.ensure().config, C.DEFAULTS);
});
test('missing GM storage never falls back to page storage', () => {
  fresh();
  delete globalThis.GM_getValue;
  delete globalThis.GM_setValue;
  assert.equal(Store.gmReady(), false);
  assert.equal(Store.read(), null);
});
