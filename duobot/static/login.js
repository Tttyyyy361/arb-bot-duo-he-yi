'use strict';

document.getElementById('login-form').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  const pw = document.getElementById('pw-input').value;
  const errEl = document.getElementById('login-err');
  const btn = document.getElementById('login-btn');
  errEl.classList.add('hidden');
  btn.disabled = true;
  btn.textContent = '验证中…';
  try {
    const resp = await fetch('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password: pw }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      errEl.textContent = data.error || '登录失败';
      errEl.classList.remove('hidden');
      return;
    }
    location.replace('/');
  } catch (e) {
    errEl.textContent = '网络异常，请检查服务器连接';
    errEl.classList.remove('hidden');
  } finally {
    btn.disabled = false;
    btn.textContent = '进入控制台';
  }
});
