'use strict';
// Synthetic DOM shaped from real open-shadow inspection. No Bilibili user data.
function createFixture(document, {count = 2, replies = 1} = {}) {
  const root = document.createElement('bili-comments');
  const shadow = root.attachShadow({mode: 'open'});
  const unrelated = document.createElement('div');
  unrelated.id = 'unrelated'; unrelated.textContent = '账户与弹幕区域不应改变';
  document.body.append(unrelated, root);
  let serial = 0;
  function addComment({reply = false, text, parent = shadow} = {}) {
    const element = document.createElement(reply ? 'bili-comment-reply-renderer' : 'bili-comment-renderer');
    const s = element.attachShadow({mode: 'open'});
    const body = document.createElement('div'); body.id = 'body';
    const main = document.createElement('div'); main.id = 'main';
    const footer = document.createElement('div'); footer.id = 'footer'; footer.textContent = '点赞 回复';
    const header = document.createElement(reply ? 'bili-comment-user-info' : 'div');
    if (!reply) header.id = 'header';
    header.textContent = '合成用户';
    const rich = document.createElement('bili-rich-text');
    const contents = document.createElement('span'); contents.id = 'contents';
    contents.textContent = text ?? ('合成评论 ' + ++serial);
    rich.attachShadow({mode: 'open'}).append(contents);
    const content = document.createElement('div'); content.id = 'content';
    if (reply) { main.append(header, rich); body.append(main, footer); }
    else {
      const avatar = document.createElement('a'); avatar.id = 'user-avatar';
      content.append(rich); main.append(header, content, footer); body.append(avatar, main);
    }
    s.append(body); parent.append(element);
    return element;
  }
  const comments = [];
  for (let i = 0; i < count; i++) {
    const thread = document.createElement('bili-comment-thread-renderer');
    const ts = thread.attachShadow({mode: 'open'}); shadow.append(thread);
    comments.push(addComment({parent: ts}));
    const repliesHost = document.createElement('bili-comment-replies-renderer');
    const rs = repliesHost.attachShadow({mode: 'open'}); ts.append(repliesHost);
    for (let j = 0; j < replies; j++) comments.push(addComment({reply: true, parent: rs}));
  }
  return {root, shadow, comments, addComment, unrelated};
}
module.exports = {createFixture};
