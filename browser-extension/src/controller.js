(function (root) {
  'use strict';
  const C = root.BiliFishCore || (typeof module === 'object' && module.require ? module.require('./shared.js') : null);
  const D = root.BiliFishDOM || (typeof module === 'object' && module.require ? module.require('./selectors.js') : null);
  const MAX_RUN = 160;
  const UI_CSS = `
    :host{all:initial;font:13px/1.5 system-ui,sans-serif;color:#24364a}
    .panel{background:#f5fbff;border:1px solid #a9c8df;border-radius:8px;padding:8px 10px;max-width:480px;box-sizing:border-box}
    button{font:inherit;cursor:pointer;border:1px solid #98b2c9;border-radius:5px;background:white;color:#214465;padding:3px 8px;margin:3px 5px 3px 0}
    button:disabled{cursor:default;opacity:.5} button:focus-visible{outline:2px solid #1272b8}
    p{margin:3px 0;overflow-wrap:anywhere} .bar{display:flex;flex-wrap:wrap;align-items:center;gap:4px}
    @media(prefers-color-scheme:dark){.panel{background:#182632;color:#e4eef7;border-color:#60798e}button{background:#263d50;color:#e4eef7}}
  `;
  function createController({document, window = document.defaultView, send, makeId = () => window.crypto.randomUUID()}) {
    let config = {...C.DEFAULTS};
    let revision = '';
    let pageUrl = window.location.href;
    let disposed = false;
    let running = false;
    let run = 0;
    let serial = 0;
    let timer;
    let status = '正在读取扩展设置…';
    const records = new Map();
    const observers = new Map();
    const panel = document.createElement('div');
    panel.setAttribute(D.OWN, 'panel');
    // No secret or comment text enters this toolbar. A real input event is required to score.
    const ui = panel.attachShadow({mode: 'open'});
    const style = document.createElement('style');
    style.textContent = UI_CSS;
    ui.append(style);
    const box = document.createElement('div'); box.className = 'panel';
    const label = document.createElement('strong'); label.textContent = '本地评论助手';
    const state = document.createElement('p'); state.setAttribute('role', 'status'); state.setAttribute('aria-live', 'polite');
    const bar = document.createElement('div'); bar.className = 'bar';
    function button(parent, text, action, fn) {
      const b = document.createElement('button'); b.type = 'button'; b.textContent = text;
      b.dataset.action = action; b.addEventListener('click', fn); parent.append(b); return b;
    }
    const scoreButton = button(bar, '评分已加载评论', 'score', event => { if (event.isTrusted) void scoreLoaded(); });
    const restoreButton = button(bar, '一键恢复', 'restore-all', () => restoreAll(true));
    button(bar, '设置与隐私', 'options', () => { void send({type: 'OPEN_OPTIONS'}).catch(() => setStatus(C.errors.INTERNAL)); });
    box.append(label, state, bar); ui.append(box);
    panel.style.cssText = 'position:fixed;right:16px;bottom:18px;z-index:1000;max-width:calc(100vw - 32px)';
    function setStatus(value) { status = value; refreshPanel(); }
    function refreshPanel() {
      const changed = [...records.values()].filter(r => r.action).length;
      state.textContent = status;
      scoreButton.disabled = !config.enabled || !config.aiEnabled || running || !records.size;
      scoreButton.textContent = running ? '正在评分…' : `评分已加载评论（${Math.min(records.size, MAX_RUN)}）`;
      restoreButton.textContent = `一键恢复（${changed}）`;
    }
    function render(record) {
      const {parsed, row, sheet} = record;
      const hideSelector = record.action === 'hide' ? D.S.hide : parsed.isReply ? D.S.collapseReply : D.S.collapseMain;
      // The only visibility changes live in an owned stylesheet, never in Bilibili attributes/styles.
      sheet.textContent = record.action ? `${hideSelector}{display:none!important}` : '';
      row.replaceChildren();
      const note = document.createElement('span');
      note.textContent = record.action === 'hide' ? '本助手已临时隐藏 · ' : record.action === 'collapse' ? '本助手已折叠正文 · ' : '评论助手 · ';
      row.append(note);
      const score = document.createElement('span'); score.dataset.role = 'score';
      score.textContent = Number.isFinite(record.score) && config.showScores ? `模型估计 ${record.score.toFixed(3)}（仅供参考） · ` : '';
      row.append(score);
      button(row, '折叠', 'collapse', () => { record.source = 'manual'; record.action = 'collapse'; render(record); refreshPanel(); });
      button(row, '隐藏', 'hide', () => { record.source = 'manual'; record.action = 'hide'; render(record); refreshPanel(); });
      button(row, '恢复', 'restore', () => { record.source = 'manual'; record.action = null; render(record); refreshPanel(); });
    }
    function attach(record) {
      const row = document.createElement('div'); row.setAttribute(D.OWN, 'comment-controls');
      row.setAttribute('role', 'group'); row.setAttribute('aria-label', '本地评论助手操作');
      row.style.cssText = 'display:block;font:12px/1.6 system-ui,sans-serif;color:var(--text2,#526a80);padding:4px 0 6px 0';
      const sheet = document.createElement('style'); sheet.setAttribute(D.OWN, 'visibility');
      record.row = row; record.sheet = sheet;
      record.parsed.shadow.append(sheet, row); render(record);
    }
    function release(record) { record.row?.remove(); record.sheet?.remove(); }
    function cancel() { run++; running = false; void send({type: 'CANCEL_SCORE'}).catch(() => {}); }
    function restoreAll(cancelPending = false) {
      if (cancelPending) cancel();
      for (const record of records.values()) { record.action = null; record.source = null; record.score = null; render(record); }
      setStatus('已恢复本助手的全部更改。新评论只添加手动按钮，评分需要再次主动点击。');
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
    function schedule() { if (!disposed && timer === undefined) timer = window.setTimeout(() => { timer = undefined; sync(); }, 80); }
    function clearRecords() { for (const record of records.values()) release(record); records.clear(); }
    function sync() {
      if (disposed) return;
      if (window.location.href !== pageUrl) {
        cancel(); clearRecords(); pageUrl = window.location.href;
        setStatus('页面已切换，已恢复并清除旧页面结果。');
      }
      if (!C.isVideoUrl(pageUrl)) { clearRecords(); panel.remove(); return; }
      if (!panel.isConnected) document.documentElement.append(panel);
      if (!config.enabled) {
        clearRecords();
        for (const [target, observer] of observers) if (target !== document) { observer.disconnect(); observers.delete(target); }
        setStatus('助手已停用，全部更改已恢复。'); return;
      }
      const found = D.discover(document);
      const liveRoots = new Set([document, ...found.observed]);
      for (const [target, observer] of observers) if (!liveRoots.has(target)) { observer.disconnect(); observers.delete(target); }
      observe(document, true); for (const shadow of found.observed) observe(shadow);
      const seen = new Set();
      for (const parsed of found.comments) {
        seen.add(parsed.element);
        let record = records.get(parsed.element);
        if (!record) {
          record = {id: `c-${makeId()}-${++serial}`, parsed, action: null, source: null, score: null};
          records.set(parsed.element, record); attach(record);
        } else {
          const changedText = record.parsed.text !== parsed.text;
          const changedShape = record.parsed.body !== parsed.body || record.parsed.collapseTarget !== parsed.collapseTarget;
          if (changedText || changedShape || record.row.parentNode !== parsed.shadow || record.sheet.parentNode !== parsed.shadow) {
            release(record);
            if (changedText) { record.id = `c-${makeId()}-${++serial}`; record.action = null; record.source = null; record.score = null; }
            record.parsed = parsed; attach(record);
          }
        }
      }
      for (const [element, record] of records) if (!seen.has(element)) { release(record); records.delete(element); }
      if (!running) {
        if (found.unknown) setStatus(`部分评论结构不受支持（${found.unknown}），已跳过；原内容保持可读。`);
        else if (!records.size) setStatus('尚未识别到可操作评论；等待加载，或此页面结构暂不支持。');
        else if (!revision) setStatus('正在读取扩展设置…');
        else if (status.startsWith('正在读取') || status.startsWith('尚未识别') || status.startsWith('部分评论'))
          setStatus(`已识别 ${records.size} 条评论。${config.aiEnabled ? '仅主动点击评分时发送正文到本机服务。' : '模型评分已关闭，不发送评论。'}`);
      }
      refreshPanel();
    }
    function applySettings(state) {
      if (!state?.ok && state?.type !== 'CONFIG_CHANGED') return;
      let next; try { next = C.normalizeSettings(state.config); } catch { return; }
      if (typeof state.revision !== 'string') return;
      if (state.revision !== revision) {
        cancel(); restoreAll(); config = next; revision = state.revision;
        setStatus(config.enabled ? `设置已更新，旧操作与评分已恢复。模型评分${config.aiEnabled ? '已启用，仍需主动点击' : '已关闭'}。` : '助手已停用，全部更改已恢复。');
      }
      sync();
    }
    async function scoreLoaded() {
      sync();
      if (disposed || running || !config.enabled || !config.aiEnabled || !revision) return;
      const snapshot = [...records.values()].slice(0, MAX_RUN).map(record => ({record, id: record.id, text: record.parsed.text}));
      if (!snapshot.length) return;
      for (const record of records.values()) { if (record.source === 'auto') { record.action = null; record.source = null; } record.score = null; render(record); }
      const token = ++run; const expectedRevision = revision; const expectedUrl = pageUrl;
      running = true; setStatus(`正在请求本机服务，最多 ${MAX_RUN} 条，每批 ${C.BATCH_SIZE} 条…`);
      const scores = new Map();
      try {
        const isCurrentRun = () => token === run && !disposed && revision === expectedRevision &&
          window.location.href === expectedUrl && pageUrl === expectedUrl;
        const isLive = item => {
          const current = records.get(item.record.parsed.element);
          return current === item.record && current.id === item.id &&
            current.parsed.text === item.text && current.parsed.element.isConnected;
        };
        let cursor = 0;
        while (cursor < snapshot.length) {
          if (!isCurrentRun()) return;
          // Reconcile replaced/removed comments immediately before every request.
          sync();
          if (!isCurrentRun()) return;
          const candidates = snapshot.slice(cursor, cursor + C.BATCH_SIZE);
          cursor += C.BATCH_SIZE;
          const live = candidates.filter(isLive);
          if (!live.length) {
            if (!snapshot.slice(cursor).some(isLive)) break;
            continue;
          }
          const batch = live.map(item => ({id: item.id, text: Array.from(item.text).slice(0, C.TEXT_LIMIT).join('')}));
          const response = await send({type: 'SCORE', revision: expectedRevision, comments: batch});
          if (!isCurrentRun()) return;
          if (!response?.ok) { const error = new Error('score'); error.code = response?.code; throw error; }
          if (response.revision !== expectedRevision) C.fail('STALE');
          for (const result of C.mapResults(response, batch)) scores.set(result.id, result.p_fish);
        }
        sync();
        for (const item of snapshot) {
          const record = records.get(item.record.parsed.element);
          if (record !== item.record || record.id !== item.id || record.parsed.text !== item.text) continue;
          record.score = scores.get(item.id);
          const action = C.autoAction(config, record.score);
          if (action && record.source !== 'manual') { record.action = action; record.source = 'auto'; }
          render(record);
        }
        setStatus(`本次 ${snapshot.length} 条评分完成（模型估计，仅供参考）。新加载评论需再次点击评分。`);
      } catch (error) {
        if (token === run) setStatus(C.publicError(error).message);
      } finally { if (token === run) { running = false; refreshPanel(); } }
    }
    function dispose() {
      if (disposed) return;
      cancel(); disposed = true; clearRecords(); panel.remove();
      for (const observer of observers.values()) observer.disconnect();
      observers.clear(); if (timer !== undefined) window.clearTimeout(timer);
    }
    // Polling detects late attachShadow, which MutationObserver cannot observe directly. No comments are sent here.
    sync();
    return {sync, applySettings, scoreLoaded, restoreAll, dispose,
      inspect: () => ({records: [...records.values()], running, revision, status, panel, observers: observers.size})};
  }
  root.BiliFishController = {createController, MAX_RUN};
  if (typeof module !== 'undefined') module.exports = root.BiliFishController;
})(globalThis);
