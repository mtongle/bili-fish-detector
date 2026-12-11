(function (root) {
  'use strict';
  const S = Object.freeze({
    root: 'bili-comments',
    traversable: 'bili-comment-thread-renderer,bili-comment-renderer,bili-comment-replies-renderer,bili-comment-reply-renderer,bili-rich-text',
    comments: 'bili-comment-renderer,bili-comment-reply-renderer',
    body: '#body', main: '#main', footer: '#footer', content: '#content', richText: 'bili-rich-text', text: '#contents',
    hide: '#body', collapseMain: '#main > #content', collapseReply: '#main > bili-rich-text'
  });
  const OWN = 'data-bili-fish-owned';
  function owned(node) {
    const element = node?.nodeType === 1 ? node : node?.parentElement;
    return !!element?.closest(`[${OWN}]`);
  }
  function readText(node) {
    if (node.nodeType === 3) return node.nodeValue;
    if (node.nodeType !== 1 || ['STYLE', 'SCRIPT', 'TEMPLATE'].includes(node.tagName) || owned(node)) return '';
    if (node.tagName === 'IMG') return node.getAttribute('alt') || '';
    if (node.tagName === 'BR') return '\n';
    return Array.from(node.childNodes, readText).join('');
  }
  function parseComment(element) {
    if (!element.matches(S.comments) || !element.shadowRoot) return null;
    const shadow = element.shadowRoot;
    const body = shadow.querySelector(S.body);
    const main = body?.querySelector(S.main);
    const footer = body?.querySelector(S.footer);
    const rich = main?.querySelector(S.richText);
    const textNode = rich?.shadowRoot?.querySelector(S.text);
    const isReply = element.localName === 'bili-comment-reply-renderer';
    const collapseTarget = isReply ? rich : main?.querySelector(S.content);
    // Require the entire observed shape. Never target arbitrary .text or .reply elements.
    if (!body || !main || !footer || !rich || !textNode || !collapseTarget ||
        body.parentNode !== shadow || main.parentElement !== body ||
        footer.parentElement !== (isReply ? body : main) ||
        collapseTarget.parentElement !== main ||
        (!isReply && rich.parentElement !== collapseTarget)) return null;
    const text = readText(textNode).trim();
    if (!text) return null;
    return {element, shadow, body, collapseTarget, text, isReply};
  }
  function discover(document) {
    const roots = Array.from(document.querySelectorAll(S.root));
    const observed = new Set();
    const comments = [];
    const seen = new Set();
    let unknown = 0;
    function walk(shadow) {
      if (!shadow || observed.has(shadow)) return;
      observed.add(shadow);
      for (const element of shadow.querySelectorAll(S.traversable)) {
        if (element.matches(S.comments)) {
          const parsed = parseComment(element);
          if (parsed && !seen.has(element)) { seen.add(element); comments.push(parsed); }
          else if (!parsed) unknown++;
        }
        if (element.shadowRoot) walk(element.shadowRoot);
      }
    }
    for (const element of roots) {
      if (!element.shadowRoot) unknown++;
      else walk(element.shadowRoot);
    }
    return {roots, observed, comments, unknown};
  }
  const api = {S, OWN, owned, readText, parseComment, discover};
  root.BiliFishDOM = api;
  if (typeof module !== 'undefined') module.exports = api;
})(globalThis);
