(function (root) {
  'use strict';
  const C = root.BiliFishCore;
  const STATE_KEY = 'biliFish.state.v1';
  const KEY_RE = /^[!-~]{1,4096}$/;
  function gmReady() {
    return typeof GM_getValue === 'function' && typeof GM_setValue === 'function';
  }
  function newRevision() {
    const c = root.crypto;
    if (c && typeof c.randomUUID === 'function') return c.randomUUID();
    return 'r-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 12);
  }
  function normalizeState(value) {
    if (!C.isRecord(value)) return null;
    let config;
    try { config = C.normalizeSettings(value.config); } catch { return null; }
    if (typeof value.revision !== 'string' || !value.revision || value.revision.length > 100) return null;
    const serviceKey = value.serviceKey;
    if (typeof serviceKey !== 'string' || (serviceKey !== '' && !KEY_RE.test(serviceKey))) return null;
    return {config, revision: value.revision, serviceKey};
  }
  function read() {
    if (!gmReady()) return null;
    const raw = GM_getValue(STATE_KEY, '');
    if (typeof raw !== 'string' || !raw) return null;
    try { return normalizeState(JSON.parse(raw)); } catch { return null; }
  }
  function write(state) {
    const normalized = normalizeState(state);
    if (!normalized) C.fail('INVALID_SETTINGS');
    GM_setValue(STATE_KEY, JSON.stringify(normalized));
    return normalized;
  }
  function ensure() {
    const state = read();
    // Re-persist migrated 0.1 state so later reads use the single-switch schema.
    return state ? write(state) : write({config: {...C.DEFAULTS}, revision: newRevision(), serviceKey: ''});
  }
  function save(input) {
    if (!C.isRecord(input)) C.fail('INVALID_SETTINGS');
    const current = ensure();
    // Reuse the exact SAVE_OPTIONS validator shared with the Chrome extension.
    let message;
    try {
      message = C.validateMessage({type: 'SAVE_OPTIONS', config: input.config,
        keyAction: input.keyAction, key: input.key}, 'options');
    } catch { C.fail('INVALID_SETTINGS'); }
    const serviceKey = message.keyAction === 'replace' ? message.key
      : message.keyAction === 'clear' ? '' : current.serviceKey;
    return write({config: message.config, revision: newRevision(), serviceKey});
  }
  const api = Object.freeze({STATE_KEY, KEY_RE, gmReady, newRevision, normalizeState, read, write, ensure, save});
  root.BiliFishStore = api;
  if (typeof module !== 'undefined') module.exports = api;
})(globalThis);
