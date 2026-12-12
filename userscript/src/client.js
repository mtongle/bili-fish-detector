(function (root) {
  'use strict';
  const C = root.BiliFishCore;
  const MAX_RESPONSE_BYTES = 128 * 1024;
  function byteLength(text) {
    try { return new TextEncoder().encode(text).byteLength; } catch { return text.length * 2; }
  }
  function headerValue(raw, name) {
    if (typeof raw !== 'string') return '';
    for (const line of raw.split(/\r?\n/)) {
      const at = line.indexOf(':');
      if (at > 0 && line.slice(0, at).trim().toLowerCase() === name) return line.slice(at + 1).trim();
    }
    return '';
  }
  // GM_xmlhttpRequest buffers the response in the manager, so the bound is enforced both
  // while streaming (onprogress) and on the final text. Only loopback origins are admitted.
  function scoreComments({apiBase, serviceKey, comments, timeoutMs = C.TIMEOUT_MS, register}) {
    return new Promise((resolve, reject) => {
      if (typeof GM_xmlhttpRequest !== 'function') { const e = new Error('INTERNAL'); e.code = 'INTERNAL'; reject(e); return; }
      let base;
      try { base = C.normalizeBase(apiBase); } catch (error) { reject(error); return; }
      let settled = false;
      let handle = null;
      let timedOut = false;
      let cancelled = false;
      let unregister = () => {};
      const finish = (fn, value) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        try { unregister(); } catch {}
        fn(value);
      };
      const fail = code => finish(reject, Object.assign(new Error(code), {code}));
      const abort = () => { cancelled = true; try { handle?.abort(); } catch {} };
      if (typeof register === 'function') unregister = register(abort) || unregister;
      const timer = setTimeout(() => { timedOut = true; try { handle?.abort(); } catch {} }, timeoutMs);
      try {
        handle = GM_xmlhttpRequest({
          method: 'POST',
          url: base + '/v1/score',
          headers: {'Content-Type': 'application/json', 'X-API-Key': serviceKey},
          data: JSON.stringify({comments}),
          timeout: timeoutMs,
          responseType: 'text',
          anonymous: true,
          redirect: 'error',
          onprogress: event => {
            if (Number(event?.loaded) > MAX_RESPONSE_BYTES) {
              // Settle first so the abort callback cannot relabel the protocol failure.
              fail('API_PROTOCOL');
              try { handle?.abort(); } catch {}
            }
          },
          onload: response => {
            const status = Number(response?.status);
            const declared = Number(headerValue(response?.responseHeaders, 'content-length'));
            if (declared > MAX_RESPONSE_BYTES) { fail('API_PROTOCOL'); return; }
            if (!(status >= 200 && status < 300)) {
              // Never parse or relay an error body.
              const code = 'API_' + status;
              fail(Object.hasOwn(C.errors, code) ? code : 'API_HTTP');
              return;
            }
            const text = typeof response.responseText === 'string' ? response.responseText : '';
            if (byteLength(text) > MAX_RESPONSE_BYTES) { fail('API_PROTOCOL'); return; }
            let payload;
            try { payload = JSON.parse(text); } catch { fail('API_PROTOCOL'); return; }
            let results;
            try { results = C.mapResults(payload, comments); } catch { fail('API_PROTOCOL'); return; }
            finish(resolve, results);
          },
          onerror: () => fail('API_NETWORK'),
          ontimeout: () => fail('API_TIMEOUT'),
          onabort: () => fail(cancelled ? 'STALE' : timedOut ? 'API_TIMEOUT' : 'API_NETWORK')
        });
      } catch { fail('API_NETWORK'); }
    });
  }
  const api = Object.freeze({MAX_RESPONSE_BYTES, scoreComments, headerValue, byteLength});
  root.BiliFishClient = api;
  if (typeof module !== 'undefined') module.exports = api;
})(globalThis);
