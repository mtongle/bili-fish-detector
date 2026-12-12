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
    for (const name of ['enabled', 'aiEnabled', 'autoEnabled', 'showScores']) field(name).checked = response.config[name];
    for (const name of ['apiBase', 'mode', 'threshold']) field(name).value = response.config[name];
    field('serviceKey').value = ''; field('clearKey').checked = false;
    field('keyHelp').textContent = response.hasKey ? '服务密钥已保存，不会回显。留空可保留；这里需要服务的 FISH_API_KEY。' : '尚未保存服务密钥。填写 FISH_API_KEY，不是上游嵌入服务密钥。';
  }
  save.disabled = true;
  chrome.runtime.sendMessage({type: 'GET_OPTIONS'}).then(response => {
    if (!response?.ok) { status.textContent = publicStatus(response); return; }
    showState(response); save.disabled = false; status.textContent = '默认只提供手动操作。启用评分后仍需在视频页主动点击。';
  }).catch(() => { status.textContent = C.errors.INTERNAL; });
  field('reset').addEventListener('click', () => {
    for (const name of ['enabled', 'aiEnabled', 'autoEnabled', 'showScores']) field(name).checked = C.DEFAULTS[name];
    for (const name of ['apiBase', 'mode', 'threshold']) field(name).value = C.DEFAULTS[name];
    field('serviceKey').value = ''; field('clearKey').checked = false;
    status.textContent = '已填入默认设置，点击「保存设置并恢复旧操作」后生效。已保存的服务密钥不受影响。';
  });
  form.addEventListener('submit', async event => {
    event.preventDefault(); save.disabled = true;
    let typedKey = field('serviceKey').value; field('serviceKey').value = '';
    try {
      const config = C.normalizeSettings({enabled: field('enabled').checked, aiEnabled: field('aiEnabled').checked,
        autoEnabled: field('autoEnabled').checked, showScores: field('showScores').checked, mode: field('mode').value,
        threshold: Number(field('threshold').value), apiBase: field('apiBase').value.trim()});
      const keyAction = field('clearKey').checked ? 'clear' : typedKey ? 'replace' : 'keep';
      const message = C.validateMessage({type: 'SAVE_OPTIONS', config, keyAction, key: keyAction === 'replace' ? typedKey : ''}, 'options');
      const response = await chrome.runtime.sendMessage(message);
      typedKey = '';
      if (!response?.ok) { status.textContent = publicStatus(response); return; }
      showState(response); status.textContent = '设置已保存。已通知视频页恢复旧操作；评分需要再次主动点击。';
    } catch (error) { status.textContent = C.publicError(error).message; }
    finally { typedKey = ''; save.disabled = false; }
  });
})();
