(function (root) {
  'use strict';
  const C = root.BiliFishCore || (typeof module === 'object' && module.require ? module.require('./shared.js') : null);
  const MAX_RESPONSE_BYTES = 128 * 1024;
  async function cancelResponseBody(response) {
    const body = response?.body;
    if (!body) return;
    try {
      if (typeof body.cancel === 'function') {
        await body.cancel();
        return;
      }
    } catch {}
    try {
      const reader = body.getReader?.();
      if (reader) {
        try { await reader.cancel(); } catch {}
        try { reader.releaseLock(); } catch {}
      }
    } catch {}
  }
  async function abortAndCancelResponse(controller, response) {
    try { controller?.abort(); } catch {}
    await cancelResponseBody(response);
  }
  async function readBoundedText(response) {
    const reader = response.body?.getReader?.();
    if (!reader) C.fail('API_PROTOCOL');
    const decoder = new TextDecoder('utf-8');
    let byteCount = 0;
    let text = '';
    try {
      while (true) {
        const part = await reader.read();
        if (part.done) break;
        if (!(part.value instanceof Uint8Array)) C.fail('API_PROTOCOL');
        byteCount += part.value.byteLength;
        if (byteCount > MAX_RESPONSE_BYTES) C.fail('API_PROTOCOL');
        text += decoder.decode(part.value, {stream: true});
      }
      return text + decoder.decode();
    } catch (error) {
      try { await reader.cancel(); } catch {}
      throw error;
    } finally {
      try { reader.releaseLock(); } catch {}
    }
  }
  function createService({storage, fetchImpl, extensionId, openOptions, notify = async () => {},
    makeRevision = () => crypto.randomUUID(), timeoutMs = C.TIMEOUT_MS}) {
    let config = {...C.DEFAULTS};
    let revision = '';
    let key = '';
    const active = new Map();
    const ready = (async () => {
      // Content scripts cannot read the service key, including through chrome.storage.
      await storage.setAccessLevel({accessLevel: 'TRUSTED_CONTEXTS'});
      const saved = await storage.get(['config', 'revision', 'serviceKey']);
      try { config = C.normalizeSettings(saved.config); } catch { config = {...C.DEFAULTS}; }
      revision = typeof saved.revision === 'string' ? saved.revision : makeRevision();
      key = typeof saved.serviceKey === 'string' && /^[!-~]{1,4096}$/.test(saved.serviceKey) ? saved.serviceKey : '';
      await storage.set({config, revision, serviceKey: key});
    })();
    const publicState = () => ({config: {...config}, revision});
    async function score(message, sender) {
      if (!config.enabled || !config.aiEnabled) C.fail('DISABLED');
      if (message.revision !== revision) C.fail('STALE');
      if (!key) C.fail('NO_KEY');
      const tabId = sender.tab.id;
      if (!Number.isInteger(tabId)) C.fail('INVALID_MESSAGE');
      if (active.has(tabId)) C.fail('BUSY');
      const controller = new AbortController();
      const snapshot = revision;
      const base = C.normalizeBase(config.apiBase);
      const apiKey = key;
      active.set(tabId, controller);
      let timedOut = false;
      const timer = setTimeout(() => { timedOut = true; controller.abort(); }, timeoutMs);
      try {
        const response = await fetchImpl(`${base}/v1/score`, {
          method: 'POST', headers: {'Content-Type': 'application/json', 'X-API-Key': apiKey},
          body: JSON.stringify({comments: message.comments}), signal: controller.signal,
          credentials: 'omit', redirect: 'error', cache: 'no-store', referrerPolicy: 'no-referrer'
        });
        if (!response.ok) {
          const code = `API_${response.status}`;
          await abortAndCancelResponse(controller, response);
          C.fail(Object.hasOwn(C.errors, code) ? code : 'API_HTTP');
        }
        const contentLength = Number(response.headers.get('content-length'));
        if (contentLength > MAX_RESPONSE_BYTES) {
          // Abort the network even if body.cancel rejects because the stream is locked.
          await abortAndCancelResponse(controller, response);
          C.fail('API_PROTOCOL');
        }
        const raw = await readBoundedText(response);
        let payload;
        try { payload = JSON.parse(raw); } catch { C.fail('API_PROTOCOL'); }
        const results = C.mapResults(payload, message.comments);
        if (snapshot !== revision || !config.enabled || !config.aiEnabled || controller.signal.aborted) C.fail('STALE');
        return {ok: true, revision, results};
      } catch (error) {
        // Fetch rejection or a timed-out read may leave a network operation pending.
        try { controller.abort(); } catch {}
        if (snapshot !== revision) C.fail('STALE');
        if (error?.code && Object.hasOwn(C.errors, error.code)) throw error;
        if (timedOut) C.fail('API_TIMEOUT');
        C.fail('API_NETWORK');
      } finally {
        clearTimeout(timer);
        if (active.get(tabId) === controller) active.delete(tabId);
      }
    }
    async function handle(raw, sender) {
      try {
        await ready;
        const kind = C.senderKind(sender, extensionId);
        const message = C.validateMessage(raw, kind);
        if (message.type === 'GET_PUBLIC') return {ok: true, ...publicState()};
        if (message.type === 'GET_OPTIONS') return {ok: true, ...publicState(), hasKey: !!key};
        if (message.type === 'OPEN_OPTIONS') { await openOptions(); return {ok: true}; }
        if (message.type === 'CANCEL_SCORE') {
          active.get(sender.tab.id)?.abort();
          return {ok: true};
        }
        if (message.type === 'SAVE_OPTIONS') {
          const nextKey = message.keyAction === 'replace' ? message.key : message.keyAction === 'clear' ? '' : key;
          const nextRevision = makeRevision();
          await storage.set({config: message.config, revision: nextRevision, serviceKey: nextKey});
          config = message.config; revision = nextRevision; key = nextKey;
          for (const controller of active.values()) controller.abort();
          await notify({type: 'CONFIG_CHANGED', ...publicState()}).catch(() => {});
          return {ok: true, ...publicState(), hasKey: !!key};
        }
        if (message.type === 'SCORE') return await score(message, sender);
        C.fail('INVALID_MESSAGE');
      } catch (error) { return C.publicError(error); }
    }
    return {handle, ready};
  }
  root.BiliFishBackground = {createService, readBoundedText, cancelResponseBody, abortAndCancelResponse, MAX_RESPONSE_BYTES};
  if (typeof module !== 'undefined') module.exports = {createService};
})(globalThis);
