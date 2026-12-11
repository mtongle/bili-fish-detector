'use strict';
const {JSDOM} = require('jsdom');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const {createFixture} = require('./fixture.cjs');
function harness({count = 2, replies = 1, send = async () => ({ok: true})} = {}) {
  const dom = new JSDOM('<!doctype html><html><body></body></html>', {
    url: 'https://www.bilibili.com/video/BV1GJ411x7h7/', runScripts: 'outside-only'
  });
  for (const file of ['shared.js', 'selectors.js', 'controller.js']) {
    dom.window.eval(readFileSync(path.join(__dirname, '../src', file), 'utf8'));
  }
  const fixture = createFixture(dom.window.document, {count, replies});
  const messages = [];
  const controller = dom.window.BiliFishController.createController({
    document: dom.window.document, window: dom.window,
    send: async message => { messages.push(message); return send(message); }
  });
  const core = dom.window.BiliFishCore;
  const setConfig = (changes = {}, revision = 'r1') => controller.applySettings({
    ok: true, revision, config: {...core.DEFAULTS, ...changes}
  });
  const close = () => { controller.dispose(); dom.window.close(); };
  return {dom, window: dom.window, fixture, controller, messages, core, setConfig, close};
}
const settle = () => new Promise(resolve => setTimeout(resolve, 140));
module.exports = {harness, settle};
