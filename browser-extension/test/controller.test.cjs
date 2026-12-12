'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {harness, settle} = require('./helpers.cjs');
async function waitFor(predicate, timeout = 5000) {
  const start = Date.now();
  while (Date.now() - start < timeout) {
    if (predicate()) return;
    await new Promise(resolve => setTimeout(resolve, 20));
  }
  throw new Error('waitFor timeout');
}
const scoreAll = value => async message => ({
  ok: true, revision: message.revision,
  results: message.comments.map(comment => ({id: comment.id, p_fish: value}))
});
test('real-shaped parser discovers comments, attaches compact rows and never renders a panel', async t => {
  const h = harness({count: 2, replies: 2}); t.after(h.close);
  h.setConfig(); h.controller.sync(); h.controller.sync();
  const records = h.controller.inspect().records;
  assert.equal(records.length, 6);
  assert.equal(h.window.document.querySelector('[data-bili-fish-owned="panel"]'), null);
  for (const record of records) {
    assert.equal(record.parsed.shadow.querySelectorAll('[data-bili-fish-owned="comment-controls"]').length, 1);
    assert.deepEqual([...record.row.querySelectorAll('[data-action]')].map(button => button.dataset.action).sort(),
      ['collapse', 'hide', 'restore', 'score']);
  }
  await settle();
  h.controller.sync(); h.controller.sync();
  assert.equal(h.controller.inspect().records.length, 6);
  const added = h.fixture.addComment({text: '异步加载的合成评论'});
  await waitFor(() => h.controller.inspect().records.length === 7);
  assert.equal(added.shadowRoot.querySelectorAll('[data-bili-fish-owned="comment-controls"]').length, 1);
  assert.equal(h.messages.some(message => message.type === 'SCORE'), false);
});
test('manual hide, collapse and restore stay reversible and restore-all clears every action', t => {
  const h = harness({count: 1, replies: 1}); t.after(h.close);
  h.setConfig();
  const main = h.controller.inspect().records.find(record => !record.parsed.isReply);
  const reply = h.controller.inspect().records.find(record => record.parsed.isReply);
  const hidden = record => record.sheet.textContent.includes('display:none');
  main.row.querySelector('[data-action="hide"]').click();
  assert.equal(hidden(main), true);
  main.row.querySelector('[data-action="restore"]').click();
  assert.equal(hidden(main), false);
  reply.row.querySelector('[data-action="collapse"]').click();
  assert.equal(hidden(reply), true);
  h.controller.restoreAll();
  assert.equal(hidden(reply), false);
  assert.equal(h.fixture.unrelated.textContent, '账户与弹幕区域不应改变');
  assert.equal(h.messages.some(message => message.type === 'SCORE'), false);
});
test('automatic scoring sends one bounded batch, collapses at the threshold and deduplicates', async t => {
  const h = harness({count: 2, replies: 0, send: async message => ({
    ok: true, revision: message.revision,
    results: message.comments.map((comment, i) => ({id: comment.id, p_fish: i ? .95 : .1}))
  })}); t.after(h.close);
  h.setConfig({autoScore: true, threshold: .9});
  await waitFor(() => h.controller.inspect().records.every(record => record.score !== null));
  let [first, second] = h.controller.inspect().records;
  assert.equal(first.score, .1);
  assert.equal(second.score, .95);
  assert.equal(first.action, null);
  assert.equal(second.action, 'collapse');
  assert.equal(second.source, 'auto');
  const batches = h.messages.filter(message => message.type === 'SCORE');
  assert.equal(batches.length, 1);
  assert.equal(batches[0].comments.length, 2);
  h.controller.sync(); h.controller.sync();
  await new Promise(resolve => setTimeout(resolve, 400));
  assert.equal(h.messages.filter(message => message.type === 'SCORE').length, 1, 'same comments are never re-requested');
  const added = h.fixture.addComment({text: '新加载的合成评论'});
  await waitFor(() => h.messages.filter(message => message.type === 'SCORE').length === 2);
  await waitFor(() => {
    const record = h.controller.inspect().records.find(item => item.parsed.element === added);
    return record && record.score !== null;
  });
});
test('automatic mode stays idle until enabled and restores automatic effects when turned off', async t => {
  const h = harness({count: 1, replies: 0, send: scoreAll(.99)}); t.after(h.close);
  h.setConfig();
  await new Promise(resolve => setTimeout(resolve, 300));
  assert.equal(h.messages.some(message => message.type === 'SCORE'), false);
  h.fixture.addComment({text: '默认关闭时的评论'});
  await new Promise(resolve => setTimeout(resolve, 300));
  assert.equal(h.messages.some(message => message.type === 'SCORE'), false);
  h.setConfig({autoScore: true, threshold: .9}, 'r2');
  await waitFor(() => h.controller.inspect().records.every(record => record.score === .99));
  assert.equal(h.controller.inspect().records[0].action, 'collapse');
  h.setConfig({autoScore: false, threshold: .9}, 'r3');
  const record = h.controller.inspect().records[0];
  assert.equal(record.action, null, 'automatic collapse is restored');
  assert.equal(record.score, null, 'automatic scores are cleared');
  assert.equal(record.sheet.textContent, '');
  const before = h.messages.filter(message => message.type === 'SCORE').length;
  h.fixture.addComment({text: '关闭自动评分后的评论'});
  await new Promise(resolve => setTimeout(resolve, 400));
  assert.equal(h.messages.filter(message => message.type === 'SCORE').length, before, 'off means no new requests');
});
test('per-comment manual scoring works with automatic mode off and never collapses by itself', async t => {
  const h = harness({count: 1, replies: 0, send: scoreAll(.99)}); t.after(h.close);
  h.setConfig();
  const record = h.controller.inspect().records[0];
  await h.controller.scoreRecord(record);
  const batches = h.messages.filter(message => message.type === 'SCORE');
  assert.equal(batches.length, 1);
  assert.equal(batches[0].comments.length, 1);
  assert.equal(record.score, .99);
  assert.equal(record.action, null);
  assert.match(record.row.textContent, /模型估计 0\.990/);
});
test('the threshold boundary is inclusive and lower scores stay readable', async t => {
  const h = harness({count: 2, replies: 0, send: async message => ({
    ok: true, revision: message.revision,
    results: message.comments.map((comment, i) => ({id: comment.id, p_fish: i ? .9 : .899}))
  })}); t.after(h.close);
  h.setConfig({autoScore: true, threshold: .9});
  await waitFor(() => h.controller.inspect().records.every(record => record.score !== null));
  const [below, at] = h.controller.inspect().records;
  assert.equal(below.score, .899);
  assert.equal(below.action, null);
  assert.equal(at.score, .9);
  assert.equal(at.action, 'collapse');
});
test('many comments are covered once in bounded batches', async t => {
  const h = harness({count: 40, replies: 0, send: scoreAll(.5)}); t.after(h.close);
  h.setConfig({autoScore: true});
  await waitFor(() => h.controller.inspect().records.every(record => record.score === .5), 8000);
  const batches = h.messages.filter(message => message.type === 'SCORE');
  assert.deepEqual(batches.map(batch => batch.comments.length), [32, 8]);
  assert.equal(new Set(batches.flatMap(batch => batch.comments.map(comment => comment.id))).size, 40);
});
test('API failures stop the wave with a fixed diagnostic and are not retried automatically', async t => {
  const h = harness({count: 1, replies: 0,
    send: async () => ({ok: false, code: 'API_401', message: 'secret must not leak'})}); t.after(h.close);
  h.setConfig({autoScore: true});
  await waitFor(() => h.controller.inspect().status.includes('鉴权失败'));
  const inspected = h.controller.inspect();
  assert.equal(inspected.toast.visible, true);
  assert.equal(inspected.toast.text.includes('secret'), false);
  assert.equal(inspected.records[0].action, null);
  assert.equal(inspected.records[0].row.isConnected, true);
  await new Promise(resolve => setTimeout(resolve, 500));
  assert.equal(h.messages.filter(message => message.type === 'SCORE').length, 1);
  h.controller.sync();
  await new Promise(resolve => setTimeout(resolve, 400));
  assert.equal(h.messages.filter(message => message.type === 'SCORE').length, 1, 'failed comments are not retried');
});
test('score display is independently configurable without disabling automatic collapse', async t => {
  const h = harness({count: 1, replies: 0, send: scoreAll(.99)}); t.after(h.close);
  h.setConfig({autoScore: true, threshold: .9, showScores: false});
  await waitFor(() => h.controller.inspect().records[0].score !== null);
  let record = h.controller.inspect().records[0];
  assert.equal(record.action, 'collapse');
  assert.equal(record.row.textContent.includes('模型估计'), false);
  h.setConfig({autoScore: true, threshold: .9, showScores: true}, 'r2');
  await waitFor(() => {
    const current = h.controller.inspect().records[0];
    return current.score !== null && current.row.textContent.includes('模型估计');
  });
  record = h.controller.inspect().records[0];
  assert.equal(record.action, 'collapse');
});
test('SPA navigation clears old records and auto-scores the new page once', async t => {
  const h = harness({count: 1, replies: 0, send: scoreAll(.99)}); t.after(h.close);
  h.setConfig({autoScore: true});
  await waitFor(() => h.controller.inspect().records[0].score !== null);
  assert.equal(h.messages.filter(message => message.type === 'SCORE').length, 1);
  const oldRow = h.controller.inspect().records[0].row;
  h.window.history.pushState({}, '', '/video/BV1xx411c7mD/');
  h.controller.sync();
  await waitFor(() => h.messages.filter(message => message.type === 'SCORE').length === 2);
  assert.equal(oldRow.isConnected, false);
  assert.equal(h.controller.inspect().records.length, 1);
  assert.equal(h.controller.inspect().records[0].score, .99);
  assert.equal(h.controller.inspect().records[0].action, 'collapse');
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
test('disabling the assistant removes every owned node and stops automatic work', async t => {
  const h = harness({count: 1, replies: 0, send: scoreAll(.99)}); t.after(h.close);
  h.setConfig({autoScore: true});
  await waitFor(() => h.controller.inspect().records[0].score !== null);
  h.setConfig({enabled: false}, 'r2');
  assert.equal(h.controller.inspect().records.length, 0);
  assert.equal(h.fixture.comments[0].shadowRoot.querySelectorAll('[data-bili-fish-owned]').length, 0);
  const before = h.messages.filter(message => message.type === 'SCORE').length;
  h.fixture.addComment({text: '停用后的评论'});
  await new Promise(resolve => setTimeout(resolve, 400));
  assert.equal(h.messages.filter(message => message.type === 'SCORE').length, before);
});
