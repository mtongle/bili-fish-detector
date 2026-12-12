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
    response.end(JSON.stringify({results: body.comments.map(comment => ({id: comment.id, p_fish: .99, model: 'mock-only'}))}));
  });
});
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
    rootShadow.append(thread); document.body.append(root);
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
    assert.equal(await options.locator('#aiEnabled').isChecked(), false);
    assert.equal(await options.locator('#autoEnabled').isChecked(), false);
    assert.equal(await options.locator('#showScores').isChecked(), true);
    assert.match(await options.locator('#apiBase').inputValue(), /127\.0\.0\.1/);
    await options.locator('#apiBase').fill('http://127.0.0.1:' + apiPort);
    await options.locator('#aiEnabled').check();
    await options.locator('#autoEnabled').check();
    await options.locator('#showScores').uncheck();
    await options.locator('#mode').selectOption('hide');
    await options.locator('#threshold').fill('0.9');
    await options.locator('#serviceKey').fill('isolated-test-key');
    await options.locator('#settings button[type=submit]').click();
    await options.locator('#status').getByText(/设置已保存/).waitFor({timeout: 5000});
    assert.equal(await options.locator('#serviceKey').inputValue(), '');
    assert.equal((await options.locator('body').innerText()).includes('isolated-test-key'), false);
    const page = await browser.newPage();
    await page.route('https://www.bilibili.com/video/BV1GJ411x7h7/**', route => route.fulfill({status: 200,
      contentType: 'text/html', body: '<!doctype html><html><body><div id="unrelated">account and danmaku fixture</div></body></html>'}));
    await page.goto('https://www.bilibili.com/video/BV1GJ411x7h7/');
    await addFixture(page);
    await page.locator('[data-bili-fish-owned="comment-controls"]').first().waitFor({timeout: 10000});
    assert.equal(await page.locator('[data-bili-fish-owned="comment-controls"]').count(), 2);
    assert.equal(apiRequests, 0, 'AI must stay idle until an explicit score click');
    await page.locator('[data-bili-fish-owned="comment-controls"] [data-action="hide"]').first().click();
    await page.locator('[data-bili-fish-owned="panel"] [data-action="restore-all"]').click();
    await page.locator('[data-bili-fish-owned="comment-controls"] [data-action="collapse"]').first().click();
    assert.equal(await page.locator('#unrelated').innerText(), 'account and danmaku fixture');
    await page.locator('[data-bili-fish-owned="panel"] [data-action="score"]').click();
    await page.waitForFunction(() => document.querySelector('[data-bili-fish-owned="panel"]')?.shadowRoot?.querySelector('[role=status]')?.textContent.includes('评分完成'), null, {timeout: 10000});
    assert.equal(apiRequests, 1);
    assert.equal(apiSeen[0].key, 'isolated-test-key');
    assert.equal(apiSeen[0].body.comments.length, 2);
    assert.equal((await page.locator('body').innerText()).includes('isolated-test-key'), false);
    assert.equal(await page.locator('[data-bili-fish-owned="comment-controls"] [data-role="score"]').filter({hasText: '模型估计 0.990'}).count(), 0, 'scores stay hidden when display is disabled');
    assert.equal(await page.locator('[data-bili-fish-owned="comment-controls"] [data-action="restore"]').count(), 2, 'automatic hide still applies');
    // Re-enable score display: saving must restore old automatic actions and clear stale scores.
    await options.locator('#showScores').check();
    await options.locator('#settings button[type=submit]').click();
    await options.locator('#status').getByText(/设置已保存/).waitFor({timeout: 5000});
    await page.waitForFunction(() => !document.querySelector('[data-bili-fish-owned="comment-controls"] [data-role="score"]')?.textContent, null, {timeout: 8000});
    await page.locator('[data-bili-fish-owned="panel"] [data-action="score"]').click();
    await page.waitForFunction(() => document.querySelector('[data-bili-fish-owned="panel"]')?.shadowRoot?.querySelector('[role=status]')?.textContent.includes('评分完成'), null, {timeout: 10000});
    assert.equal(apiRequests, 2);
    assert.equal(await page.locator('[data-bili-fish-owned="comment-controls"] [data-role="score"]').filter({hasText: '模型估计 0.990'}).count(), 2);
    await page.locator('[data-bili-fish-owned="panel"] [data-action="restore-all"]').click();
    await page.reload();
    await addFixture(page);
    await page.locator('[data-bili-fish-owned="comment-controls"]').first().waitFor();
    assert.equal(apiRequests, 2, 'new navigation must not auto-score');
    await options.locator('#enabled').uncheck();
    await options.locator('#settings button[type=submit]').click();
    await page.waitForFunction(() => !document.querySelector('[data-bili-fish-owned="comment-controls"]'), null, {timeout: 8000});
    assert.equal(await page.locator('#unrelated').innerText(), 'account and danmaku fixture');
    console.log(JSON.stringify({passed: true, browser: chromium.name(), executable: chromium.executablePath(),
      isolatedProfile: tempDir, api: 'local HTTP mock protocol endpoint; no model scoring', explicitOptIn: true,
      apiRequests, discoveredSyntheticComments: 2, manualHideRestore: true, scoreIdMappingAndThreshold: true,
      scoreDisplayToggle: true, settingsRestoreOnChange: true, secretAbsentFromPage: true}, null, 2));
  } finally { await browser.close(); }
}
main().catch(error => { console.error(error); process.exitCode = 1; }).finally(() => {
  apiServer.close(); fs.rmSync(tempDir, {recursive: true, force: true});
});
