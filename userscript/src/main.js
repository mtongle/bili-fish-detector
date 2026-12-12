(function (root) {
  'use strict';
  const C = root.BiliFishCore;
  const Store = root.BiliFishStore;
  const Client = root.BiliFishClient;
  function start({document, window}) {
    if (!Store.gmReady()) {
      // Fail closed outside a manager; never fall back to page-visible storage.
      console.warn('[bili-fish] 未检测到 GM_getValue/GM_setValue，本脚本需要 Tampermonkey 或 Violentmonkey 等用户脚本管理器。');
      return null;
    }
    let state = Store.ensure();
    let active = null;
    let settings = null;
    const send = async message => {
      try {
        if (!C.isRecord(message) || typeof message.type !== 'string') C.fail('INVALID_MESSAGE');
        if (message.type === 'GET_PUBLIC') return {ok: true, config: {...state.config}, revision: state.revision};
        if (message.type === 'OPEN_OPTIONS') { settings.open(); return {ok: true}; }
        if (message.type === 'CANCEL_SCORE') { try { active?.abort(); } catch {} return {ok: true}; }
        if (message.type === 'SCORE') {
          const validated = C.validateMessage(message, 'content');
          if (!state.config.enabled || !state.config.aiEnabled) C.fail('DISABLED');
          if (validated.revision !== state.revision) C.fail('STALE');
          if (!state.serviceKey) C.fail('NO_KEY');
          if (active) C.fail('BUSY');
          const expected = state.revision;
          const results = await Client.scoreComments({
            apiBase: state.config.apiBase, serviceKey: state.serviceKey, comments: validated.comments,
            register: abort => {
              const token = {abort};
              active = token;
              return () => { if (active === token) active = null; };
            }
          });
          if (expected !== state.revision || !state.config.enabled || !state.config.aiEnabled) C.fail('STALE');
          return {ok: true, revision: state.revision, results};
        }
        C.fail('INVALID_MESSAGE');
      } catch (error) { return C.publicError(error); }
    };
    const controller = root.BiliFishController.createController({document, window, send});
    settings = root.BiliFishSettingsUI.createSettingsUI({
      document, store: Store,
      onSave: next => {
        state = next;
        controller.applySettings({ok: true, config: next.config, revision: next.revision});
      }
    });
    if (root.__BILI_FISH_TEST_HOOK__) root.__biliFishTest = {controller, settings, getState: () => state};
    if (typeof GM_registerMenuCommand === 'function') {
      GM_registerMenuCommand('本地评论助手：设置与隐私', () => settings.open());
    }
    controller.applySettings({ok: true, config: state.config, revision: state.revision});
    controller.sync();
    return {controller, settings, store: Store, getState: () => state};
  }
  root.BiliFishMain = {start};
  if (typeof module !== 'undefined') module.exports = root.BiliFishMain;
})(globalThis);
