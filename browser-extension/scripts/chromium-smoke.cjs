'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const http = require('node:http');
const {chromium} = require('playwright');
const root = path.resolve(__dirname, '..');
const extensionPath = path.join(root, 'dist', 'unpacked');
const tempDir = fs.mkdtempSync(path.join(os.tmpdir(), 'bili-fish-chromium-'));
let apiRequests = 0;
const apiSeen = [];
const apiServer = http.createServer((request, response) => {
  if (request.method !== 'POST' || request.url !== '/v1/score') { response.writeHead(404).end(); return; }
  let raw = '';
  request.setEncoding('utf8'); request.on('data', chunk => raw += chunk);
  request.on('end', () => {
    apiRequests++;
    const body = JSON.parse(raw);
    apiSeen.push({key: request.headers['x-api-key'], body});
    // Protocol mock only; it does not call or represent model scoring.
    response.writeHead(200, {'Content-Type': 'application/json'});
    response.end(JSON.stringify({results: body.comments.map(comment => ({
      id: comment.id, p_fish: /low/i.test(comment.text) ? 0.2 : 0.99, model: 'mock-only'
    }))}));
  });
});
async function waitFor(predicate, timeout = 10000) {
  const start = Date.now();
  while (Date.now() - start < timeout) {
    if (await predicate()) return;
    await new Promise(resolve => setTimeout(resolve, 25));
  }
  throw new Error('waitFor timeout');
}
function addFixture(page) {
  return page.evaluate(() => {
    const root = document.createElement('bili-comments');
    const rootShadow = root.attachShadow({mode: 'open'});
    const thread = document.createElement('bili-comment-thread-renderer');
    const threadShadow = thread.attachShadow({mode: 'open'});
    const repliesHost = document.createElement('bili-comment-replies-renderer');
    const repliesShadow = repliesHost.attachShadow({mode: 'open'});
    function comment(tag, id, text) {
      const element = document.createElement(tag);
      const shadow = element.attachShadow({mode: 'open'});
      const body = document.createElement('div'); body.id = 'body';
      const main = document.createElement('div'); main.id = 'main';
      const rich = document.createElement('bili-rich-text');
      const richShadow = rich.attachShadow({mode: 'open'});
      const contents = document.createElement('span'); contents.id = 'contents'; contents.textContent = text;
      richShadow.append(contents);
      const footer = document.createElement('div'); footer.id = 'footer'; footer.textContent = 'reply footer';
      if (tag === 'bili-comment-renderer') {
        const avatar = document.createElement('a'); avatar.id = 'user-avatar';
        const header = document.createElement('div'); header.id = 'header';
        const content = document.createElement('div'); content.id = 'content'; content.append(rich);
        main.append(header, content, footer); body.append(avatar, main);
      } else {
        const user = document.createElement('bili-comment-user-info');
        main.append(user, rich); body.append(main, footer);
      }
      shadow.append(body); element.dataset.fixtureId = id;
      return element;
    }
    threadShadow.append(comment('bili-comment-renderer', 'main-1', 'synthetic main comment'));
    threadShadow.append(repliesHost);
    repliesShadow.append(comment('bili-comment-reply-renderer', 'reply-1', 'synthetic reply comment'));
    threadShadow.append(comment('bili-comment-renderer', 'low-1', 'synthetic low comment'));
    rootShadow.append(thread); document.body.append(root);
    window.__addSyntheticComment = text => {
      const element = comment('bili-comment-renderer', 'extra-' + Date.now() + '-' + Math.random().toString(36).slice(2, 7), text);
      threadShadow.append(element);
      return true;
    };
  });
}
async function commentState(page, fixtureId) {
  return page.evaluate(id => {
    function find(node) {
      const direct = node.querySelector && node.querySelector('[data-fixture-id="' + id + '"]');
      if (direct) return direct;
      if (!node.querySelectorAll) return null;
      for (const child of node.querySelectorAll('*')) {
        if (!child.shadowRoot) continue;
        const hit = find(child.shadowRoot);
        if (hit) return hit;
      }
      return null;
    }
    const element = find(document);
    if (!element || !element.shadowRoot) return {found: false, collapsed: false, score: ''};
    const style = element.shadowRoot.querySelector('style[data-bili-fish-owned="visibility"]');
    const score = element.shadowRoot.querySelector('[data-role="score"]');
    return {found: true, collapsed: !!(style && style.textContent.includes('display:none')),
      score: score ? score.textContent : ''};
  }, fixtureId);
}
async function ownedRowCount(page) {
  return page.evaluate(() => {
    function count(node) {
      let total = node.querySelectorAll('[data-bili-fish-owned="comment-controls"]').length;
      for (const element of node.querySelectorAll('*')) if (element.shadowRoot) total += count(element.shadowRoot);
      return total;
    }
    return count(document);
  });
}
async function main() {
  assert.ok(fs.existsSync(path.join(extensionPath, 'manifest.json')), 'run npm run build first');
  await new Promise(resolve => apiServer.listen(0, '127.0.0.1', resolve));
  const apiPort = apiServer.address().port;
  const browser = await chromium.launchPersistentContext(tempDir, {
    headless: true, executablePath: chromium.executablePath(),
    args: ['--disable-extensions-except=' + extensionPath, '--load-extension=' + extensionPath,
      '--no-first-run', '--disable-default-apps']
  });
  try {
    const worker = browser.serviceWorkers()[0] || await browser.waitForEvent('serviceworker', {timeout: 15000});
    const id = new URL(worker.url()).host;
    const options = await browser.newPage();
    await options.goto('chrome-extension://' + id + '/options.html');
    await options.locator('#status').waitFor();
    assert.equal(await options.locator('#enabled').isChecked(), true);
    assert.equal(await options.locator('#autoScore').isChecked(), false);
    assert.equal(await options.locator('#showScores').isChecked(), true);
    assert.match(await options.locator('#apiBase').inputValue(), /127\.0\.0\.1/);
    await options.locator('#apiBase').fill('http://127.0.0.1:' + apiPort);
    await options.locator('#autoScore').check();
    await options.locator('#threshold').fill('0.9');
    await options.locator('#serviceKey').fill('isolated-test-key');
    await options.locator('#settings button[type=submit]').click();
    await options.locator('#status').getByText(/设置已保存/).waitFor({timeout: 5000});
    assert.equal(await options.locator('#serviceKey').inputValue(), '');
    assert.equal((await options.locator('body').innerText()).includes('isolated-test-key'), false);

    const page = await browser.newPage();
    await page.route('https://www.bilibili.com/video/**', route => route.fulfill({status: 200,
      contentType: 'text/html', body: '<!doctype html><html><body><div id="unrelated">account and danmaku fixture</div></body></html>'}));
    await page.goto('https://www.bilibili.com/video/BV1GJ411x7h7/');
    await addFixture(page);
    await page.locator('[data-bili-fish-owned="comment-controls"]').first().waitFor({timeout: 10000});
    assert.equal(await page.locator('[data-bili-fish-owned="panel"]').count(), 0, 'no persistent panel');
    assert.equal(await ownedRowCount(page), 3);
    await waitFor(() => apiRequests === 1);
    assert.equal(apiSeen[0].key, 'isolated-test-key');
    assert.equal(apiSeen[0].body.comments.length, 3);
    assert.equal((await page.locator('body').innerText()).includes('isolated-test-key'), false);
    await waitFor(async () => {
      const main = await commentState(page, 'main-1');
      const reply = await commentState(page, 'reply-1');
      const low = await commentState(page, 'low-1');
      return main.collapsed && reply.collapsed && !low.collapsed &&
        main.score.includes('0.990') && low.score.includes('0.200');
    });
    await page.evaluate(() => window.__addSyntheticComment('synthetic extra comment'));
    await waitFor(() => apiRequests === 2);
    assert.equal(apiSeen[1].body.comments.length, 1);
    await waitFor(() => page.evaluate(() => {
      function all(node, out = []) {
        for (const child of node.querySelectorAll('*')) {
          if (child.matches && child.matches('[data-fixture-id^="extra-"]')) out.push(child);
          if (child.shadowRoot) all(child.shadowRoot, out);
        }
        return out;
      }
      const elements = all(document);
      const element = elements[elements.length - 1];
      const style = element && element.shadowRoot.querySelector('style[data-bili-fish-owned="visibility"]');
      return !!(style && style.textContent.includes('display:none'));
    }));
    await new Promise(resolve => setTimeout(resolve, 800));
    assert.equal(apiRequests, 2, 'same comments are never re-requested');

    await options.locator('#autoScore').uncheck();
    await options.locator('#settings button[type=submit]').click();
    await options.locator('#status').getByText(/设置已保存/).waitFor({timeout: 5000});
    await waitFor(async () => {
      const main = await commentState(page, 'main-1');
      const reply = await commentState(page, 'reply-1');
      return !main.collapsed && !reply.collapsed && main.score === '' && reply.score === '';
    });
    const beforeManual = apiRequests;
    await page.evaluate(() => window.__addSyntheticComment('synthetic manual only comment'));
    await new Promise(resolve => setTimeout(resolve, 800));
    assert.equal(apiRequests, beforeManual, 'automatic mode off must not request');
    await page.locator('bili-comment-renderer[data-fixture-id^="extra-"]').locator('[data-action="score"]').last().click();
    await waitFor(() => apiRequests === beforeManual + 1);
    await waitFor(() => page.evaluate(() => {
      function all(node, out = []) {
        for (const child of node.querySelectorAll('*')) {
          if (child.matches && child.matches('[data-fixture-id^="extra-"]')) out.push(child);
          if (child.shadowRoot) all(child.shadowRoot, out);
        }
        return out;
      }
      const elements = all(document);
      const element = elements[elements.length - 1];
      const score = element && element.shadowRoot.querySelector('[data-role="score"]');
      const style = element && element.shadowRoot.querySelector('style[data-bili-fish-owned="visibility"]');
      return !!(score && score.textContent.includes('0.990')) && !(style && style.textContent.includes('display:none'));
    }));

    await options.locator('#autoScore').check();
    await options.locator('#settings button[type=submit]').click();
    await options.locator('#status').getByText(/设置已保存/).waitFor({timeout: 5000});
    const beforeNav = apiRequests;
    await page.goto('https://www.bilibili.com/video/BV1xx411c7mD/');
    await addFixture(page);
    await page.locator('[data-bili-fish-owned="comment-controls"]').first().waitFor({timeout: 10000});
    await waitFor(() => apiRequests > beforeNav);
    await waitFor(async () => (await commentState(page, 'main-1')).collapsed);

    await options.locator('#enabled').uncheck();
    await options.locator('#settings button[type=submit]').click();
    await options.locator('#status').getByText(/设置已保存/).waitFor({timeout: 5000});
    await waitFor(async () => (await ownedRowCount(page)) === 0);
    assert.equal(await page.locator('#unrelated').innerText(), 'account and danmaku fixture');
    console.log(JSON.stringify({passed: true, browser: chromium.name(), executable: chromium.executablePath(),
      isolatedProfile: tempDir, api: 'local HTTP mock protocol endpoint; no model scoring',
      apiRequests, discoveredSyntheticComments: 3, noPersistentPanel: true, automaticScoring: true,
      mutationObserverNewComment: true, deduplication: true, autoOffRestores: true,
      manualPerCommentScore: true, spaNavigationAutoScore: true, disableRemovesOwnedNodes: true,
      secretAbsentFromPage: true}, null, 2));
  } finally { await browser.close(); }
}
main().catch(error => { console.error(error); process.exitCode = 1; }).finally(() => {
  apiServer.close(); fs.rmSync(tempDir, {recursive: true, force: true});
});
