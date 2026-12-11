'use strict';
importScripts('shared.js', 'background-core.js');
const clients = new Set();
const service = BiliFishBackground.createService({
  storage: chrome.storage.local, fetchImpl: fetch, extensionId: chrome.runtime.id,
  openOptions: () => chrome.runtime.openOptionsPage(),
  notify: async message => {
    for (const port of clients) {
      try { port.postMessage(message); } catch { clients.delete(port); }
    }
  }
});
chrome.runtime.onConnect.addListener(port => {
  if (port.name !== 'bili-fish-config' ||
      BiliFishCore.senderKind(port.sender, chrome.runtime.id) !== 'content') {
    port.disconnect();
    return;
  }
  clients.add(port);
  port.onDisconnect.addListener(() => clients.delete(port));
});
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  service.handle(message, sender).then(sendResponse, () => sendResponse(BiliFishCore.publicError(null)));
  return true;
});
chrome.action.onClicked.addListener(() => { chrome.runtime.openOptionsPage().catch(() => {}); });
