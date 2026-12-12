(function (root) {
  'use strict';
  const DEFAULTS = Object.freeze({
    enabled: true, autoScore: false, showScores: true,
    threshold: 0.9, apiBase: 'http://127.0.0.1:8790'
  });
  const CONFIG_KEYS = Object.keys(DEFAULTS);
  // 0.1 stored two switches (aiEnabled + autoEnabled) plus a mode. They are accepted only
  // for migration; the new single switch means "automatically score and collapse".
  const LEGACY_KEYS = Object.freeze(['enabled', 'aiEnabled', 'autoEnabled', 'showScores', 'mode', 'threshold', 'apiBase']);
  const BATCH_SIZE = 32;
  const TEXT_LIMIT = 600;
  const TIMEOUT_MS = 20000;
  const errors = Object.freeze({
    INVALID_MESSAGE: '请求格式不受支持。',
    INVALID_SETTINGS: '设置无效，请检查开关、阈值和本机地址。',
    INVALID_URL: '仅支持 http://127.0.0.1 或 http://localhost，可指定端口，不可含路径、账号或参数。',
    DISABLED: '请先在设置中启用评论助手，再点击评论旁的「评分」。',
    STALE: '设置或页面已改变，本次结果已丢弃，请重新点击评分。',
    NO_KEY: '尚未设置服务 API Key，请在扩展设置中填写。',
    BUSY: '本页正在评分，请等待本次完成。',
    API_TIMEOUT: '本机服务响应超时，评论保持可读；可稍后重试。',
    API_NETWORK: '无法连接本机服务。请检查服务是否启动、端口和浏览器本地网络权限。',
    API_400: '本机服务拒绝了请求格式（400）。',
    API_401: '服务鉴权失败（401），请检查服务 API Key。',
    API_413: '超过服务批量限制（413），请检查服务配置；助手每批最多 32 条。',
    API_429: '服务请求过多（429），请稍后重试。',
    API_502: '服务的嵌入模型暂不可用（502），请检查本机服务。',
    API_HTTP: '本机服务返回错误，评论保持可读；请检查服务状态。',
    API_PROTOCOL: '服务响应不符合评分协议，本次结果未使用。',
    INTERNAL: '扩展暂不可用，请刷新页面后重试。'
  });
  function fail(code) { const error = new Error(code); error.code = code; throw error; }
  function isRecord(value) {
    return value !== null && typeof value === 'object' && !Array.isArray(value);
  }
  function exactKeys(value, keys) {
    return isRecord(value) && Object.keys(value).length === keys.length &&
      keys.every(key => Object.hasOwn(value, key));
  }
  function normalizeBase(value) {
    if (typeof value !== 'string' || value !== value.trim() || value.length > 100 ||
        !/^http:\/\/(127\.0\.0\.1|localhost)(?::([0-9]{1,5}))?\/?$/.test(value)) fail('INVALID_URL');
    let url;
    try { url = new URL(value); } catch { fail('INVALID_URL'); }
    if (url.port && (Number(url.port) < 1 || Number(url.port) > 65535)) fail('INVALID_URL');
    // URL canonicalization is never used to admit alternate IP spellings or redirects.
    return url.origin;
  }
  function validThreshold(value) {
    return typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 1;
  }
  function normalizeSettings(value) {
    if (exactKeys(value, CONFIG_KEYS)) {
      if (typeof value.enabled !== 'boolean' || typeof value.autoScore !== 'boolean' ||
          typeof value.showScores !== 'boolean' || !validThreshold(value.threshold)) fail('INVALID_SETTINGS');
      return {
        enabled: value.enabled, autoScore: value.autoScore, showScores: value.showScores,
        threshold: value.threshold, apiBase: normalizeBase(value.apiBase)
      };
    }
    if (exactKeys(value, LEGACY_KEYS)) {
      if (typeof value.enabled !== 'boolean' || typeof value.aiEnabled !== 'boolean' ||
          typeof value.autoEnabled !== 'boolean' || typeof value.showScores !== 'boolean' ||
          !['score', 'collapse', 'hide'].includes(value.mode) || !validThreshold(value.threshold)) fail('INVALID_SETTINGS');
      // Migration: 0.1 only auto-processed when both switches were on and the action was not
      // "score". The new mode always collapses at the threshold; manual hide stays available.
      return {
        enabled: value.enabled,
        autoScore: value.aiEnabled && value.autoEnabled && value.mode !== 'score',
        showScores: value.showScores, threshold: value.threshold, apiBase: normalizeBase(value.apiBase)
      };
    }
    fail('INVALID_SETTINGS');
  }
  function isVideoUrl(value) {
    try {
      const url = new URL(value);
      return url.origin === 'https://www.bilibili.com' &&
        /^\/video\/(?:BV[a-zA-Z0-9]+|av[0-9]+)(?:\/|$)/.test(url.pathname);
    } catch { return false; }
  }
  function senderKind(sender, extensionId) {
    if (!sender || sender.id !== extensionId) return null;
    if (sender.tab && sender.frameId === 0 && isVideoUrl(sender.url)) return 'content';
    if (!sender.tab && sender.url === `chrome-extension://${extensionId}/options.html`) return 'options';
    // Extension options opened in a tab have a tab field on some Chromium builds.
    if (sender.url === `chrome-extension://${extensionId}/options.html` &&
        (sender.frameId === undefined || sender.frameId === 0)) return 'options';
    return null;
  }
  function validateComments(value) {
    if (!Array.isArray(value) || value.length < 1 || value.length > BATCH_SIZE) fail('INVALID_MESSAGE');
    const seen = new Set();
    return value.map(comment => {
      if (!exactKeys(comment, ['id', 'text']) || typeof comment.id !== 'string' ||
          !/^[a-zA-Z0-9_-]{1,100}$/.test(comment.id) || seen.has(comment.id) ||
          typeof comment.text !== 'string' || !comment.text.trim() ||
          Array.from(comment.text).length > TEXT_LIMIT) fail('INVALID_MESSAGE');
      seen.add(comment.id);
      return {id: comment.id, text: comment.text};
    });
  }
  function validateMessage(message, kind) {
    if (!isRecord(message) || typeof message.type !== 'string') fail('INVALID_MESSAGE');
    if (kind === 'content' && ['GET_PUBLIC', 'OPEN_OPTIONS', 'CANCEL_SCORE'].includes(message.type) &&
        exactKeys(message, ['type'])) return message;
    if (kind === 'options' && message.type === 'GET_OPTIONS' && exactKeys(message, ['type'])) return message;
    if (kind === 'content' && message.type === 'SCORE' &&
        exactKeys(message, ['type', 'revision', 'comments']) &&
        typeof message.revision === 'string' && message.revision.length > 0 && message.revision.length <= 100) {
      return {...message, comments: validateComments(message.comments)};
    }
    if (kind === 'options' && message.type === 'SAVE_OPTIONS' &&
        exactKeys(message, ['type', 'config', 'keyAction', 'key']) &&
        ['keep', 'replace', 'clear'].includes(message.keyAction) && typeof message.key === 'string' &&
        ((message.keyAction === 'replace' && /^[!-~]{1,4096}$/.test(message.key)) ||
         (message.keyAction !== 'replace' && message.key === ''))) {
      return {...message, config: normalizeSettings(message.config)};
    }
    fail('INVALID_MESSAGE');
  }
  function mapResults(payload, comments) {
    if (!isRecord(payload) || !Array.isArray(payload.results) ||
        payload.results.length !== comments.length) fail('API_PROTOCOL');
    const expected = new Set(comments.map(comment => comment.id));
    const mapped = new Map();
    for (const result of payload.results) {
      if (!isRecord(result) || typeof result.id !== 'string' || !expected.has(result.id) ||
          mapped.has(result.id) || typeof result.p_fish !== 'number' ||
          !Number.isFinite(result.p_fish) || result.p_fish < 0 || result.p_fish > 1) fail('API_PROTOCOL');
      // Never relay free-form server fields, warnings, error bodies, or model strings.
      mapped.set(result.id, {id: result.id, p_fish: result.p_fish});
    }
    return comments.map(comment => mapped.get(comment.id));
  }
  // The single automatic action is the existing collapse behavior. "hide" stays a manual choice.
  function autoAction(config, score) {
    return config.enabled && config.autoScore && Number.isFinite(score) && score >= config.threshold
      ? 'collapse' : null;
  }
  function publicError(error) {
    const code = Object.hasOwn(errors, error?.code) ? error.code : 'INTERNAL';
    return {ok: false, code, message: errors[code]};
  }
  const api = Object.freeze({DEFAULTS, CONFIG_KEYS, LEGACY_KEYS, BATCH_SIZE, TEXT_LIMIT, TIMEOUT_MS, errors, fail,
    isRecord, exactKeys, normalizeBase, normalizeSettings, isVideoUrl, senderKind,
    validateComments, validateMessage, mapResults, autoAction, publicError});
  root.BiliFishCore = api;
  if (typeof module !== 'undefined') module.exports = api;
})(globalThis);
