'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {harness, settle} = require('./helpers.cjs');
test('real-shaped parser discovers comments and observer sync is idempotent', async t => {
  const h = harness({count: 2, replies: 2}); t.after(h.close);
  h.setConfig(); h.controller.sync(); h.controller.sync();
  const records = h.controller.inspect().records;
  assert.equal(records.length, 6);
  assert.equal(new Set(records.map(r => r.row)).size, 6);
  assert.equal(h.fixture.shadow.querySelectorAll('[data-bili-fish-owned="panel"]').length, 0);
  for (const record of records) assert.equal(record.parsed.shadow.querySelectorAll('[data-bili-fish-owned="comment-controls"]').length, 1);
  await settle();
  h.controller.sync(); h.controller.sync();
  assert.equal(h.controller.inspect().records.length, 6);
  const added = h.fixture.addComment({text: '异步加载的合成评论'});
  await settle();
  assert.equal(h.controller.inspect().records.length, 7);
  assert.equal(added.shadowRoot.querySelectorAll('[data-bili-fish-owned="comment-controls"]').length, 1);
});
test('manual hide is reversible, restore-all restores all prior actions and leaves unrelated DOM intact', t => {
  const h = harness({count: 1, replies: 1}); t.after(h.close);
  h.setConfig();
  const main = h.controller.inspect().records.find(r => !r.parsed.isReply);
  const reply = h.controller.inspect().records.find(r => r.parsed.isReply);
  const assertHidden = (record, hidden) => {
    assert.equal(!!record.parsed.shadow.querySelector('style[data-bili-fish-owned="visibility"]')?.textContent.includes('display:none'), hidden);
  };
  main.row.querySelector('[data-action="hide"]').click();
  assertHidden(main, true);
  assert.equal(main.row.isConnected, true);
  main.row.querySelector('[data-action="restore"]').click();
  assertHidden(main, false);
  reply.row.querySelector('[data-action="collapse"]').click();
  assertHidden(reply, true);
  h.controller.inspect().panel.shadowRoot.querySelector('[data-action="restore-all"]').click();
  assertHidden(reply, false);
  assert.equal(h.fixture.unrelated.textContent, '账户与弹幕区域不应改变');
  assert.equal(h.messages.some(m => m.type === 'SCORE'), false);
});
test('scores map by comment ID, auto actions use threshold, and changed or disabled config restores old effects', async t => {
  const h = harness({count: 2, replies: 0, send: async message => ({
    ok: true, revision: message.revision,
    results: [...message.comments].reverse().map((comment, i) => ({id: comment.id, p_fish: i ? .95 : .1}))
  })}); t.after(h.close);
  h.setConfig({aiEnabled: true, autoEnabled: true, mode: 'hide', threshold: .9});
  await h.controller.scoreLoaded();
  let [first, second] = h.controller.inspect().records;
  assert.equal(h.messages.filter(m => m.type === 'SCORE').length, 1);
  assert.equal(h.messages.find(m => m.type === 'SCORE').comments.length, 2);
  assert.equal(first.score, .95);
  assert.equal(second.score, .1);
  assert.equal(first.source, 'auto');
  assert.equal(first.action, 'hide');
  assert.equal(second.action, null);
  h.setConfig({aiEnabled: true, autoEnabled: true, mode: 'hide', threshold: .99}, 'r2');
  [first, second] = h.controller.inspect().records;
  assert.equal(first.action, null);
  assert.equal(first.score, null);
  await h.controller.scoreLoaded();
  assert.equal(h.controller.inspect().records[0].action, null);
  h.setConfig({enabled: false, aiEnabled: true, autoEnabled: true, mode: 'hide', threshold: .1}, 'r3');
  assert.equal(h.controller.inspect().records.length, 0);
  assert.equal(h.fixture.comments[0].shadowRoot.querySelectorAll('[data-bili-fish-owned]').length, 0);
  assert.equal(h.messages.some(m => m.comments?.some(c => c.text === '合成评论 1')), true);
});
test('score-only mode displays estimates and never changes comment visibility', async t => {
  const h = harness({count: 1, replies: 0, send: async message => ({
    ok: true, revision: message.revision,
    results: message.comments.map(comment => ({id: comment.id, p_fish: .99}))
  })}); t.after(h.close);
  h.setConfig({aiEnabled: true, autoEnabled: true, mode: 'score', threshold: .1});
  await h.controller.scoreLoaded();
  const record = h.controller.inspect().records[0];
  assert.equal(record.action, null);
  assert.match(record.row.textContent, /模型估计 0\.990/);
});
test('explicit scoring splits loaded comments into bounded batches and maps all results', async t => {
  const h = harness({count: 40, replies: 0, send: async message => ({
    ok: true, revision: message.revision,
    results: [...message.comments].reverse().map(comment => ({id: comment.id, p_fish: .5}))
  })}); t.after(h.close);
  h.setConfig({aiEnabled: true});
  await h.controller.scoreLoaded();
  const batches = h.messages.filter(message => message.type === 'SCORE');
  assert.deepEqual(batches.map(batch => batch.comments.length), [32, 8]);
  assert.equal(new Set(batches.flatMap(batch => batch.comments.map(comment => comment.id))).size, 40);
  assert.ok(h.controller.inspect().records.every(record => record.score === .5));
});
test('pending score batches drop comments removed during an earlier delayed batch', async t => {
  const calls = [];
  let releaseFirst;
  const firstSent = new Promise(resolve => { releaseFirst = resolve; });
  const h = harness({count: 40, replies: 0, send: async message => {
    calls.push(message);
    if (calls.length === 1) await firstSent;
    return {ok: true, revision: message.revision, results: message.comments.map(comment => ({id: comment.id, p_fish: .5}))};
  }}); t.after(h.close);
  h.setConfig({aiEnabled: true});
  const scoring = h.controller.scoreLoaded();
  while (calls.length < 1) await new Promise(resolve => setTimeout(resolve, 0));
  for (const element of h.fixture.comments.slice(32)) element.remove();
  h.controller.sync();
  releaseFirst();
  await scoring;
  const scoreCalls = calls.filter(call => call.type === 'SCORE');
  assert.equal(scoreCalls.length, 1);
  assert.equal(scoreCalls.flatMap(call => call.comments).some(comment => comment.text.includes('合成评论 33')), false);
});
test('API failures leave comments readable and render only a fixed diagnostic', async t => {
  const h = harness({count: 1, replies: 0, send: async () => ({ok: false, code: 'API_401', message: 'secret must not leak'})}); t.after(h.close);
  h.setConfig({aiEnabled: true});
  const record = h.controller.inspect().records[0];
  await h.controller.scoreLoaded();
  assert.ok(record.row.isConnected);
  assert.equal(record.action, null);
  assert.match(h.controller.inspect().status, /鉴权失败/);
  assert.equal(h.controller.inspect().status.includes('secret'), false);
});
test('unknown structures fail closed and leave original content intact', t => {
  const h = harness({count: 1, replies: 0}); t.after(h.close);
  const element = h.fixture.comments[0];
  element.shadowRoot.querySelector('#body').replaceWith(h.window.document.createElement('section'));
  h.setConfig(); h.controller.sync();
  assert.equal(h.controller.inspect().records.length, 0);
  assert.match(h.controller.inspect().status, /不受支持/);
  assert.equal(h.fixture.unrelated.textContent, '账户与弹幕区域不应改变');
});
test('score display is independently configurable without disabling automatic actions', async t => {
  const h = harness({count: 1, replies: 0, send: async message => ({
    ok: true, revision: message.revision,
    results: message.comments.map(comment => ({id: comment.id, p_fish: .99}))
  })}); t.after(h.close);
  h.setConfig({aiEnabled: true, autoEnabled: true, mode: 'hide', threshold: .9, showScores: false});
  await h.controller.scoreLoaded();
  let record = h.controller.inspect().records[0];
  assert.equal(record.action, 'hide');
  assert.equal(record.row.textContent.includes('模型估计'), false);
  h.setConfig({aiEnabled: true, autoEnabled: true, mode: 'hide', threshold: .9, showScores: true}, 'r2');
  record = h.controller.inspect().records[0];
  assert.equal(record.action, null, 'changing settings restores prior automatic actions');
  await h.controller.scoreLoaded();
  record = h.controller.inspect().records[0];
  assert.match(record.row.textContent, /模型估计 0\.990/);
});
