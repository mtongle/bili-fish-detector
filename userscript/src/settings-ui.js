(function (root) {
  'use strict';
  const C = root.BiliFishCore;
  const OWN = 'data-bili-fish-owned';
  const CSS = `
    :host{all:initial}
    *{box-sizing:border-box}
    .backdrop{position:fixed;inset:0;z-index:2147483001;display:flex;align-items:center;justify-content:center;
      padding:16px;background:rgba(8,18,28,.45);font:14px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif;color:#24364a}
    .backdrop[hidden]{display:none!important}
    .dialog{width:min(680px,100%);max-height:calc(100vh - 32px);overflow:auto;background:#fbfdff;border:1px solid #9db6ca;
      border-radius:12px;padding:20px 22px;box-shadow:0 18px 60px rgba(12,32,48,.35)}
    h1{font-size:20px;margin:0 0 4px}
    h2{font-size:15px;margin:0 0 8px}
    p{margin:6px 0 10px;overflow-wrap:anywhere}
    .note,.privacy{color:#526a80;font-size:12.5px}
    fieldset{border:1px solid #c2d3e0;border-radius:8px;margin:14px 0;padding:12px 14px}
    legend{padding:0 6px;font-weight:650}
    label{display:block;margin:9px 0}
    label.check{display:flex;gap:8px;align-items:flex-start}
    label.check input{margin-top:3px}
    input:not([type=checkbox]),select{display:block;width:100%;margin-top:4px;padding:7px 8px;font:inherit;
      border:1px solid #93aec4;border-radius:5px;background:#fff;color:inherit}
    input[type=checkbox]{width:16px;height:16px;flex:none}
    .fields{display:grid;grid-template-columns:1.4fr 1fr;gap:12px}
    .actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:6px}
    button{font:inherit;cursor:pointer;border:1px solid #8aa7bf;border-radius:6px;background:#fff;color:#1b4666;padding:7px 13px}
    button.primary{background:#186ba3;border-color:#186ba3;color:#fff}
    button:disabled{opacity:.5;cursor:default}
    button:focus-visible{outline:3px solid #4d97cc;outline-offset:2px}
    #userscript-status{min-height:22px;font-weight:600}
    @media(max-width:560px){.fields{grid-template-columns:1fr}.dialog{padding:16px}}
    @media(prefers-color-scheme:dark){
      .dialog{background:#182634;color:#e2edf6;border-color:#5d778c}
      .note,.privacy{color:#a9bfd0}
      input:not([type=checkbox]),select{background:#22394c;color:#f2f8ff;border-color:#5d778c}
      button{background:#26405a;color:#eaf4ff;border-color:#5d778c}
      button.primary{background:#2f86c4;border-color:#2f86c4}
    }`;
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
    intro.textContent = '仅在 B 站视频页提供临时折叠、隐藏与恢复；模型评分默认关闭，结果均为模型估计，不代表事实或平台处置。';
    const form = document.createElement('form');
    form.noValidate = false;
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
    function selectField(name, text, options) {
      const label = document.createElement('label');
      label.textContent = text; label.htmlFor = id(name);
      const select = document.createElement('select');
      select.id = id(name); select.name = name;
      for (const [value, caption] of options) {
        const option = document.createElement('option');
        option.value = value; option.textContent = caption; select.append(option);
      }
      label.append(select); fields[name] = select; return label;
    }
    const usage = document.createElement('fieldset');
    const usageLegend = document.createElement('legend'); usageLegend.textContent = '使用与主动评分';
    const consent = document.createElement('p');
    consent.className = 'note';
    consent.textContent = '启用评分后，仍需在视频页点击「评分已加载评论」才会发送正文。每条仅发送前 600 字与临时编号，每次最多 160 条，每批 32 条；新加载评论不会自动发送。';
    usage.append(usageLegend,
      checkbox('enabled', '启用评论助手（手动折叠、隐藏与恢复）'),
      checkbox('aiEnabled', '允许主动请求本机模型评分'),
      consent,
      checkbox('showScores', '在页面显示模型估计分数（可单独关闭，不影响自动处理）'),
      checkbox('autoEnabled', '允许按阈值自动处理本次评分结果（默认关闭）'));
    const fieldsRow = document.createElement('div');
    fieldsRow.className = 'fields';
    fieldsRow.append(
      selectField('mode', '达到阈值时的处理方式', [['score', '不自动处理'], ['collapse', '折叠正文'], ['hide', '临时隐藏']]),
      textField('threshold', '阈值（0–1）', {type: 'number', min: '0', max: '1', step: '0.01', required: true}));
    usage.append(fieldsRow);
    const service = document.createElement('fieldset');
    const serviceLegend = document.createElement('legend'); serviceLegend.textContent = '本机服务';
    const baseHelp = document.createElement('p');
    baseHelp.className = 'note';
    baseHelp.textContent = '默认 http://127.0.0.1:8790。仅允许 http://127.0.0.1 或 http://localhost，可指定端口；不支持公网地址、路径、账号或查询参数，以免把服务密钥发送到不受信任的来源。';
    const keyHelp = document.createElement('p');
    keyHelp.className = 'note';
    keyHelp.textContent = '填写服务的 FISH_API_KEY，不是上游嵌入服务密钥。已保存的密钥不会回显；留空表示保留。';
    service.append(serviceLegend,
      textField('apiBase', 'API 基址', {type: 'url', spellcheck: false, autocomplete: 'off', required: true}),
      baseHelp,
      textField('serviceKey', '服务 API Key', {type: 'password', autocomplete: 'off', maxlength: '4096', spellcheck: false, placeholder: '留空保留已保存的密钥'}),
      keyHelp,
      checkbox('clearKey', '清除已保存的服务密钥'));
    const actions = document.createElement('div');
    actions.className = 'actions';
    const save = document.createElement('button'); save.type = 'submit'; save.className = 'primary'; save.textContent = '保存设置并恢复旧操作';
    const reset = document.createElement('button'); reset.type = 'button'; reset.textContent = '填入默认设置';
    const close = document.createElement('button'); close.type = 'button'; close.textContent = '关闭';
    actions.append(save, reset, close);
    const privacy = document.createElement('p');
    privacy.className = 'privacy';
    privacy.textContent = '设置与密钥只写入用户脚本管理器的本地存储，不使用网页 localStorage，也不进入页面文本、消息、日志或导出。密钥只用于向下方本机服务发送 X-API-Key 请求头。面板运行在页面内：输入密钥时请确认当前页面可信；保存后输入框会立即清空。停用或卸载用户脚本后，请刷新视频页清除临时界面。';
    form.append(title, intro, usage, service, actions, status, privacy);
    dialog.append(form);
    backdrop.append(dialog);
    shadow.append(style, backdrop);
    document.documentElement.append(host);
    let state = null;
    let lastFocus = null;
    function fill(next) {
      state = next;
      for (const name of ['enabled', 'aiEnabled', 'showScores', 'autoEnabled']) fields[name].checked = next.config[name];
      fields.apiBase.value = next.config.apiBase;
      fields.mode.value = next.config.mode;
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
      status.textContent = '默认只提供手动操作。启用评分后仍需在视频页主动点击。';
      fields.enabled.focus({preventScroll: true});
    }
    function closePanel() {
      backdrop.hidden = true;
      fields.serviceKey.value = '';
      if (lastFocus && typeof lastFocus.focus === 'function') { try { lastFocus.focus({preventScroll: true}); } catch {} }
      onClose();
    }
    function isOpen() { return !backdrop.hidden; }
    reset.addEventListener('click', () => {
      for (const name of ['enabled', 'aiEnabled', 'showScores', 'autoEnabled']) fields[name].checked = C.DEFAULTS[name];
      fields.apiBase.value = C.DEFAULTS.apiBase;
      fields.mode.value = C.DEFAULTS.mode;
      fields.threshold.value = String(C.DEFAULTS.threshold);
      fields.serviceKey.value = ''; fields.clearKey.checked = false;
      status.textContent = '已填入默认设置，点击「保存设置并恢复旧操作」后生效。已保存的服务密钥不受影响。';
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
          enabled: fields.enabled.checked, aiEnabled: fields.aiEnabled.checked,
          showScores: fields.showScores.checked, autoEnabled: fields.autoEnabled.checked,
          mode: fields.mode.value, threshold: Number(fields.threshold.value),
          apiBase: fields.apiBase.value.trim()
        });
        const keyAction = fields.clearKey.checked ? 'clear' : typedKey ? 'replace' : 'keep';
        const next = store.save({config, keyAction, key: keyAction === 'replace' ? typedKey : ''});
        typedKey = '';
        fill(next);
        status.textContent = '设置已保存，旧操作与评分已恢复；评分需要再次主动点击。';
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
