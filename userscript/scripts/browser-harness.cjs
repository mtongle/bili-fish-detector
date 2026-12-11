'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const {chromium} = require('playwright');
const root = path.resolve(__dirname, '..');
const WORLD = 'biliFishUserscript';
const artifact = path.join(root, 'dist', 'bili-fish-detector.user.js');
function build() {
  execFileSync('node', [path.join(root, 'scripts', 'build.cjs')], {cwd: root, stdio: 'inherit'});
}
function startApi() {
  const requests = [];
  const server = http.createServer((request, response) => {
    if (request.method === 'OPTIONS') { response.writeHead(204).end(); return; }
    if (request.method !== 'POST' || request.url !== '/v1/score') { response.writeHead(404).end(); return; }
    let raw = '';
    request.setEncoding('utf8');
    request.on('data', chunk => { raw += chunk; });
    request.on('end', () => {
      const body = JSON.parse(raw);
      requests.push({key: request.headers['x-api-key'], comments: body.comments});
      // Protocol mock only: fixed synthetic probabilities, no model evaluation.
      response.writeHead(200, {'Content-Type': 'application/json'});
      response.end(JSON.stringify({results: body.comments.map(comment => ({id: comment.id, p_fish: 0.93, model: 'mock-only'}))}));
    });
  });
  return new Promise(resolve => server.listen(0, '127.0.0.1', () => resolve({server, requests, port: server.address().port})));
}
function shimSource(apiPort) {
  return `(() => {
  'use strict';
  window.__BILI_FISH_TEST_HOOK__ = true;
  const values = new Map();
  const pending = new Map();
  window.GM_getValue = (key, fallback) => values.has(key) ? values.get(key) : fallback;
  window.GM_setValue = (key, value) => { values.set(key, String(value)); };
  window.GM_registerMenuCommand = (text, fn) => { window.__biliFishMenu = {text, fn}; };
  window.__biliFishGmDispatch = (id, response) => {
    const options = pending.get(id);
    if (!options) return;
    pending.delete(id);
    if (response.error) { options.onerror && options.onerror({}); return; }
    options.onload && options.onload({status: response.status, responseText: response.text, responseHeaders: response.headers});
  };
  window.GM_xmlhttpRequest = options => {
    const id = 'req-' + Math.random().toString(36).slice(2);
    pending.set(id, options);
    try {
      window.__biliFishGmRequest(JSON.stringify({id, method: options.method, url: options.url,
        headers: options.headers || {}, data: options.data || ''}));
    } catch { pending.delete(id); options.onerror && options.onerror({}); }
    return {abort() { const entry = pending.get(id); pending.delete(id); entry && entry.onabort && entry.onabort(); }};
  };
  window.__HARNESS_API_PORT = ${apiPort};
})();`;
}
async function nodeRequest(request) {
  return new Promise(resolve => {
    let url;
    try { url = new URL(request.url); } catch { resolve({error: true}); return; }
    if (url.hostname !== '127.0.0.1' && url.hostname !== 'localhost') { resolve({error: true}); return; }
    const payload = Buffer.from(request.data || '', 'utf8');
    const req = http.request({hostname: url.hostname, port: url.port, path: url.pathname,
      method: request.method, headers: {...request.headers, 'Content-Length': payload.length}, timeout: 20000}, res => {
      let text = '';
      res.setEncoding('utf8');
      res.on('data', chunk => { text += chunk; });
      res.on('end', () => resolve({status: res.statusCode,
        headers: Object.entries(res.headers).map(([k, v]) => k + ': ' + v).join('\r\n'), text}));
    });
    req.on('timeout', () => { req.destroy(); resolve({error: true}); });
    req.on('error', () => resolve({error: true}));
    req.end(payload);
  });
}
function addFixture(page) {
  return page.evaluate(() => {
    const root = document.createElement('bili-comments');
    const rootShadow = root.attachShadow({mode: 'open'});
    const thread = document.createElement('bili-comment-thread-renderer');
    const threadShadow = thread.attachShadow({mode: 'open'});
    function comment(tag, text) {
      const element = document.createElement(tag);
      const shadow = element.attachShadow({mode: 'open'});
      const body = document.createElement('div'); body.id = 'body';
      const main = document.createElement('div'); main.id = 'main';
      const rich = document.createElement('bili-rich-text');
      const richShadow = rich.attachShadow({mode: 'open'});
      const contents = document.createElement('span'); contents.id = 'contents'; contents.textContent = text;
      richShadow.append(contents);
      const footer = document.createElement('div'); footer.id = 'footer'; footer.textContent = 'footer';
      if (tag === 'bili-comment-renderer') {
        const avatar = document.createElement('a'); avatar.id = 'user-avatar';
        const header = document.createElement('div'); header.id = 'header';
        const content = document.createElement('div'); content.id = 'content'; content.append(rich);
        main.append(header, content, footer); body.append(avatar, main);
      } else {
        const user = document.createElement('bili-comment-user-info');
        main.append(user, rich); body.append(main, footer);
      }
      shadow.append(body); element.dataset.fixtureId = text;
      return element;
    }
    threadShadow.append(comment('bili-comment-renderer', 'synthetic main comment'));
    threadShadow.append(comment('bili-comment-renderer', 'synthetic second comment'));
    rootShadow.append(thread); document.body.append(root);
  });
}
async function main({evidenceDir} = {}) {
  build();
  assert.ok(fs.existsSync(artifact), 'built artifact missing');
  const api = await startApi();
  const browser = await chromium.launch({headless: true});
  try {
  const context = await browser.newContext({ignoreHTTPSErrors: true});
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send('Page.enable');
  await cdp.send('Runtime.enable');
  await cdp.send('Runtime.addBinding', {name: '__biliFishGmRequest'});
  let userscriptContext = null;
  cdp.on('Runtime.exceptionThrown', event => {
    const details = event.exceptionDetails || {};
    console.error('[harness] exception ' + JSON.stringify({text: details.text, line: details.lineNumber, url: details.url,
      description: details.exception && details.exception.description}));
  });
  cdp.on('Runtime.executionContextCreated', event => {
    if (event.context.name === WORLD) userscriptContext = event.context.id;
  });
  cdp.on('Runtime.bindingCalled', async event => {
    if (event.name !== '__biliFishGmRequest') return;
    const request = JSON.parse(event.payload);
    const response = await nodeRequest(request);
    const expression = 'window.__biliFishGmDispatch(' + JSON.stringify(request.id) + ',' + JSON.stringify(response) + ')';
    await cdp.send('Runtime.evaluate', {expression, contextId: event.executionContextId});
  });
  const bundle = fs.readFileSync(artifact, 'utf8');
  const source = shimSource(api.port) + '\n' + bundle;
  await cdp.send('Page.addScriptToEvaluateOnNewDocument', {source, worldName: WORLD});
  await page.route('https://www.bilibili.com/video/BV1GJ411x7h7/**', route => route.fulfill({status: 200,
    contentType: 'text/html', body: '<!doctype html><html><body><div id="unrelated">account and danmaku fixture</div></body></html>'}));
  await page.goto('https://www.bilibili.com/video/BV1GJ411x7h7/');
  for (let i = 0; i < 50 && !userscriptContext; i++) await new Promise(resolve => setTimeout(resolve, 100));
  assert.ok(userscriptContext, 'userscript world was not created');
  const evalWorld = async expression => {
    const result = await cdp.send('Runtime.evaluate', {expression, contextId: userscriptContext, awaitPromise: true, returnByValue: true});
    if (result.exceptionDetails) throw new Error('userscript evaluation failed: ' + result.exceptionDetails.text);
    return result.result.value;
  };
  await addFixture(page);
  await page.locator('[data-bili-fish-owned="panel"]').first().waitFor({timeout: 15000});
  await page.locator('[data-bili-fish-owned="comment-controls"]').nth(1).waitFor({timeout: 15000});
  assert.equal(await page.locator('[data-bili-fish-owned="comment-controls"]').count(), 2);
  assert.equal(api.requests.length, 0, 'no request before explicit opt-in');
  // Settings UI is a closed shadow root in the userscript world; open it via the visible panel button.
  await page.locator('[data-bili-fish-owned="panel"] [data-action="options"]').click();
  await new Promise(resolve => setTimeout(resolve, 200));
  const hook = await evalWorld('Boolean(window.__biliFishTest && window.__biliFishTest.settings)');
  assert.equal(hook, true, 'test hook must be exposed in the isolated world');
  await evalWorld(`(() => {
    const {fields} = window.__biliFishTest.settings;
    fields.aiEnabled.checked = true;
    fields.showScores.checked = true;
    fields.apiBase.value = 'http://127.0.0.1:' + window.__HARNESS_API_PORT;
    fields.serviceKey.value = 'harness-key';
    fields.enabled.form.dispatchEvent(new Event('submit', {cancelable: true}));
  })()`);
  const savedConfig = await evalWorld('JSON.stringify(window.__biliFishTest.getState().config)');
  assert.equal(JSON.parse(savedConfig).aiEnabled, true);
  assert.equal(await evalWorld('window.__biliFishTest.getState().serviceKey'), 'harness-key');
  await page.waitForFunction(() => document.querySelector('[data-bili-fish-owned="panel"]')?.shadowRoot?.querySelector('[role=status]')?.textContent.includes('设置已更新'), null, {timeout: 8000});
  assert.equal((await page.evaluate(() => document.documentElement.outerHTML)).includes('harness-key'), false);
  assert.equal((await page.locator('body').innerText()).includes('harness-key'), false);
  await page.locator('[data-bili-fish-owned="panel"] [data-action="score"]').click();
  await page.waitForFunction(() => document.querySelector('[data-bili-fish-owned="panel"]')?.shadowRoot?.querySelector('[role=status]')?.textContent.includes('评分完成'), null, {timeout: 15000});
  assert.equal(api.requests.length, 1);
  assert.equal(api.requests[0].key, 'harness-key');
  assert.equal(api.requests[0].comments.length, 2);
  assert.equal(await page.locator('[data-bili-fish-owned="comment-controls"] [data-role="score"]').filter({hasText: '模型估计 0.930'}).count(), 2);
  // Display toggle off: scores hidden, no new request, existing manual controls intact.
  await page.locator('[data-bili-fish-owned="panel"] [data-action="options"]').click();
  await evalWorld(`(() => {
    const {fields} = window.__biliFishTest.settings;
    fields.showScores.checked = false;
    fields.enabled.form.dispatchEvent(new Event('submit', {cancelable: true}));
  })()`);
  await page.waitForFunction(() => !document.querySelector('[data-bili-fish-owned="comment-controls"] [data-role="score"]')?.textContent, null, {timeout: 8000});
  assert.equal(api.requests.length, 1, 'settings change must not re-send comments');
  assert.equal(await page.locator('[data-bili-fish-owned="comment-controls"] [data-action="collapse"]').count(), 2);
  await page.locator('[data-bili-fish-owned="comment-controls"] [data-action="hide"]').first().click();
  await page.locator('[data-bili-fish-owned="panel"] [data-action="restore-all"]').click();
  assert.equal(await page.locator('#unrelated').innerText(), 'account and danmaku fixture');
  let evidence = null;
  if (evidenceDir) {
    fs.mkdirSync(evidenceDir, {recursive: true});
    const shot = path.join(evidenceDir, 'userscript-harness.png');
    await page.screenshot({path: shot, fullPage: false});
    evidence = shot;
  }
  const summary = {passed: true, browser: chromium.name(), executable: chromium.executablePath(),
    manager: 'GM API compatibility shim in an isolated world (not a real Tampermonkey install)',
    artifact, api: 'local HTTP protocol mock; no model scoring', userscriptWorld: WORLD,
    apiRequests: api.requests.length, discoveredSyntheticComments: 2, settingsPanel: true,
    scoreDisplayToggle: true, secretAbsentFromPage: true, evidence};
  console.log(JSON.stringify(summary, null, 2));
  } finally {
    await browser.close().catch(() => {});
    api.server.close();
  }
}
main({evidenceDir: process.env.FISH_EVIDENCE_DIR || null}).catch(error => { console.error(error); process.exitCode = 1; });
