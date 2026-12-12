(function () {
  'use strict';
  if (globalThis.__biliFishLoaded) return;
  globalThis.__biliFishLoaded = true;
  const send = message => chrome.runtime.sendMessage(message);
  const controller = BiliFishController.createController({document, window, send});
  let port; let stopped = false; let checking = false;
  function stop() {
    if (stopped) return;
    stopped = true; controller.dispose(); clearInterval(heartbeat);
    try { port?.disconnect(); } catch {}
  }
  function connect() {
    if (port || stopped) return;
    port = chrome.runtime.connect({name: 'bili-fish-config'});
    port.onMessage.addListener(message => {
      if (message?.type === 'CONFIG_CHANGED') controller.applySettings(message);
    });
    port.onDisconnect.addListener(() => { void chrome.runtime.lastError; port = null; });
  }
  async function check() {
    if (checking || stopped) return; checking = true;
    try {
      if (!chrome.runtime.id) { stop(); return; }
      connect();
      const response = await send({type: 'GET_PUBLIC'});
      if (!response?.ok) { stop(); return; }
      controller.applySettings(response); controller.sync();
    } catch { stop(); } finally { checking = false; }
  }
  const heartbeat = setInterval(check, 1500);
  window.addEventListener('pagehide', () => { controller.restoreAll(true, false); });
  window.addEventListener('pageshow', () => { void check(); });
  void check();
})();
