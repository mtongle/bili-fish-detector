'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const C = require('../src/shared.js');
test('defaults keep automatic scoring off and manual controls on', () => {
  assert.equal(C.DEFAULTS.enabled, true);
  assert.equal(C.DEFAULTS.autoScore, false);
  assert.equal(C.DEFAULTS.showScores, true);
  assert.equal(C.DEFAULTS.threshold, 0.9);
  assert.equal(C.autoAction(C.DEFAULTS, 1), null);
});
test('legacy two-switch settings migrate to the single auto switch', () => {
  const legacy = {enabled: true, aiEnabled: true, autoEnabled: true, showScores: true,
    mode: 'collapse', threshold: 0.8, apiBase: 'http://localhost:9000'};
  assert.deepEqual(C.normalizeSettings(legacy),
    {enabled: true, autoScore: true, showScores: true, threshold: 0.8, apiBase: 'http://localhost:9000'});
  assert.equal(C.normalizeSettings({...legacy, mode: 'hide'}).autoScore, true);
  assert.equal(C.normalizeSettings({...legacy, mode: 'score'}).autoScore, false);
  assert.equal(C.normalizeSettings({...legacy, autoEnabled: false}).autoScore, false);
  assert.equal(C.normalizeSettings({...legacy, aiEnabled: false}).autoScore, false);
  assert.equal(C.normalizeSettings({...legacy, enabled: false}).autoScore, true);
  assert.throws(() => C.normalizeSettings({...legacy, mode: 'delete'}), {code: 'INVALID_SETTINGS'});
  assert.throws(() => C.normalizeSettings({...legacy, threshold: 2}), {code: 'INVALID_SETTINGS'});
});
test('loopback URL allowlist rejects canonicalization tricks and non-local origins', () => {
  for (const value of ['http://127.0.0.1:8790', 'http://localhost:1234/', 'http://localhost'])
    assert.equal(C.normalizeBase(value), new URL(value).origin);
  for (const value of ['https://localhost:8790', 'http://127.1', 'http://2130706433',
    'http://0x7f000001', 'http://127.0.0.2', 'http://[::1]', 'http://localhost.evil.test',
    'http://localhost@evil.test', 'http://user:pass@localhost', 'http://localhost/path',
    'http://localhost?key=secret', 'http://localhost#key', 'http://localhost:0',
    'http://localhost:65536', 'http://localhost\n', ' http://localhost', 'http://LOCALHOST',
    'http://127.0.0.1\\@example.com', 'file:///tmp/key', 'http://example.com', null])
    assert.throws(() => C.normalizeBase(value), {code: 'INVALID_URL'}, String(value));
});
test('settings exact keys, thresholds and booleans are validated', () => {
  assert.deepEqual(C.normalizeSettings({...C.DEFAULTS}), C.DEFAULTS);
  for (const changes of [{threshold: NaN}, {threshold: -1}, {threshold: 1.01},
    {threshold: '0.9'}, {autoScore: 1}, {enabled: 1}, {showScores: 'yes'},
    {showScores: undefined}, {mode: 'score'}, {serviceKey: 'secret'}, {aiEnabled: true}])
    assert.throws(() => C.normalizeSettings({...C.DEFAULTS, ...changes}), {code: 'INVALID_SETTINGS'});
});
test('automatic collapse applies only when enabled, on, and at or above the threshold', () => {
  const auto = {...C.DEFAULTS, autoScore: true, threshold: 0.9};
  assert.equal(C.autoAction(auto, 0.9), 'collapse');
  assert.equal(C.autoAction(auto, 1), 'collapse');
  assert.equal(C.autoAction(auto, 0.89), null);
  assert.equal(C.autoAction(auto, NaN), null);
  assert.equal(C.autoAction({...auto, autoScore: false}, 1), null);
  assert.equal(C.autoAction({...auto, enabled: false}, 1), null);
  assert.equal(C.autoAction({...auto, showScores: false}, 0.95), 'collapse');
});
test('sender and message validation bind to same-extension top-level video pages', () => {
  const id = 'test-extension';
  const content = {id, url: 'https://www.bilibili.com/video/BV1GJ411x7h7/', frameId: 0, tab: {id: 1}};
  assert.equal(C.senderKind(content, id), 'content');
  for (const changes of [{id: 'other'}, {frameId: 1}, {url: 'https://www.bilibili.com/'},
    {url: 'https://www.bilibili.com.evil.test/video/BV123/'}, {url: 'http://www.bilibili.com/video/BV123/'}])
    assert.equal(C.senderKind({...content, ...changes}, id), null);
  assert.equal(C.senderKind({id, url: 'chrome-extension://' + id + '/options.html', tab: {id: 2}, frameId: 0}, id), 'options');
  const message = {type: 'SCORE', revision: 'r1', comments: [{id: 'c1', text: '正文'}]};
  assert.deepEqual(C.validateMessage(message, 'content'), message);
  for (const invalid of [{...message, key: 'secret'}, {...message, revision: ''},
    {...message, comments: [{id: 'c1', text: ''}]},
    {...message, comments: [message.comments[0], message.comments[0]]},
    {...message, comments: [{id: 'c1', text: 'a'.repeat(601)}]},
    {...message, comments: Array.from({length: 33}, (_, i) => ({id: 'c' + i, text: '正文'}))},
    {type: 'SAVE_OPTIONS', config: C.DEFAULTS, keyAction: 'replace', key: 'secret'}])
    assert.throws(() => C.validateMessage(invalid, 'content'), {code: 'INVALID_MESSAGE'});
  assert.throws(() => C.validateMessage(message, 'options'));
  assert.throws(() => C.validateMessage({type: 'GET_OPTIONS'}, 'content'));
  const legacy = {enabled: true, aiEnabled: true, autoEnabled: true, showScores: false,
    mode: 'hide', threshold: 0.8, apiBase: 'http://localhost:9000'};
  const saved = C.validateMessage({type: 'SAVE_OPTIONS', config: legacy, keyAction: 'keep', key: ''}, 'options');
  assert.deepEqual(saved.config, {enabled: true, autoScore: true, showScores: false,
    threshold: 0.8, apiBase: 'http://localhost:9000'});
});
test('score mapping uses IDs and rejects missing, duplicate, unknown and invalid values', () => {
  const comments = [{id: 'a', text: '一'}, {id: 'b', text: '二'}];
  const results = [{id: 'b', p_fish: .8, model: 'ignored'}, {id: 'a', p_fish: .2}];
  assert.deepEqual(C.mapResults({results, warnings: ['ignored']}, comments), [{id: 'a', p_fish: .2}, {id: 'b', p_fish: .8}]);
  for (const invalid of [[], [results[0], results[0]], [{id: 'x', p_fish: .3}, results[0]],
    [{id: 'a', p_fish: NaN}, results[0]], [{id: 'a', p_fish: 1.01}, results[0]],
    [{id: 'a', p_fish: '0.3'}, results[0]]])
    assert.throws(() => C.mapResults({results: invalid}, comments), {code: 'API_PROTOCOL'});
});
test('errors cannot relay secrets or free-form exceptions', () => {
  assert.deepEqual(C.publicError(new Error('sensitive-key')), {ok: false, code: 'INTERNAL', message: C.errors.INTERNAL});
  assert.equal(JSON.stringify(C.publicError({code: 'API_401', message: 'sensitive-key'})).includes('sensitive-key'), false);
});
