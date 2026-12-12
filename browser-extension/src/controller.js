(function (root) {
  'use strict';
  const C = root.BiliFishCore || (typeof module === 'object' && module.require ? module.require('./shared.js') : null);
  const D = root.BiliFishDOM || (typeof module === 'object' && module.require ? module.require('./selectors.js') : null);
  const AUTO_BATCH_DELAY = 250;
  const TOAST_MS = 5000;
  const TOAST_CSS = [
    ':host{all:initial}',
    '.toast{position:fixed;left:50%;bottom:16px;transform:translateX(-50%);z-index:2147483000;',
    'max-width:min(420px,calc(100vw - 32px));box-sizing:border-box;padding:8px 12px;border-radius:8px;',
    'background:#1f2d3a;color:#f2f7fb;font:12.5px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;',
    'box-shadow:0 8px 24px rgba(8,20,30,.28);pointer-events:none;overflow-wrap:anywhere}',
    '.toast[hidden]{display:none!important}'
  ].join('');
  function truncate(text) { return Array.from(text).slice(0, C.TEXT_LIMIT).join(''); }
  function createController({document, window = document.defaultView, send, makeId = () => window.crypto.randomUUID()}) {
    let config = {...C.DEFAULTS};
    let revision = '';
    let pageUrl = window.location.href;
    let disposed = false;
    let running = false;
    let run = 0;
    let serial = 0;
    let timer;
    let autoTimer;
    let autoQueue = [];
    let autoScored = 0;
    let lastToastAt = 0;
    let status = '正在读取扩展设置…';
    let toastText = '';
    let toastVisible = false;
    let toastTimer;
    let toastHost = null;
    let toastBox = null;
    const records = new Map();
    const observers = new Map();
    function ensureToast() {
      if (toastHost && toastHost.isConnected) return;
      toastHost = document.createElement('div');
      toastHost.setAttribute(D.OWN, 'toast');
      const shadow = toastHost.attachShadow({mode: 'open'});
      const style = document.createElement('style');
      style.textContent = TOAST_CSS;
      toastBox = document.createElement('div');
      toastBox.className = 'toast';
      toastBox.setAttribute('role', 'status');
      toastBox.setAttribute('aria-live', 'polite');
      toastBox.hidden = true;
      shadow.append(style, toastBox);
      document.documentElement.append(toastHost);
    }
    function showToast(text, ms = TOAST_MS) {
      if (disposed) return;
      ensureToast();
      toastText = text; toastVisible = true;
      toastBox.textContent = text; toastBox.hidden = false;
      if (toastTimer !== undefined) window.clearTimeout(toastTimer);
      toastTimer = window.setTimeout(() => {
        toastTimer = undefined; toastVisible = false;
        if (toastBox) toastBox.hidden = true;
      }, ms);
    }
    function removeToast() {
      if (toastTimer !== undefined) { window.clearTimeout(toastTimer); toastTimer = undefined; }
      toastVisible = false; toastText = '';
      toastHost?.remove(); toastHost = null; toastBox = null;
    }
    function setStatus(value, options = {}) {
      status = value;
      if (options.toast) showToast(value);
    }
    function button(parent, text, action, fn) {
      const b = document.createElement('button');
      b.type = 'button'; b.textContent = text; b.dataset.action = action;
      b.style.cssText = 'font:inherit;cursor:pointer;border:1px solid #98b2c9;border-radius:4px;' +
        'background:#fff;color:#214465;padding:0 6px;line-height:1.7;margin:0';
      b.addEventListener('click', fn);
      parent.append(b); return b;
    }
    function render(record) {
      const parsed = record.parsed;
      const hideSelector = record.action === 'hide' ? D.S.hide : parsed.isReply ? D.S.collapseReply : D.S.collapseMain;
      if (!record.sheet) return;
      // The only visibility changes live in an owned stylesheet, never in Bilibili attributes/styles.
      record.sheet.textContent = record.action ? hideSelector + '{display:none!important}' : '';
      if (!record.row) return;
      record.row.replaceChildren();
      const note = document.createElement('span');
      note.textContent = record.action === 'hide' ? '本助手已临时隐藏 · '
        : record.action === 'collapse' ? '本助手已折叠正文 · ' : '评论助手 · ';
      record.row.append(note);
      const score = document.createElement('span');
      score.dataset.role = 'score';
      score.textContent = Number.isFinite(record.score) && config.showScores
        ? '模型估计 ' + record.score.toFixed(3) + '（仅供参考） · ' : '';
      record.row.append(score);
      button(record.row, '折叠', 'collapse', () => {
        record.source = 'manual'; record.action = 'collapse'; render(record);
      });
      button(record.row, '隐藏', 'hide', () => {
        record.source = 'manual'; record.action = 'hide'; render(record);
      });
      button(record.row, '恢复', 'restore', () => {
        record.source = 'manual'; record.action = null; render(record);
      });
      record.scoreButton = button(record.row, record.scoring ? '评分中…' : '评分', 'score', event => {
        // A real user gesture is the consent signal for sending this comment body.
        if (!event.isTrusted) return;
        void scoreRecord(record);
      });
      record.scoreButton.title = '将本条评论正文发送到本机服务评分';
      record.scoreButton.disabled = !config.enabled || !revision || running || record.scoring ||
        !parsed.element.isConnected;
    }
    function refreshControls() {
      for (const record of records.values()) {
        if (!record.scoreButton) continue;
        record.scoreButton.disabled = !config.enabled || !revision || running || record.scoring ||
          !record.parsed.element.isConnected;
        record.scoreButton.textContent = record.scoring ? '评分中…' : '评分';
      }
    }
    function attach(record) {
      const row = document.createElement('div');
      row.setAttribute(D.OWN, 'comment-controls');
      row.setAttribute('role', 'group');
      row.setAttribute('aria-label', '本地评论助手操作');
      row.style.cssText = 'display:flex;flex-wrap:wrap;align-items:center;gap:4px;' +
        'font:12px/1.6 system-ui,sans-serif;color:var(--text2,#526a80);padding:2px 0 5px 0';
      const sheet = document.createElement('style');
      sheet.setAttribute(D.OWN, 'visibility');
      record.row = row; record.sheet = sheet;
      record.parsed.shadow.append(sheet, row);
      render(record);
    }
    function release(record) {
      record.row?.remove(); record.sheet?.remove();
      record.row = null; record.sheet = null;
    }
    function cancelAuto() {
      if (autoTimer !== undefined) { window.clearTimeout(autoTimer); autoTimer = undefined; }
      autoQueue = [];
      for (const record of records.values()) if (record.autoState === 'queued') record.autoState = 'idle';
    }
    function cancel() {
      run++; running = false;
      cancelAuto();
      void send({type: 'CANCEL_SCORE'}).catch(() => {});
    }
    function restoreAll(cancelPending = false, notify = true) {
      if (cancelPending) cancel();
      for (const record of records.values()) {
        record.action = null; record.source = null; record.score = null; record.scoring = false;
        render(record);
      }
      refreshControls();
      if (notify) setStatus('已恢复本助手的全部更改。', {toast: true});
    }
    function clearRecords() {
      for (const record of records.values()) release(record);
      records.clear();
      autoQueue = [];
    }
    function observe(target, isDocument = false) {
      if (observers.has(target)) return;
      const observer = new window.MutationObserver(mutations => {
        const relevant = mutations.some(m => {
          if (D.owned(m.target)) return false;
          const nodes = [...m.addedNodes, ...m.removedNodes];
          if (m.type === 'childList' && nodes.length && nodes.every(D.owned)) return false;
          if (!isDocument) return true;
          return nodes.some(n => n.nodeType === 1 && (n.matches(D.S.root) || n.querySelector(D.S.root)));
        });
        if (relevant) schedule();
      });
      observer.observe(target, {subtree: true, childList: true, characterData: !isDocument});
      observers.set(target, observer);
    }
    function schedule() {
      if (!disposed && timer === undefined) timer = window.setTimeout(() => { timer = undefined; sync(); }, 80);
    }
    function queueAuto() {
      if (disposed || !config.enabled || !config.autoScore || !revision) return;
      for (const record of records.values()) {
        if (record.autoState !== 'idle' || !record.parsed.element.isConnected) continue;
        record.autoState = 'queued';
        autoQueue.push(record);
      }
      scheduleAuto(0);
    }
    function scheduleAuto(delay = AUTO_BATCH_DELAY) {
      if (disposed || autoTimer !== undefined || running) return;
      if (!config.enabled || !config.autoScore || !revision || !autoQueue.length) return;
      autoTimer = window.setTimeout(() => { autoTimer = undefined; void pumpAuto(); }, delay);
    }
    async function sendBatch(batchRecords) {
      const expectedRevision = revision;
      const expectedUrl = pageUrl;
      const token = ++run;
      running = true;
      refreshControls();
      const comments = batchRecords.map(record => ({id: record.id, text: truncate(record.parsed.text)}));
      const items = batchRecords.map((record, index) => ({record, id: comments[index].id}));
      try {
        const response = await send({type: 'SCORE', revision: expectedRevision, comments});
        if (token !== run || disposed || revision !== expectedRevision ||
            window.location.href !== expectedUrl || pageUrl !== expectedUrl) return {status: 'stale'};
        if (!response || !response.ok) {
          const error = new Error('score'); error.code = response && response.code;
          return {status: 'error', error};
        }
        if (response.revision !== expectedRevision) {
          const error = new Error('STALE'); error.code = 'STALE';
          return {status: 'error', error};
        }
        let results;
        try { results = C.mapResults(response, comments); } catch (error) { return {status: 'error', error}; }
        const scores = new Map(results.map(result => [result.id, result.p_fish]));
        let applied = 0;
        for (const item of items) {
          const record = records.get(item.record.parsed.element);
          if (record !== item.record || record.id !== item.id || !record.parsed.element.isConnected) continue;
          const score = scores.get(item.id);
          if (!Number.isFinite(score)) continue;
          record.score = score;
          record.autoState = 'scored';
          const action = C.autoAction(config, record.score);
          if (action && record.source !== 'manual') { record.action = action; record.source = 'auto'; }
          render(record);
          applied++;
        }
        return {status: 'ok', applied};
      } finally {
        if (token === run) { running = false; refreshControls(); }
      }
    }
    function stopAutoWave(batch) {
      for (const record of batch) if (record.autoState === 'queued') record.autoState = 'failed';
      for (const record of autoQueue) if (record.autoState === 'queued') record.autoState = 'idle';
      autoQueue = [];
    }
    async function pumpAuto() {
      if (disposed || running || !config.enabled || !config.autoScore || !revision) return;
      const batch = [];
      while (autoQueue.length && batch.length < C.BATCH_SIZE) {
        const record = autoQueue.shift();
        if (record.autoState !== 'queued') continue;
        const current = records.get(record.parsed.element);
        if (current !== record || !record.parsed.element.isConnected) { record.autoState = 'idle'; continue; }
        batch.push(record);
      }
      if (!batch.length) return;
      try {
        const result = await sendBatch(batch);
        if (result.status === 'ok') {
          autoScored += result.applied;
          const collapsed = batch.filter(record => record.source === 'auto' && record.action === 'collapse').length;
          setStatus('自动评分：已处理 ' + result.applied + ' 条，达到阈值 ' + collapsed + ' 条已折叠。');
          if (!autoQueue.length) {
            const now = Date.now();
            if (now - lastToastAt > 8000) {
              lastToastAt = now;
              showToast('自动评分完成：本页已处理 ' + autoScored + ' 条评论。');
            }
          }
        } else if (result.status === 'error') {
          stopAutoWave(batch);
          setStatus(C.publicError(result.error).message, {toast: true});
        }
      } catch (error) {
        stopAutoWave(batch);
        setStatus(C.publicError(error).message, {toast: true});
      } finally {
        if (!disposed) scheduleAuto();
      }
    }
    async function scoreRecord(record) {
      if (disposed || running || !config.enabled || !revision) return;
      if (!record || records.get(record.parsed.element) !== record || !record.parsed.element.isConnected) return;
      record.scoring = true;
      render(record);
      try {
        const result = await sendBatch([record]);
        if (result.status === 'ok') {
          const shown = Number.isFinite(record.score) ? record.score.toFixed(3) : '—';
          setStatus('本条评分完成：模型估计 ' + shown + '（仅供参考）。');
        } else if (result.status === 'error') {
          setStatus(C.publicError(result.error).message, {toast: true});
        }
      } catch (error) {
        setStatus(C.publicError(error).message, {toast: true});
      } finally {
        record.scoring = false;
        if (record.parsed.element.isConnected) render(record);
        scheduleAuto();
      }
    }
    function sync() {
      if (disposed) return;
      if (window.location.href !== pageUrl) {
        cancel();
        clearRecords();
        pageUrl = window.location.href;
        autoScored = 0;
        setStatus('页面已切换，已恢复并清除旧页面结果。');
      }
      if (!C.isVideoUrl(pageUrl)) { clearRecords(); removeToast(); return; }
      if (!config.enabled) {
        clearRecords();
        cancelAuto();
        for (const [target, observer] of observers) {
          if (target !== document) { observer.disconnect(); observers.delete(target); }
        }
        setStatus('助手已停用，全部更改已恢复。');
        return;
      }
      const found = D.discover(document);
      const liveRoots = new Set([document, ...found.observed]);
      for (const [target, observer] of observers) {
        if (!liveRoots.has(target)) { observer.disconnect(); observers.delete(target); }
      }
      observe(document, true);
      for (const shadow of found.observed) observe(shadow);
      const seen = new Set();
      for (const parsed of found.comments) {
        seen.add(parsed.element);
        let record = records.get(parsed.element);
        if (!record) {
          record = {id: 'c-' + makeId() + '-' + (++serial), parsed, action: null, source: null,
            score: null, autoState: 'idle', scoring: false, row: null, sheet: null, scoreButton: null};
          records.set(parsed.element, record);
          attach(record);
        } else {
          const changedText = record.parsed.text !== parsed.text;
          const changedShape = record.parsed.body !== parsed.body || record.parsed.collapseTarget !== parsed.collapseTarget;
          if (changedText || changedShape || record.row?.parentNode !== parsed.shadow || record.sheet?.parentNode !== parsed.shadow) {
            release(record);
            if (changedText) {
              record.id = 'c-' + makeId() + '-' + (++serial);
              record.action = null; record.source = null; record.score = null;
              record.autoState = 'idle'; record.scoring = false;
            }
            record.parsed = parsed;
            attach(record);
          }
        }
      }
      for (const [element, record] of records) {
        if (!seen.has(element)) { release(record); records.delete(element); }
      }
      if (!running) {
        if (found.unknown) setStatus('部分评论结构不受支持（' + found.unknown + '），已跳过；原内容保持可读。');
        else if (!records.size) setStatus('尚未识别到可操作评论；等待加载，或此页面结构暂不支持。');
        else if (!revision) setStatus('正在读取扩展设置…');
        else if (status.indexOf('正在读取') === 0 || status.indexOf('尚未识别') === 0 || status.indexOf('部分评论') === 0) {
          setStatus('已识别 ' + records.size + ' 条评论。' + (config.autoScore
            ? '自动评分已开启：新评论会发送到本机服务并按阈值折叠。'
            : '自动评分已关闭；点击评论旁的「评分」可手动评分。'));
        }
      }
      refreshControls();
      queueAuto();
    }
    function applySettings(state) {
      if (!state || (!state.ok && state.type !== 'CONFIG_CHANGED')) return;
      let next;
      try { next = C.normalizeSettings(state.config); } catch { return; }
      if (typeof state.revision !== 'string') return;
      if (state.revision !== revision) {
        cancel();
        restoreAll(false, false);
        config = next;
        revision = state.revision;
        autoScored = 0;
        for (const record of records.values()) { record.autoState = 'idle'; record.scoring = false; }
        refreshControls();
        setStatus(config.enabled
          ? '设置已更新，旧操作与评分已恢复。' + (config.autoScore
            ? '自动评分已开启：新评论会自动评分并按阈值折叠。'
            : '自动评分已关闭；可在评论旁手动评分。')
          : '助手已停用，全部更改已恢复。', {toast: true});
      }
      sync();
    }
    function dispose() {
      if (disposed) return;
      cancel();
      disposed = true;
      clearRecords();
      removeToast();
      for (const observer of observers.values()) observer.disconnect();
      observers.clear();
      if (timer !== undefined) { window.clearTimeout(timer); timer = undefined; }
      if (autoTimer !== undefined) { window.clearTimeout(autoTimer); autoTimer = undefined; }
      if (toastTimer !== undefined) { window.clearTimeout(toastTimer); toastTimer = undefined; }
    }
    // Polling detects late attachShadow, which MutationObserver cannot observe directly. No comments are sent here.
    sync();
    return {sync, applySettings, scoreRecord, restoreAll, dispose,
      inspect: () => ({records: [...records.values()], running, revision, status,
        toast: {text: toastText, visible: toastVisible}, observers: observers.size,
        autoQueue: autoQueue.length, autoScored})};
  }
  root.BiliFishController = {createController, AUTO_BATCH_DELAY, TOAST_MS};
  if (typeof module !== 'undefined') module.exports = root.BiliFishController;
})(globalThis);
