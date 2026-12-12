(function (root) {
  'use strict';
  const C = root.BiliFishCore;
  const OWN = 'data-bili-fish-owned';
  const CSS = [
    ':host{all:initial}',
    '*{box-sizing:border-box}',
    '.backdrop{position:fixed;inset:0;z-index:2147483001;display:flex;align-items:center;justify-content:center;',
    'padding:12px;background:rgba(8,18,28,.45);font:13.5px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif;color:#24364a}',
    '.backdrop[hidden]{display:none!important}',
    '.dialog{width:min(600px,100%);max-height:calc(100vh - 24px);overflow:auto;background:#fbfdff;border:1px solid #9db6ca;',
    'border-radius:10px;padding:16px 18px;box-shadow:0 18px 60px rgba(12,32,48,.35)}',
    'h1{font-size:19px;margin:0 0 2px}',
    'p{margin:4px 0 8px;overflow-wrap:anywhere}',
    '.note,.privacy{color:#526a80;font-size:12px}',
    'fieldset{border:1px solid #c2d3e0;border-radius:7px;margin:10px 0;padding:8px 10px 10px}',
    'legend{padding:0 5px;font-weight:650}',
    'label{display:block;margin:7px 0}',
    'label.check{display:flex;gap:7px;align-items:flex-start}',
    'label.check input{margin-top:3px}',
    'input:not([type=checkbox]){display:block;width:100%;margin-top:3px;padding:6px 7px;font:inherit;',
    'border:1px solid #93aec4;border-radius:5px;background:#fff;color:inherit}',
    'input[type=checkbox]{width:15px;height:15px;flex:none}',
    '.actions{display:flex;flex-wrap:wrap;gap:7px;margin-top:8px}',
    'button{font:inherit;cursor:pointer;border:1px solid #8aa7bf;border-radius:6px;background:#fff;color:#1b4666;padding:6px 11px}',
    'button.primary{background:#186ba3;border-color:#186ba3;color:#fff}',
    'button:disabled{opacity:.5;cursor:default}',
    'button:focus-visible{outline:3px solid #4d97cc;outline-offset:2px}',
    '#userscript-status{min-height:20px;font-weight:600}',
    'details{margin-top:8px;border-top:1px solid #d3dee7;padding-top:6px;font-size:12px;color:#3d566c}',
    'summary{cursor:pointer;font-weight:600}',
    'details p{margin:5px 0}',
    '@media(max-width:520px){.dialog{padding:12px}}',
    '@media(prefers-color-scheme:dark){',
    '.dialog{background:#182634;color:#e2edf6;border-color:#5d778c}',
    '.note,.privacy{color:#a9bfd0}',
    'input:not([type=checkbox]){background:#22394c;color:#f2f8ff;border-color:#5d778c}',
    'button{background:#26405a;color:#eaf4ff;border-color:#5d778c}',
    'button.primary{background:#2f86c4;border-color:#2f86c4}',
    'details{color:#b6c9d8;border-color:#3a5064}',
    '}'
  ].join('');
  function createSettingsUI({document, store, onSave, onClose = () => {}}) {
    const host = document.createElement('div');
    host.setAttribute(OWN, 'settings');
    const shadow = host.attachShadow({mode: 'closed'});
    const style = document.createElement('style');
    style.textContent = CSS;
    const backdrop = document.createElement('div');
    backdrop.className = 'backdrop';
    backdrop.hidden = true;
    const dialog = document.createElement('div');
    dialog.className = 'dialog';
    dialog.setAttribute('role', 'dialog');
    dialog.setAttribute('aria-modal', 'true');
    dialog.setAttribute('aria-label', '本地评论助手设置');
    const title = document.createElement('h1');
    title.textContent = '本地评论助手 · 设置';
    const intro = document.createElement('p');
    intro.className = 'note';
    intro.textContent = '仅在 B 站视频页提供临时折叠、隐藏与恢复；结果均为模型估计，不代表事实或平台处置。';
    const form = document.createElement('form');
    const status = document.createElement('p');
    status.id = 'userscript-status';
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    const fields = {};
    function id(name) { return 'userscript-' + name; }
    function checkbox(name, text) {
      const label = document.createElement('label');
      label.className = 'check';
      const input = document.createElement('input');
      input.type = 'checkbox'; input.id = id(name); input.name = name;
      const span = document.createElement('span'); span.textContent = text;
      label.append(input, span); fields[name] = input; return label;
    }
    function textField(name, text, attrs = {}) {
      const label = document.createElement('label');
      label.textContent = text;
      label.htmlFor = id(name);
      const input = document.createElement('input');
      input.id = id(name); input.name = name; input.type = 'text';
      Object.assign(input, attrs);
      label.append(input); fields[name] = input; return label;
    }
    function help(text, className = 'note') {
      const p = document.createElement('p'); p.className = className; p.textContent = text; return p;
    }
    const usage = document.createElement('fieldset');
    const usageLegend = document.createElement('legend'); usageLegend.textContent = '使用';
    const autoHelp = help('默认关闭。开启后，新加载的评论会自动发送到下方本机服务；分数达到阈值时折叠正文。只发送正文前 600 字和临时编号，每批最多 32 条。');
    usage.append(usageLegend,
      checkbox('enabled', '启用评论助手'),
      checkbox('autoScore', '自动评分并折叠高分评论'),
      autoHelp,
      checkbox('showScores', '在页面显示模型估计分数'),
      textField('threshold', '阈值（0–1）', {type: 'number', min: '0', max: '1', step: '0.01', required: true}),
      help('达到或超过阈值才折叠。手动恢复优先；模型估计可能出错。'));
    const service = document.createElement('fieldset');
    const serviceLegend = document.createElement('legend'); serviceLegend.textContent = '本机服务';
    const keyHelp = help('');
    service.append(serviceLegend,
      textField('apiBase', 'API 基址', {type: 'url', spellcheck: false, autocomplete: 'off', required: true}),
      help('仅允许 http://127.0.0.1 或 http://localhost，可指定端口；不支持公网地址、路径、账号或查询参数。'),
      textField('serviceKey', '服务 API Key', {type: 'password', autocomplete: 'off', maxlength: '4096', spellcheck: false, placeholder: '留空保留已保存的密钥'}),
      keyHelp,
      checkbox('clearKey', '清除已保存的服务密钥'));
    const actions = document.createElement('div');
    actions.className = 'actions';
    const save = document.createElement('button'); save.type = 'submit'; save.className = 'primary'; save.textContent = '保存设置';
    const reset = document.createElement('button'); reset.type = 'button'; reset.textContent = '填入默认设置';
    const close = document.createElement('button'); close.type = 'button'; close.textContent = '关闭';
    actions.append(save, reset, close);
    const privacyBox = document.createElement('details');
    const privacySummary = document.createElement('summary'); privacySummary.textContent = '数据与隐私';
    const privacy = document.createElement('p');
    privacy.className = 'privacy';
    privacy.textContent = '设置与密钥只写入用户脚本管理器的本地存储，不使用网页 localStorage，也不进入页面文本、消息、日志或导出。密钥只用于向本机服务发送 X-API-Key 请求头。面板运行在页面内：输入密钥时请确认当前页面可信；保存后输入框会立即清空。';
    privacyBox.append(privacySummary, privacy);
    form.append(title, intro, usage, service, actions, status, privacyBox);
    dialog.append(form);
    backdrop.append(dialog);
    shadow.append(style, backdrop);
    document.documentElement.append(host);
    let state = null;
    let lastFocus = null;
    function fill(next) {
      state = next;
      for (const name of ['enabled', 'autoScore', 'showScores']) fields[name].checked = next.config[name];
      fields.apiBase.value = next.config.apiBase;
      fields.threshold.value = String(next.config.threshold);
      fields.serviceKey.value = '';
      fields.clearKey.checked = false;
      keyHelp.textContent = next.serviceKey
        ? '服务密钥已保存，不会回显。留空保留；输入新值替换；勾选下方选项清除。'
        : '尚未保存服务密钥。填写服务的 FISH_API_KEY，不是上游嵌入服务密钥。';
    }
    function open() {
      fill(store.ensure());
      lastFocus = document.activeElement;
      backdrop.hidden = false;
      status.textContent = '自动评分默认关闭；可在评论旁手动评分。';
      fields.enabled.focus({preventScroll: true});
    }
    function closePanel() {
      backdrop.hidden = true;
      fields.serviceKey.value = '';
      if (lastFocus && typeof lastFocus.focus === 'function') {
        try { lastFocus.focus({preventScroll: true}); } catch {}
      }
      onClose();
    }
    function isOpen() { return !backdrop.hidden; }
    reset.addEventListener('click', () => {
      for (const name of ['enabled', 'autoScore', 'showScores']) fields[name].checked = C.DEFAULTS[name];
      fields.apiBase.value = C.DEFAULTS.apiBase;
      fields.threshold.value = String(C.DEFAULTS.threshold);
      fields.serviceKey.value = ''; fields.clearKey.checked = false;
      status.textContent = '已填入默认设置，点击「保存设置」后生效。已保存的服务密钥不受影响。';
    });
    close.addEventListener('click', closePanel);
    document.addEventListener('keydown', event => {
      if (isOpen() && event.key === 'Escape') { event.preventDefault(); closePanel(); }
    }, true);
    form.addEventListener('submit', event => {
      event.preventDefault();
      let typedKey = fields.serviceKey.value;
      fields.serviceKey.value = '';
      try {
        const config = C.normalizeSettings({
          enabled: fields.enabled.checked,
          autoScore: fields.autoScore.checked,
          showScores: fields.showScores.checked,
          threshold: Number(fields.threshold.value),
          apiBase: fields.apiBase.value.trim()
        });
        const keyAction = fields.clearKey.checked ? 'clear' : typedKey ? 'replace' : 'keep';
        const next = store.save({config, keyAction, key: keyAction === 'replace' ? typedKey : ''});
        typedKey = '';
        fill(next);
        status.textContent = '设置已保存，旧操作与评分已恢复；' +
          (next.config.autoScore ? '自动评分已开启。' : '自动评分已关闭，可在评论旁手动评分。');
        onSave(next);
        closePanel();
      } catch (error) {
        status.textContent = C.publicError(error).message;
      } finally { typedKey = ''; }
    });
    return {open, close: closePanel, isOpen, fields, host, status: () => status.textContent};
  }
  root.BiliFishSettingsUI = {createSettingsUI};
  if (typeof module !== 'undefined') module.exports = root.BiliFishSettingsUI;
})(globalThis);
