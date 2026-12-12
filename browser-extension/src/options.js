(function () {
  'use strict';
  const C = BiliFishCore;
  const form = document.querySelector('#settings');
  const field = id => document.getElementById(id);
  const status = field('status');
  const save = field('save');
  function publicStatus(response) {
    return Object.hasOwn(C.errors, response?.code) ? C.errors[response.code] : C.errors.INTERNAL;
  }
  function showState(response) {
    for (const name of ['enabled', 'autoScore', 'showScores']) field(name).checked = response.config[name];
    for (const name of ['apiBase', 'threshold']) field(name).value = response.config[name];
    field('serviceKey').value = ''; field('clearKey').checked = false;
    field('keyHelp').textContent = response.hasKey
      ? '服务密钥已保存，不会回显。留空保留；输入新值替换；勾选下方选项清除。仅允许 http://127.0.0.1 或 http://localhost。'
      : '尚未保存服务密钥。填写服务的 FISH_API_KEY，不是上游嵌入服务密钥。仅允许 http://127.0.0.1 或 http://localhost。';
  }
  save.disabled = true;
  chrome.runtime.sendMessage({type: 'GET_OPTIONS'}).then(response => {
    if (!response?.ok) { status.textContent = publicStatus(response); return; }
    showState(response); save.disabled = false;
    status.textContent = '自动评分默认关闭；可在评论旁手动评分。';
  }).catch(() => { status.textContent = C.errors.INTERNAL; });
  field('reset').addEventListener('click', () => {
    for (const name of ['enabled', 'autoScore', 'showScores']) field(name).checked = C.DEFAULTS[name];
    for (const name of ['apiBase', 'threshold']) field(name).value = C.DEFAULTS[name];
    field('serviceKey').value = ''; field('clearKey').checked = false;
    status.textContent = '已填入默认设置，点击「保存设置」后生效。已保存的服务密钥不受影响。';
  });
  form.addEventListener('submit', async event => {
    event.preventDefault(); save.disabled = true;
    let typedKey = field('serviceKey').value; field('serviceKey').value = '';
    try {
      const config = C.normalizeSettings({
        enabled: field('enabled').checked, autoScore: field('autoScore').checked,
        showScores: field('showScores').checked, threshold: Number(field('threshold').value),
        apiBase: field('apiBase').value.trim()
      });
      const keyAction = field('clearKey').checked ? 'clear' : typedKey ? 'replace' : 'keep';
      const message = C.validateMessage({type: 'SAVE_OPTIONS', config, keyAction,
        key: keyAction === 'replace' ? typedKey : ''}, 'options');
      const response = await chrome.runtime.sendMessage(message);
      typedKey = '';
      if (!response?.ok) { status.textContent = publicStatus(response); return; }
      showState(response);
      status.textContent = '设置已保存。视频页已恢复旧操作；' +
        (response.config.autoScore ? '自动评分已开启。' : '自动评分已关闭，可在评论旁手动评分。');
    } catch (error) { status.textContent = C.publicError(error).message; }
    finally { typedKey = ''; save.disabled = false; }
  });
})();
