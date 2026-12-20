'use strict';

const VENUE_ORDER = [
  'arcus', 'hyperliquid', 'hyperliquid-xyz', 'hyperliquid-io',
  'lighter-rh', 'binance', 'lighter', 'gate', 'bitget', 'mexc', 'aster',
];

const VENUE_LABELS = {
  'arcus': 'Arcus',
  'hyperliquid': 'HL主站',
  'hyperliquid-xyz': 'HL-xyz',
  'hyperliquid-io': 'Entropy',
  'lighter-rh': 'Lighter RH',
  'binance': '币安',
  'lighter': 'Lighter主网',
  'gate': 'Gate',
  'bitget': 'Bitget',
  'mexc': 'MEXC',
  'aster': 'Aster',
};

const SESSION_LABELS = {
  rth: '盘中',
  extended: '盘前/后',
  off: '周末/休市',
  always: '全天',
  crypto: '全天',
};

const AUTO_EVENT_LABELS = {
  opened: '开仓',
  added: '补仓',
  unwound: '回滚',
  maker_unfilled: '挂单未成',
  untraded: '首腿未成',
  rejected: '被拒',
  paused: '暂停',
  resumed: '恢复',
  disabled: '关闭',
  settings: '改参',
};

const POS_STATUS_LABELS = {
  opening: '开仓中',
  open: '持仓中',
  closing: '平仓中',
  unwinding: '回滚中',
  closed: '已平仓',
  unwound: '已回滚',
};

const CRED_GROUP_TITLE = {
  'hyperliquid': 'Hyperliquid 系共享凭据（Entropy / trade.xyz / HL主站 共用）',
  'lighter-rh': 'Lighter RH（Robinhood Chain）凭据',
  'lighter': 'Lighter 主网凭据',
  'arcus': 'Arcus（Robinhood Chain）凭据',
  'binance': 'Binance（币安合约）凭据',
  'bitget': 'Bitget 合约凭据',
  'mexc': 'MEXC（抹茶合约）凭据',
  'gate': 'Gate.io 合约凭据',
  'aster': 'Aster DEX 凭据',
};

const state = {
  boot: null,
  selectedVenues: [],
  disabledPairs: [],
  allowBitgetMexc: false,
  platformDirty: false,
  credDraft: {},
  credClear: [],
  autoData: null,
  autoDirty: false,
  spread: null,
  positions: null,
  accounts: null,
  alerts: [],
  timers: [],
  busySpread: false,
  busyPos: false,
};

const $ = (id) => document.getElementById(id);

function esc(raw) {
  return String(raw ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

function num(v) {
  if (v === null || v === undefined || v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

function fmtNum(v, dp = 2) {
  const n = num(v);
  if (n === null) return '—';
  return n.toLocaleString('en-US', { minimumFractionDigits: 0, maximumFractionDigits: dp });
}

function fmtPctBp(v, dp = 3) {
  const n = num(v);
  if (n === null) return '—';
  const sign = n > 0 ? '+' : '';
  const bp = n * 100;
  return `${sign}${n.toFixed(dp)}% <span class="muted small">(${sign}${bp.toFixed(1)}bp)</span>`;
}

function fmtBj(iso) {
  if (!iso) return '—';
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toLocaleString('zh-CN', {
      timeZone: 'Asia/Shanghai',
      hour12: false,
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    });
  } catch {
    return String(iso);
  }
}

function setHtmlIfChanged(el, html) {
  if (!el || el.__lastHtml === html) return;
  el.__lastHtml = html;
  el.innerHTML = html;
}

function addAlert(tone, text, id = null) {
  const now = Date.now();
  if (id) state.alerts = state.alerts.filter((a) => a.id !== id);
  state.alerts.unshift({ id: id || `t_${now}_${Math.random()}`, tone, text, ts: now });
  state.alerts = state.alerts.slice(0, 5);
  renderAlerts();
}

function renderAlerts() {
  const box = $('alert-area');
  const items = [];
  const eng = state.boot?.engine;
  if (eng?.fallback_notice) {
    items.push(`<div class="banner warn"><b>模式回退提示：</b>${esc(eng.fallback_notice)}</div>`);
  } else if (eng?.last_error) {
    items.push(`<div class="banner error"><b>引擎状态异常：</b>${esc(eng.last_error)}</div>`);
  }
  for (const a of state.alerts) {
    items.push(`<div class="banner ${esc(a.tone)}"><span>${esc(a.text)}</span></div>`);
  }
  setHtmlIfChanged(box, items.join(''));
}

async function api(url, opts = {}) {
  const headers = Object.assign({}, opts.headers || {});
  const init = { method: opts.method || 'GET', headers };
  if (opts.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opts.body);
  }
  const resp = await fetch(url, init);
  if (resp.status === 401) {
    location.replace('/');
    throw new Error('登录已过期');
  }
  const data = await resp.json().catch(() => ({}));
  return { ok: resp.ok, status: resp.status, data };
}

function currentMode() {
  if (state.boot?.settings?.live_enabled) {
    return state.autoData?.settings?.mode || 'live';
  }
  return 'paper';
}

function venueLabel(v) {
  return VENUE_LABELS[v] || v;
}

function computeLocalPairs() {
  const venues = [...new Set(state.selectedVenues)]
    .filter((v) => VENUE_ORDER.includes(v))
    .sort((a, b) => VENUE_ORDER.indexOf(a) - VENUE_ORDER.indexOf(b));
  const dis = new Set(state.disabledPairs);
  const candidates = [];
  const activePairs = [];
  const activeVenueSet = new Set();
  for (let i = 0; i < venues.length; i += 1) {
    for (let j = i + 1; j < venues.length; j += 1) {
      const a = venues[i];
      const b = venues[j];
      const pid = `${a}:${b}`;
      const isBm = (a === 'bitget' && b === 'mexc') || (a === 'mexc' && b === 'bitget');
      const enabled = isBm && !state.allowBitgetMexc ? false : !dis.has(pid);
      candidates.push({
        id: pid,
        a,
        b,
        label: `${venueLabel(a)} ↔ ${venueLabel(b)}`,
        enabled,
        isBm,
      });
      if (enabled) {
        activePairs.push(pid);
        activeVenueSet.add(a);
        activeVenueSet.add(b);
      }
    }
  }
  return { venues, candidates, activePairs, activeVenues: [...activeVenueSet] };
}

function requiredCredGroups(venues) {
  const metaMap = Object.fromEntries((state.boot?.venues_meta || []).map((m) => [m.id, m]));
  const groups = [];
  for (const v of venues) {
    const cg = metaMap[v]?.cred_group;
    if (cg && !groups.includes(cg)) groups.push(cg);
  }
  return groups;
}

function updateBpHints() {
  const pairs = [
    ['auto-min-net', 'bp-min-net'],
    ['auto-fast-move', 'bp-fast-move'],
    ['auto-recent-gate', 'bp-recent-gate'],
    ['auto-slip-buf', 'bp-slip-buf'],
  ];
  for (const [inpId, hintId] of pairs) {
    const v = num($(inpId)?.value);
    const el = $(hintId);
    if (el) el.textContent = v === null ? '' : `= ${(v * 100).toFixed(1)} bp`;
  }
}

// ===================================================================== 渲染：顶部栏
function renderTopbar() {
  const eng = state.boot?.engine;
  const settings = state.boot?.settings;
  const auto = state.autoData?.settings;

  const modeBadge = $('badge-mode');
  if (settings?.live_enabled) {
    modeBadge.className = 'badge red';
    modeBadge.textContent = '实盘已连';
  } else {
    modeBadge.className = 'badge blue';
    modeBadge.textContent = '纸面/监控';
  }

  const autoBadge = $('badge-auto');
  const openCount = (state.positions?.open || []).length;
  if (auto?.enabled) {
    autoBadge.className = 'badge green';
    autoBadge.textContent = auto.mode === 'live' ? '实盘自动交易中' : '纸面自动交易中';
  } else if (openCount > 0) {
    autoBadge.className = 'badge amber';
    autoBadge.textContent = `有序退出中（余 ${openCount} 笔）`;
  } else {
    autoBadge.className = 'badge';
    autoBadge.textContent = '已停止';
  }

  const engBadge = $('badge-engine');
  if (eng?.state === 'running') {
    engBadge.className = 'badge green';
    engBadge.textContent = `引擎在线`;
  } else if (eng?.state === 'starting') {
    engBadge.className = 'badge amber';
    engBadge.textContent = '引擎启动中';
  } else {
    engBadge.className = 'badge red';
    engBadge.textContent = '引擎异常';
  }

  const liveBtn = $('btn-toggle-live');
  if (liveBtn) {
    if (settings?.live_enabled) {
      liveBtn.textContent = '切回纸面/监控模式';
      liveBtn.className = 'btn';
    } else {
      liveBtn.textContent = '开启实盘账户连接';
      liveBtn.className = 'btn warn';
    }
  }

  // WebSocket 实时在线状态条
  const conn = state.spread?.connected;
  const wsParts = [];
  if (conn && conn.venues) {
    for (const [v, ok] of Object.entries(conn.venues)) {
      wsParts.push(`<span class="ws-dot ${ok ? 'ok' : 'down'}"><i></i>${esc(venueLabel(v))}</span>`);
    }
    if (conn.reconnects) wsParts.push(`<span>重连 ${Number(conn.reconnects)} 次</span>`);
  } else {
    wsParts.push('<span>正在等待各平台 WebSocket 行情连接…</span>');
  }
  if (state.boot?.pair_plan?.active_pairs) {
    wsParts.push(`<span class="muted">· 当前激活 ${state.boot.pair_plan.active_pairs.length} 组配对</span>`);
  }
  setHtmlIfChanged($('ws-strip'), wsParts.join(''));

  // 熔断暂停横幅
  const paused = Boolean(state.boot?.trade_config?.live?.opens_paused || state.accounts?.live?.opens_paused);
  const pb = $('pause-banner');
  if (paused) {
    pb.classList.remove('hidden');
    $('pause-banner-text').textContent = '⚠️ 实盘开新仓已触发熔断暂停（平仓、对账照常）。确认问题解决后可点右侧按钮恢复开仓。';
  } else {
    pb.classList.add('hidden');
  }
}

// ===================================================================== 渲染：① 平台勾选与密钥
function renderProfiles() {
  const sel = $('profile-select');
  const list = state.boot?.profiles || [];
  sel.innerHTML = list.map((p) => (
    `<option value="${esc(p.id)}"${p.active ? ' selected' : ''}>${esc(p.name)}${p.active ? ' (当前)' : ''}${p.has_credentials ? ' · 已配' : ''}</option>`
  )).join('');
}

function getBalanceForVenue(venueId) {
  const accts = state.accounts?.accounts || [];
  const found = accts.find((a) => a.venue === venueId);
  if (!found) return null;
  if (found.balance_error) return '<span class="neg">余额失败</span>';
  if (found.free_collateral === null || found.free_collateral === undefined) return null;
  return `<span class="pos mono">$${fmtNum(found.free_collateral, 2)}</span>`;
}

function renderVenueCheckboxes() {
  const metas = state.boot?.venues_meta || [];
  const creds = state.boot?.credentials || {};
  const renderCard = (m) => {
    const checked = state.selectedVenues.includes(m.id);
    const cs = creds[m.cred_group] || {};
    const statusHtml = cs.ready
      ? '<span class="pos">✓ 已加密配置</span>'
      : (cs.configured ? '<span class="warn-text">⚠ 需补全</span>' : '<span class="muted">未填密钥</span>');
    const bal = getBalanceForVenue(m.id);
    return `<label class="venue-card${checked ? ' checked' : ''}" data-venue-card="${esc(m.id)}">
      <div class="venue-card-top">
        <input type="checkbox" data-venue-check="${esc(m.id)}"${checked ? ' checked' : ''} />
        <span class="venue-name">${esc(m.name)}</span>
        <span class="venue-badge">${esc(m.badge)}</span>
      </div>
      <div class="venue-desc">${esc(m.desc)}</div>
      <div class="venue-meta">${statusHtml}<span>${bal || ''}</span></div>
    </label>`;
  };
  $('venue-grid-main').innerHTML = metas.filter((m) => m.group === 'main').map(renderCard).join('');
  $('venue-grid-extra').innerHTML = metas.filter((m) => m.group === 'extra').map(renderCard).join('');

  for (const chk of document.querySelectorAll('[data-venue-check]')) {
    chk.addEventListener('change', () => {
      const vid = chk.getAttribute('data-venue-check');
      if (chk.checked) {
        if (!state.selectedVenues.includes(vid)) state.selectedVenues.push(vid);
      } else {
        state.selectedVenues = state.selectedVenues.filter((v) => v !== vid);
      }
      state.platformDirty = true;
      $('platform-dirty-hint').classList.remove('hidden');
      renderVenueCheckboxes();
      renderPairPills();
      renderCredForms();
      toggleBinanceSection();
    });
  }
}

function renderPairPills() {
  const plan = computeLocalPairs();
  const sumText = $('pair-summary-text');
  sumText.textContent = plan.venues.length < 2
    ? '（请至少勾选 2 个平台）'
    : `（共 ${plan.candidates.length} 组候选，已启用 ${plan.activePairs.length} 组）`;
  const pills = $('pair-pills');
  pills.innerHTML = plan.candidates.map((p) => {
    const disAttr = p.isBm && !state.allowBitgetMexc ? ' disabled title="先在下方引擎选项中勾选允许 Bitget ↔ MEXC 配对"' : '';
    return `<label class="pair-pill ${p.enabled ? 'on' : 'off'}">
      <input type="checkbox" data-pair-toggle="${esc(p.id)}"${p.enabled ? ' checked' : ''}${disAttr} />
      <span>${esc(p.label)}</span>
    </label>`;
  }).join('');
  for (const chk of pills.querySelectorAll('[data-pair-toggle]')) {
    chk.addEventListener('change', () => {
      const pid = chk.getAttribute('data-pair-toggle');
      if (chk.checked) {
        state.disabledPairs = state.disabledPairs.filter((x) => x !== pid);
      } else if (!state.disabledPairs.includes(pid)) {
        state.disabledPairs.push(pid);
      }
      state.platformDirty = true;
      $('platform-dirty-hint').classList.remove('hidden');
      renderPairPills();
    });
  }
}

function credValue(group, field, isSecret = false) {
  if (Object.prototype.hasOwnProperty.call(state.credDraft, field)) {
    return state.credDraft[field];
  }
  if (isSecret) return '';
  return state.boot?.credentials?.[group]?.public?.[field] ?? '';
}

function renderCredForms() {
  const groups = requiredCredGroups(state.selectedVenues);
  const creds = state.boot?.credentials || {};
  const area = $('cred-area');

  const inputRow = (g, field, label, opts = {}) => {
    const isSec = Boolean(opts.secret);
    const alreadySet = isSec && Boolean(creds[g]?.secrets_set?.[field]);
    const ph = isSec
      ? (alreadySet ? '已加密保存（留空则保持不变）' : (opts.placeholder || '请输入'))
      : (opts.placeholder || '');
    const val = credValue(g, field, isSec);
    return `<label class="field">
      <span>${esc(label)}${alreadySet ? '<em class="pos">已存</em>' : ''}</span>
      <input type="${isSec ? 'password' : 'text'}" data-cred-field="${esc(field)}" data-cred-secret="${isSec ? '1' : '0'}" value="${esc(val)}" placeholder="${esc(ph)}" autocomplete="off" />
    </label>`;
  };

  const selectRow = (g, field, label, options) => {
    const val = credValue(g, field, false) || options[0][0];
    return `<label class="field">
      <span>${esc(label)}</span>
      <select data-cred-field="${esc(field)}" data-cred-secret="0">
        ${options.map(([v, txt]) => `<option value="${esc(v)}"${val === v ? ' selected' : ''}>${esc(txt)}</option>`).join('')}
      </select>
    </label>`;
  };

  const html = groups.map((g) => {
    const info = creds[g] || {};
    const statusTag = info.ready
      ? '<span class="badge green">✓ 格式就绪</span>'
      : (info.configured ? '<span class="badge amber">待补全</span>' : '<span class="badge">未配置</span>');
    let body = '';
    if (g === 'hyperliquid') {
      body = inputRow(g, 'hl_account_address', '主钱包地址 (0x...)', { placeholder: '0x...' })
        + inputRow(g, 'hl_private_key', 'API Agent 私钥 (64位 hex)', { secret: true })
        + inputRow(g, 'entropy_rebate_pct', 'Entropy 总手续费返还 (%)', { placeholder: '如 80，无返还填 0' });
    } else if (g === 'lighter-rh') {
      body = inputRow(g, 'lighter_rh_account_index', 'Account Index', { placeholder: '正整数' })
        + inputRow(g, 'lighter_rh_api_key_index', 'API Key Index (建议 4~156)', { placeholder: '0~254' })
        + inputRow(g, 'lighter_rh_private_key', 'API 私钥 (hex)', { secret: true });
    } else if (g === 'lighter') {
      body = inputRow(g, 'lighter_account_index', 'Account Index', { placeholder: '正整数' })
        + inputRow(g, 'lighter_api_key_index', 'API Key Index (须与 RH 不同)', { placeholder: '0~254' })
        + inputRow(g, 'lighter_private_key', 'API 私钥 (hex)', { secret: true });
    } else if (g === 'arcus') {
      body = inputRow(g, 'arcus_address', '钱包地址 (0x...)', { placeholder: '0x...' })
        + inputRow(g, 'arcus_account_index', 'Account Index (0~9)', { placeholder: '默认 0' })
        + inputRow(g, 'arcus_private_key', 'API Signing Key (64位 hex)', { secret: true });
    } else if (g === 'binance') {
      body = selectRow(g, 'binance_account', '账户类型', [['futures', '经典 U 本位合约 (futures)'], ['unified', '统一账户 (unified)']])
        + inputRow(g, 'binance_api_key', 'API Key', { secret: true })
        + inputRow(g, 'binance_api_secret', 'API Secret', { secret: true });
    } else if (g === 'bitget') {
      body = selectRow(g, 'bitget_account', '账户类型', [['uta', 'UTA 统一账户 (uta)'], ['classic', '经典合约账户 (classic)']])
        + inputRow(g, 'bitget_api_key', 'API Key', { secret: true })
        + inputRow(g, 'bitget_api_secret', 'API Secret', { secret: true })
        + inputRow(g, 'bitget_passphrase', 'Passphrase', { secret: true });
    } else if (g === 'mexc') {
      body = inputRow(g, 'mexc_api_key', 'API Key', { secret: true })
        + inputRow(g, 'mexc_api_secret', 'API Secret', { secret: true });
    } else if (g === 'gate') {
      body = inputRow(g, 'gate_api_key', 'API Key', { secret: true })
        + inputRow(g, 'gate_api_secret', 'API Secret', { secret: true });
    } else if (g === 'aster') {
      body = inputRow(g, 'aster_user', 'User 地址', { placeholder: '0x...' })
        + inputRow(g, 'aster_signer', 'Signer 地址', { placeholder: '0x...' })
        + inputRow(g, 'aster_private_key', 'Signer 私钥 (64位 hex)', { secret: true });
    }
    const issuesHtml = (info.issues || []).length
      ? `<div class="small neg">${info.issues.map(esc).join('<br>')}</div>` : '';
    return `<div class="cred-box">
      <div class="cred-box-head"><span>${esc(CRED_GROUP_TITLE[g] || g)}</span>${statusTag}</div>
      ${body}${issuesHtml}
    </div>`;
  }).join('');
  area.innerHTML = html;

  for (const el of area.querySelectorAll('[data-cred-field]')) {
    const field = el.getAttribute('data-cred-field');
    const handler = () => {
      state.credDraft[field] = el.value;
      state.platformDirty = true;
      $('platform-dirty-hint').classList.remove('hidden');
    };
    el.addEventListener('input', handler);
    el.addEventListener('change', handler);
  }
}

function renderEngineOptions() {
  const s = state.boot?.settings;
  if (!s) return;
  $('eng-warmup').value = s.min_warmup_minutes;
  $('eng-hl-book').value = s.hl_book_mode;
  $('eng-slippage').value = s.market_slippage_pct;
  $('eng-daily-loss').value = s.max_daily_loss_usdt;
  $('eng-live-watch').value = s.live_watch_sec;
  $('eng-paper-watch').value = s.paper_watch_sec;
  $('eng-scan-sec').value = s.scan_interval_sec;
  $('eng-alert-pct').value = s.alert_net_pct;
  $('eng-hl-ws-orders').checked = Boolean(s.hl_ws_orders);
  $('eng-equities-only').checked = Boolean(s.equities_only);
  $('eng-allow-bitget-mexc').checked = Boolean(state.allowBitgetMexc);
}

function toggleBinanceSection() {
  const show = state.selectedVenues.includes('binance');
  $('binance-fold').classList.toggle('hidden', !show);
}

// ===================================================================== 渲染：② 自动交易参数
function renderAutoStatsAndBanner() {
  const d = state.autoData;
  if (!d) {
    $('auto-status-text').textContent = '等待引擎就绪…';
    return;
  }
  $('auto-status-text').textContent = d.status || '';
  const dis = $('auto-disabled-banner');
  if (d.disabled_reason && !d.settings?.enabled) {
    dis.classList.remove('hidden');
    dis.textContent = `上次自动关闭原因：${d.disabled_reason}`;
  } else {
    dis.classList.add('hidden');
  }
  const st = d.stats || {};
  const tiles = [
    ['累计开仓', `${Number(st.opened) || 0} 笔`, `$${fmtNum(st.opened_usdt, 1)}`],
    ['今日开仓', `${Number(st.opened_today) || 0} 笔`, `$${fmtNum(st.opened_today_usdt, 1)}`],
    ['当前持有', `${Number(st.open_now) || 0} 笔`, `$${fmtNum(st.open_now_usdt, 1)}`],
    ['回滚次数', `${Number(st.unwound) || 0}`, `$${fmtNum(st.unwound_usdt, 1)}`],
    ['被拒次数', `${Number(st.rejected) || 0}`, ''],
    ['连续失败', `${Number(st.failures) || 0}/${Number(d.max_failures) || 2}`, ''],
  ];
  setHtmlIfChanged($('auto-stats'), tiles.map(([lbl, val, sub]) => (
    `<div class="stat-tile"><span>${esc(lbl)}</span><b>${esc(val)}</b>${sub ? `<small>${esc(sub)}</small>` : ''}</div>`
  )).join(''));

  const cooldown = (d.cooldown || []).map((c) => `${c.symbol} ${c.sec}s`).join('、');
  $('auto-extra-info').textContent = cooldown ? `冷却中：${cooldown}` : '';

  const evs = (d.events || []).slice(0, 30);
  setHtmlIfChanged($('auto-events-list'), evs.length
    ? evs.map((e) => `<li><span class="muted">${esc(fmtBj(e.at))}</span> <b>${esc(AUTO_EVENT_LABELS[e.kind] || e.kind)}</b> ${esc(e.text)}</li>`).join('')
    : '<li class="muted">暂无动作记录</li>');
}

function fillAutoForm(s) {
  if (!s) return;
  $('auto-mode').value = s.mode || 'paper';
  $('auto-size-usdt').value = s.size_usdt ?? '200';
  $('auto-leverage').value = s.leverage ?? '3';
  $('auto-min-net').value = s.min_net_pct ?? '0.05';
  $('auto-hold-sec').value = s.hold_ms != null ? String(s.hold_ms / 1000) : String(s.hold_sec ?? '3');
  $('auto-max-pos').value = s.max_positions ?? '1';
  $('auto-daily-max').value = s.daily_max_opens ?? '0';
  $('auto-open-gap').value = s.open_gap_sec ?? '15';
  $('auto-tp-usdt').value = s.take_profit_usdt ?? '';
  $('auto-tp-pct').value = s.take_profit_pct ?? '';
  $('auto-sl-usdt').value = s.stop_loss_usdt ?? '';
  $('auto-symbols').value = (s.symbols || []).join(',');
  $('auto-exclude-symbols').value = (s.exclude_symbols || []).join(',');
  $('auto-exclude-venues').value = (s.exclude_venues || []).join(',');
  $('auto-back-normal').checked = s.back_to_normal !== false;
  $('auto-cheap-first').checked = s.cheap_leg_first !== false;
  $('auto-deduct-funding').checked = s.deduct_funding !== false;
  $('auto-relative-normal').checked = Boolean(s.relative_to_normal);

  $('auto-instant-mult').value = s.instant_multiple ?? '';
  $('auto-fast-move').value = s.fast_move_pct ?? '';
  $('auto-recent-gate').value = s.recent_gate_pct ?? '';
  $('auto-slip-buf').value = s.slippage_buffer_pct ?? '0';
  $('auto-fee-share').value = s.max_fee_share_pct ?? '';
  $('auto-tp-book-min').value = s.take_profit_book_min_usdt ?? '';
  $('auto-depth-fit').value = s.depth_fit_pct ?? '';
  $('auto-depth-min').value = s.depth_min_usdt ?? '50';
  $('auto-size-max').value = s.size_max_usdt ?? '';
  $('auto-force-hedge').value = s.force_hedge_pct ?? '';
  $('auto-add-improve').value = s.add_min_improve_pct ?? '';
  $('auto-add-times').value = s.add_max_times ?? '2';
  $('auto-add-mult').value = s.add_max_multiple ?? '3';
  $('auto-liq-prot').value = s.liq_protection_pct ?? '';
  $('auto-margin-pct').value = s.auto_margin_pct ?? '';
  $('auto-margin-max').value = s.auto_margin_max_usdt ?? '';
  $('auto-timeout-h').value = s.timeout_hours ?? '';
  $('auto-timeout-loss').value = s.timeout_max_loss_usdt ?? '';

  $('bn-only').checked = Boolean(s.binance_only);
  $('bn-taker').checked = Boolean(s.binance_taker);
  $('bn-maker').checked = Boolean(s.binance_maker);
  $('bn-size').value = s.binance_size_usdt ?? '50';
  $('bn-sl').value = s.binance_stop_loss_usdt ?? '';
  $('bn-max-pos').value = s.binance_max_positions ?? '1';
  $('bn-symbols').value = (s.binance_symbols || []).join(',');
  $('bn-maker-net').value = s.maker_min_net_pct ?? '0.10';
  $('bn-maker-rest').value = s.maker_rest_sec ?? '10';
  updateBpHints();
}

function collectAutoBody(enabled) {
  const opt = (id) => {
    const v = $(id).value.trim();
    return v === '' ? null : v;
  };
  const holdRaw = $('auto-hold-sec').value.trim();
  const holdSecNum = Number(holdRaw);
  if (holdRaw === '' || !Number.isFinite(holdSecNum) || holdSecNum < 0 || holdSecNum > 600) {
    throw new Error('信号保持必须是 0 ~ 600 秒之间的数字（可填小数，0 = 秒开）');
  }
  const whole = Number.isInteger(holdSecNum) && holdSecNum >= 5;
  const csvUpper = (id) => $(id).value.split(/[,，\s]+/).map((s) => s.trim().toUpperCase()).filter(Boolean);
  const csvLower = (id) => $(id).value.split(/[,，\s]+/).map((s) => s.trim().toLowerCase()).filter(Boolean);

  return {
    enabled,
    mode: $('auto-mode').value,
    size_usdt: $('auto-size-usdt').value.trim() || '200',
    leverage: $('auto-leverage').value.trim() || '3',
    min_net_pct: $('auto-min-net').value.trim() || '0.05',
    hold_sec: Math.min(600, Math.max(5, Math.round(holdSecNum))),
    hold_ms: whole ? null : Math.round(holdSecNum * 1000),
    max_positions: Number($('auto-max-pos').value || 0),
    daily_max_opens: Number($('auto-daily-max').value || 0),
    open_gap_sec: Number($('auto-open-gap').value || 15),
    take_profit_usdt: opt('auto-tp-usdt'),
    take_profit_pct: opt('auto-tp-pct'),
    stop_loss_usdt: opt('auto-sl-usdt'),
    symbols: csvUpper('auto-symbols'),
    exclude_symbols: csvUpper('auto-exclude-symbols'),
    exclude_venues: csvLower('auto-exclude-venues'),
    back_to_normal: $('auto-back-normal').checked,
    cheap_leg_first: $('auto-cheap-first').checked,
    deduct_funding: $('auto-deduct-funding').checked,
    relative_to_normal: $('auto-relative-normal').checked,

    instant_multiple: opt('auto-instant-mult'),
    fast_move_pct: opt('auto-fast-move'),
    recent_gate_pct: opt('auto-recent-gate'),
    slippage_buffer_pct: $('auto-slip-buf').value.trim() || '0',
    max_fee_share_pct: opt('auto-fee-share'),
    take_profit_book_min_usdt: opt('auto-tp-book-min'),
    depth_fit_pct: opt('auto-depth-fit'),
    depth_min_usdt: $('auto-depth-min').value.trim() || '50',
    size_max_usdt: opt('auto-size-max'),
    force_hedge_pct: opt('auto-force-hedge'),
    add_min_improve_pct: opt('auto-add-improve'),
    add_max_times: Number($('auto-add-times').value || 2),
    add_max_multiple: $('auto-add-mult').value.trim() || '3',
    liq_protection_pct: opt('auto-liq-prot'),
    auto_margin_pct: opt('auto-margin-pct'),
    auto_margin_max_usdt: opt('auto-margin-max'),
    timeout_hours: opt('auto-timeout-h'),
    timeout_max_loss_usdt: opt('auto-timeout-loss'),

    binance_only: $('bn-only').checked,
    binance_taker: $('bn-taker').checked,
    binance_maker: $('bn-maker').checked,
    binance_size_usdt: $('bn-size').value.trim() || '50',
    binance_stop_loss_usdt: opt('bn-sl'),
    binance_max_positions: Number($('bn-max-pos').value || 1),
    binance_symbols: csvUpper('bn-symbols'),
    maker_min_net_pct: $('bn-maker-net').value.trim() || '0.10',
    maker_rest_sec: Number($('bn-maker-rest').value || 10),
  };
}

// ===================================================================== 渲染：③ 实时高频价差表
function renderSpreadTable() {
  const v = state.spread;
  if (!v) return;
  const pairs = v.pairs || [];
  const pairSel = $('filter-pair');
  const prevVal = pairSel.value || 'all';
  const optHtml = [`<option value="all">全部已激活配对（${pairs.length}）</option>`]
    .concat(pairs.map((p) => `<option value="${esc(p.id)}">${esc(venueLabel(p.a))} ↔ ${esc(venueLabel(p.b))}（${p.markets}）</option>`))
    .join('');
  if (pairSel.__optHtml !== optHtml) {
    pairSel.__optHtml = optHtml;
    pairSel.innerHTML = optHtml;
    pairSel.value = pairs.some((p) => p.id === prevVal) ? prevVal : 'all';
  }

  const counts = v.counts || { lines: (v.lines || []).length, signals: 0 };
  $('spread-meta').textContent = `共 ${counts.lines} 个合约 · 达标信号 ${counts.signals} 个 · 估算名义 $${fmtNum(v.size_usdt, 0)} · 预热要求 ${v.min_minutes} 分钟`;
  $('spread-updated').textContent = v.updated_at ? `更新于 ${fmtBj(v.updated_at)}` : '';

  const makerBox = $('maker-shadow-box');
  if (v.maker && v.maker.stats && v.maker.stats.length) {
    makerBox.classList.remove('hidden');
    makerBox.innerHTML = `<b>币安虚拟挂单测算：</b>当前挂单 ${v.maker.quoting} 个，累计虚拟成交 ${v.maker_fills ?? v.maker.stats.length} 笔。`;
  } else {
    makerBox.classList.add('hidden');
  }

  const search = $('filter-search').value.trim().toUpperCase();
  const lines = (v.lines || []).filter((l) => !search || String(l.base || '').toUpperCase().includes(search));
  const rowsHtml = lines.map((l) => {
    const dir = l.best?.direction || 'long_a';
    const leg = dir === 'long_a' ? l.long_a : l.long_b;
    const longV = dir === 'long_a' ? l.a : l.b;
    const shortV = dir === 'long_a' ? l.b : l.a;
    const dirText = `<span class="pos">多 ${esc(venueLabel(longV))}</span> / <span class="neg">空 ${esc(venueLabel(shortV))}</span>`;
    const isSig = Boolean(l.best?.signal);

    let normalHtml = `<span class="warn-text small">预热差 ${l.normal_missing_minutes}m</span>`;
    if (l.normal) {
      normalHtml = `${Number(l.normal.median).toFixed(3)}% <span class="muted small">(${Number(l.normal.p10).toFixed(2)}~${Number(l.normal.p90).toFixed(2)})</span>`;
    }

    let statusHtml = '<span class="muted small">监控中</span>';
    if (l.note) {
      statusHtml = `<span class="warn-text small" title="${esc(l.note)}">${esc(l.note.slice(0, 14))}</span>`;
    } else if (isSig) {
      statusHtml = `<span class="badge green">信号 ${l.best.signal_sec || 0}s</span>`;
    } else if (!l.normal) {
      statusHtml = `<span class="badge amber">攒样本</span>`;
    }

    const netNorm = leg?.net_to_normal_pct;
    const netZero = leg?.net_to_zero_pct;
    const netNormCls = num(netNorm) > 0 ? 'pos' : (num(netNorm) < 0 ? 'neg' : '');
    const netZeroCls = num(netZero) > 0 ? 'pos' : (num(netZero) < 0 ? 'neg' : '');

    return `<tr class="${isSig ? 'sig-row' : ''}">
      <td class="small">${esc(venueLabel(l.a))} ↔ ${esc(venueLabel(l.b))}</td>
      <td><b>${esc(l.base)}</b></td>
      <td class="small muted">${esc(SESSION_LABELS[l.session] || l.session)}</td>
      <td class="num">${l.fee_round_trip_pct == null ? '—' : `${Number(l.fee_round_trip_pct).toFixed(3)}%`}</td>
      <td class="num">${fmtPctBp(l.basis_pct, 3)}</td>
      <td class="num small">${normalHtml}</td>
      <td class="num">${l.z == null ? '—' : `${Number(l.z).toFixed(1)}σ`}</td>
      <td class="small">${dirText}</td>
      <td class="num">${fmtPctBp(leg?.entry_pct, 3)}</td>
      <td class="num ${netZeroCls}">${fmtPctBp(netZero, 3)}</td>
      <td class="num ${netNormCls}">${netNorm == null ? '—' : fmtPctBp(netNorm, 3)}</td>
      <td>${statusHtml}</td>
      <td><button class="btn sm" type="button" data-pick-sym="${esc(l.base)}">只做此币</button></td>
    </tr>`;
  }).join('');

  setHtmlIfChanged($('spread-rows'), rowsHtml);
  $('spread-empty').classList.toggle('hidden', lines.length > 0);
  if (!lines.length) {
    $('spread-empty').textContent = counts.lines ? '当前筛选条件下没有匹配的合约。' : '等待各平台 WebSocket 行情推送…';
  }
}

// ===================================================================== 渲染：④ 持仓与对账
function renderAccounts() {
  const acc = state.accounts;
  const reconBox = $('recon-box');
  const balGrid = $('balance-tiles');
  if (!acc) return;

  if (!acc.live_enabled) {
    reconBox.className = 'banner info';
    reconBox.textContent = '当前处于【纸面 / 实时监控模式】，未连接实盘账户私钥。配齐所选平台 API 密钥后，点击上方「开启实盘账户连接」即可看到真实余额与对账。';
    setHtmlIfChanged(balGrid, '');
    return;
  }

  const r = acc.reconciliation;
  if (r && r.clean) {
    reconBox.className = 'banner success';
    reconBox.textContent = '✓ 实盘自动对账干净：所有连接平台的真实持仓与本地账本完全一致。';
  } else if (r && !r.clean) {
    const divs = (r.divergences || []).map((d) => `${venueLabel(d.venue)} ${d.symbol || ''}: ${d.detail || d.kind}`).join('；');
    reconBox.className = 'banner error';
    reconBox.textContent = `⚠ 对账发现不一致：${divs || '请点击重新核对检查'}`;
  } else if (acc.reconciliation_error) {
    reconBox.className = 'banner warn';
    reconBox.textContent = `对账查询出错：${acc.reconciliation_error}`;
  }

  const tiles = (acc.accounts || []).map((a) => {
    const bal = a.balance_error
      ? `<b class="neg">查询失败</b><small>${esc(a.balance_error.slice(0, 26))}</small>`
      : (a.free_collateral == null ? '<b>—</b><small>未返回</small>' : `<b class="pos">$${fmtNum(a.free_collateral, 2)}</b><small>吃单费 ${(Number(a.fee_per_side || 0) * 100).toFixed(4)}%</small>`);
    return `<div class="stat-tile"><span>${esc(venueLabel(a.venue))} 可用保证金</span>${bal}</div>`;
  }).join('');
  setHtmlIfChanged(balGrid, tiles);
}

function renderPositions() {
  const p = state.positions;
  if (!p) return;
  const opens = p.open || [];
  const openRows = opens.map((item) => {
    const l = item.long || {};
    const s = item.short || {};
    const ev = item.evaluation || {};
    const fund = item.funding?.total_usdt;
    const est = ev.exit_book_net_usdt ?? ev.net_pnl_usdt ?? item.unrealized_pnl_usdt;
    const estCls = num(est) > 0 ? 'pos' : (num(est) < 0 ? 'neg' : '');
    const stLbl = POS_STATUS_LABELS[item.status] || item.status;
    return `<tr>
      <td class="mono small">${esc(item.id)}</td>
      <td><b>${esc(item.symbol)}</b></td>
      <td class="small">${l.venue ? `${esc(venueLabel(l.venue))} ${esc(l.quantity || '')} @${esc(l.entry_price || '')}` : '<span class="neg">无</span>'}</td>
      <td class="small">${s.venue ? `${esc(venueLabel(s.venue))} ${esc(s.quantity || '')} @${esc(s.entry_price || '')}` : '<span class="neg">无</span>'}</td>
      <td class="num">$${fmtNum(l.notional_usdt || s.notional_usdt, 2)}</td>
      <td class="num">${fund == null ? '—' : `$${fmtNum(fund, 4)}`}</td>
      <td class="num ${estCls}">${est == null ? '—' : `$${fmtNum(est, 4)}`}</td>
      <td><span class="badge ${item.status === 'open' ? 'green' : 'amber'}">${esc(stLbl)}</span></td>
      <td><button class="btn danger sm" type="button" data-close-id="${esc(item.id)}">平仓</button></td>
    </tr>`;
  }).join('');
  setHtmlIfChanged($('open-pos-rows'), openRows);
  $('open-pos-empty').classList.toggle('hidden', opens.length > 0);

  // 全量统计（取 key === 'all' 窗口）
  const winAll = (p.stats?.windows || []).find((w) => w.key === 'all');
  const vRows = (winAll?.by_venue || []).map((vs) => {
    const vol = Number(vs.volume_usdt || 0);
    const fee = Number(vs.fee_usdt || 0);
    const rateBp = vol > 0 ? `${((fee / vol) * 10000).toFixed(2)} bp` : '—';
    return `<tr>
      <td><b>${esc(venueLabel(vs.venue))}</b></td>
      <td class="num">$${fmtNum(vs.volume_usdt, 2)}</td>
      <td class="num">${vs.orders || 0}</td>
      <td class="num">$${fmtNum(vs.fee_usdt, 4)}</td>
      <td class="num small muted">${rateBp}</td>
    </tr>`;
  }).join('');
  setHtmlIfChanged($('venue-stats-rows'), vRows || '<tr><td colspan="5" class="empty-msg">暂无成交数据</td></tr>');

  const sRows = (winAll?.by_symbol || []).map((ss) => {
    const netCls = num(ss.net_usdt) > 0 ? 'pos' : (num(ss.net_usdt) < 0 ? 'neg' : '');
    return `<tr>
      <td><b>${esc(ss.symbol)}</b></td>
      <td class="num">${ss.ended || 0}</td>
      <td class="num small">${ss.wins || 0} / ${ss.losses || 0}</td>
      <td class="num ${netCls}">$${fmtNum(ss.net_usdt, 4)}</td>
      <td class="num">$${fmtNum(ss.volume_usdt, 2)}</td>
    </tr>`;
  }).join('');
  setHtmlIfChanged($('symbol-stats-rows'), sRows || '<tr><td colspan="5" class="empty-msg">暂无成交数据</td></tr>');

  // 最近结束
  const closed = p.closed || [];
  $('closed-summary').textContent = `共 ${p.closed_total || 0} 笔（本页 ${closed.length} 笔）` + (p.failed_count ? ` · 可清理未成交 ${p.failed_count} 笔` : '');
  $('btn-clean-failed').classList.toggle('hidden', !p.failed_count);
  const cRows = closed.map((item) => {
    const bd = item.breakdown || {};
    const legsTxt = `${venueLabel(item.long?.venue || bd.long_venue || '')} / ${venueLabel(item.short?.venue || bd.short_venue || '')}`;
    const pricePnl = item.realized_pnl_usdt;
    const fee = bd.total_fee_usdt ?? item.fees_usdt ?? 0;
    const fund = item.funding?.total_usdt ?? 0;
    const net = pricePnl == null ? null : (Number(pricePnl) - Number(fee || 0) + Number(fund || 0));
    const netCls = num(net) > 0 ? 'pos' : (num(net) < 0 ? 'neg' : '');
    const stLbl = POS_STATUS_LABELS[item.status] || item.status;
    return `<tr>
      <td class="mono small">${esc(item.id)}</td>
      <td><b>${esc(item.symbol)}</b></td>
      <td class="small">${esc(legsTxt)}</td>
      <td><span class="badge">${esc(stLbl)}${item.traded === false ? '·未成' : ''}</span></td>
      <td class="small muted">${esc(fmtBj(item.closed_at))}</td>
      <td class="num ${netCls}">${net == null ? '—' : `$${fmtNum(net, 4)}`}</td>
      <td class="small muted" title="${esc(item.note || '')}">${esc((item.note || '').slice(0, 42))}</td>
    </tr>`;
  }).join('');
  setHtmlIfChanged($('closed-pos-rows'), cRows || '<tr><td colspan="7" class="empty-msg">暂无已结束记录</td></tr>');
}

function renderLogs() {
  const logs = state.boot?.engine?.logs || [];
  const box = $('engine-logs');
  const text = logs.join('\n') || '暂无日志';
  if (box.textContent !== text) {
    box.textContent = text;
  }
}

// ===================================================================== 数据拉取
async function loadBootstrap({ syncForm = false } = {}) {
  const { ok, data } = await api('/api/duo/bootstrap');
  if (!ok) return;
  state.boot = data;
  if (syncForm || !state.platformDirty) {
    state.selectedVenues = [...(data.settings?.selected_venues || [])];
    state.disabledPairs = [...(data.settings?.disabled_pairs || [])];
    state.allowBitgetMexc = Boolean(data.settings?.allow_bitget_mexc);
    state.credDraft = {};
    state.platformDirty = false;
    $('platform-dirty-hint').classList.add('hidden');
    renderVenueCheckboxes();
    renderPairPills();
    renderCredForms();
    renderEngineOptions();
    toggleBinanceSection();
  }
  renderProfiles();
  if (data.auto) {
    state.autoData = data.auto;
    if (syncForm || !state.autoDirty) {
      fillAutoForm(data.auto.settings);
    }
    renderAutoStatsAndBanner();
  }
  renderTopbar();
  renderLogs();
  renderAlerts();
}

async function loadSpread() {
  if (state.busySpread || document.hidden) return;
  state.busySpread = true;
  try {
    const params = new URLSearchParams();
    params.set('limit', $('filter-limit').value || '100');
    const pair = $('filter-pair').value;
    if (pair && pair !== 'all') params.set('pair', pair);
    if ($('filter-signal-only').checked) params.set('signal', '1');
    const { ok, data } = await api(`/api/duo/spread?${params.toString()}`);
    if (ok) {
      state.spread = data;
      renderSpreadTable();
      renderTopbar();
    }
  } finally {
    state.busySpread = false;
  }
}

async function loadAuto() {
  const { ok, data } = await api('/api/duo/auto');
  if (!ok) return;
  state.autoData = data;
  const activeInAuto = $('sec-auto').contains(document.activeElement)
    && document.activeElement.matches('input, select');
  if (!state.autoDirty && !activeInAuto) {
    fillAutoForm(data.settings);
  }
  renderAutoStatsAndBanner();
  renderTopbar();
}

async function loadPositions() {
  if (state.busyPos || document.hidden) return;
  state.busyPos = true;
  try {
    const mode = currentMode();
    const { ok, data } = await api(`/api/duo/positions?mode=${encodeURIComponent(mode)}&closed_per_page=25`);
    if (ok) {
      state.positions = data;
      renderPositions();
      renderTopbar();
    }
  } finally {
    state.busyPos = false;
  }
}

async function loadAccounts() {
  const { ok, data } = await api('/api/duo/accounts');
  if (ok) {
    state.accounts = data;
    renderAccounts();
    if (!state.platformDirty) renderVenueCheckboxes();
    renderTopbar();
  }
}

// ===================================================================== 交互动作
async function savePlatformsAndCredentials(forceLiveValue = null) {
  const btn = $('btn-save-platforms');
  const liveBtn = $('btn-toggle-live');
  btn.disabled = true;
  liveBtn.disabled = true;
  try {
    if (Object.keys(state.credDraft).length > 0) {
      const cr = await api('/api/duo/credentials', {
        method: 'POST',
        body: { credentials: state.credDraft, reconnect: false },
      });
      if (!cr.ok) {
        addAlert('error', cr.data.error || '保存 API 密钥失败', 'save_plat');
        return;
      }
      state.credDraft = {};
    }

    const body = {
      selected_venues: state.selectedVenues,
      disabled_pairs: state.disabledPairs,
      allow_bitget_mexc: $('eng-allow-bitget-mexc').checked,
      min_warmup_minutes: Number($('eng-warmup').value || 15),
      hl_book_mode: $('eng-hl-book').value,
      market_slippage_pct: Number($('eng-slippage').value || 0.5),
      max_daily_loss_usdt: Number($('eng-daily-loss').value || 100),
      live_watch_sec: Number($('eng-live-watch').value || 15),
      paper_watch_sec: Number($('eng-paper-watch').value || 15),
      scan_interval_sec: Number($('eng-scan-sec').value || 180),
      alert_net_pct: Number($('eng-alert-pct').value || 0.05),
      hl_ws_orders: $('eng-hl-ws-orders').checked,
      equities_only: $('eng-equities-only').checked,
    };
    if (forceLiveValue !== null) {
      body.live_enabled = Boolean(forceLiveValue);
    }

    const pr = await api('/api/duo/platforms', { method: 'POST', body });
    if (!pr.ok) {
      addAlert('error', pr.data.error || '保存平台设置失败', 'save_plat');
      await loadBootstrap({ syncForm: false });
      return;
    }
    state.platformDirty = false;
    $('platform-dirty-hint').classList.add('hidden');
    if (pr.data.bootstrap) {
      state.boot = pr.data.bootstrap;
      state.selectedVenues = [...state.boot.settings.selected_venues];
      state.disabledPairs = [...state.boot.settings.disabled_pairs];
      state.allowBitgetMexc = Boolean(state.boot.settings.allow_bitget_mexc);
      renderVenueCheckboxes();
      renderPairPills();
      renderCredForms();
      renderEngineOptions();
      toggleBinanceSection();
      renderProfiles();
      renderLogs();
      renderTopbar();
    }
    addAlert(
      forceLiveValue === true ? 'success' : 'info',
      forceLiveValue === true
        ? '实盘账户已连接，正在刷新余额与对账…'
        : (forceLiveValue === false ? '已切回纸面/实时监控模式。' : '已保存勾选平台与加密凭据，引擎已平滑应用。'),
      'save_plat',
    );
    await loadAccounts();
    await loadSpread();
    await loadAuto();
  } catch (e) {
    addAlert('error', `保存出错：${e.message}`, 'save_plat');
  } finally {
    btn.disabled = false;
    liveBtn.disabled = false;
  }
}

async function saveAutoSettings(enabled) {
  let body;
  try {
    body = collectAutoBody(enabled);
  } catch (e) {
    addAlert('error', e.message, 'auto_op');
    return;
  }
  if (enabled && body.mode === 'live' && !(state.autoData?.settings?.enabled && state.autoData?.settings?.mode === 'live')) {
    const typed = window.prompt(
      `即将开启【实盘自动交易】！单腿名义 ${body.size_usdt} USDT。\n确认请输入 LIVE`,
    );
    if ((typed || '').trim() !== 'LIVE') return;
    body.confirm = 'LIVE';
  }
  const { ok, data } = await api('/api/duo/auto', { method: 'POST', body });
  if (!ok) {
    addAlert('error', data.error || '策略参数保存失败', 'auto_op');
    return;
  }
  state.autoDirty = false;
  $('auto-dirty-hint').classList.add('hidden');
  addAlert(
    enabled ? 'success' : 'info',
    enabled ? '自动交易已开启（参数已热生效）' : '已停止新开仓（若手里有仓位，将按退出规则有序平仓）',
    'auto_op',
  );
  await loadAuto();
}

function wireEvents() {
  // 顶栏核心按钮
  $('btn-auto-start').addEventListener('click', () => saveAutoSettings(true));
  $('btn-auto-drain').addEventListener('click', () => saveAutoSettings(false));
  $('btn-auto-save').addEventListener('click', () => {
    const curEnabled = Boolean(state.autoData?.settings?.enabled);
    saveAutoSettings(curEnabled);
  });

  $('btn-close-all').addEventListener('click', async () => {
    const mode = currentMode();
    const typed = window.prompt(`即将紧急平掉当前【${mode === 'live' ? '实盘' : '纸面'}】全部持仓并停止开新仓！\n请输入 CLOSE 确认：`);
    if ((typed || '').trim() !== 'CLOSE') return;
    const { ok, data } = await api('/api/duo/close-all', { method: 'POST', body: { mode } });
    if (!ok) {
      addAlert('error', data.error || '紧急全平失败', 'close_all');
      return;
    }
    const list = data.results || [];
    const failed = list.filter((r) => !r.ok);
    addAlert(
      failed.length ? 'warn' : 'success',
      failed.length
        ? `紧急全平执行完毕：成功 ${list.length - failed.length} 笔，失败 ${failed.length} 笔（请立刻核对！）`
        : (data.message || `已全部平仓（共 ${list.length} 笔）`),
      'close_all',
    );
    await loadPositions();
    await loadAccounts();
  });

  $('btn-reconcile').addEventListener('click', async () => {
    const mode = currentMode();
    const { ok, data } = await api('/api/duo/reconcile', { method: 'POST', body: { mode } });
    if (!ok) {
      addAlert('error', data.error || '重新核对失败', 'recon');
      return;
    }
    addAlert('success', '已完成规则巡检与账户对账刷新。', 'recon');
    await loadPositions();
    await loadAccounts();
  });

  $('btn-refresh-bal').addEventListener('click', async () => {
    await loadAccounts();
    addAlert('info', '已刷新账户余额与对账状态。', 'bal');
  });

  $('btn-resume-pause').addEventListener('click', async () => {
    const { ok, data } = await api('/api/duo/resume', { method: 'POST', body: { paused: false } });
    if (!ok) {
      addAlert('error', data.error || '解除熔断失败', 'resume');
      return;
    }
    addAlert('success', '已解除熔断暂停，允许正常开新仓。', 'resume');
    await loadBootstrap({ syncForm: false });
  });

  $('btn-save-platforms').addEventListener('click', () => savePlatformsAndCredentials(null));
  $('btn-toggle-live').addEventListener('click', () => {
    const goingLive = !state.boot?.settings?.live_enabled;
    if (goingLive) {
      if (!window.confirm('确认连接当前勾选平台的实盘账户吗？（仅连接账户读余额与对账，不会自动下单）')) return;
    } else if (!window.confirm('确认切回纸面/实时监控模式？（若有未平实盘仓位请先平仓）')) {
      return;
    }
    savePlatformsAndCredentials(goingLive);
  });

  $('eng-allow-bitget-mexc').addEventListener('change', () => {
    state.allowBitgetMexc = $('eng-allow-bitget-mexc').checked;
    state.platformDirty = true;
    $('platform-dirty-hint').classList.remove('hidden');
    renderPairPills();
  });
  for (const id of ['eng-warmup', 'eng-hl-book', 'eng-slippage', 'eng-daily-loss', 'eng-live-watch', 'eng-paper-watch', 'eng-scan-sec', 'eng-alert-pct', 'eng-hl-ws-orders', 'eng-equities-only']) {
    $(id).addEventListener('change', () => {
      state.platformDirty = true;
      $('platform-dirty-hint').classList.remove('hidden');
    });
  }

  // 多账号 Profile 管理
  $('btn-profile-new').addEventListener('click', async () => {
    const name = window.prompt('请输入新账号配置名称（如：小号2）：');
    if (!name || !name.trim()) return;
    const { ok, data } = await api('/api/duo/profiles', { method: 'POST', body: { action: 'create', name: name.trim() } });
    if (!ok) return addAlert('error', data.error || '新建失败', 'prof');
    addAlert('success', `已新建账号配置：${name.trim()}`, 'prof');
    await loadBootstrap({ syncForm: false });
  });
  $('btn-profile-switch').addEventListener('click', async () => {
    const pid = $('profile-select').value;
    if (!pid || pid === state.boot?.active_profile_id) return;
    const { ok, data } = await api('/api/duo/profiles', { method: 'POST', body: { action: 'switch', id: pid } });
    if (!ok) return addAlert('error', data.error || '切换失败', 'prof');
    addAlert('info', '已切换账号配置并重载引擎。', 'prof');
    await loadBootstrap({ syncForm: true });
  });
  $('btn-profile-del').addEventListener('click', async () => {
    const pid = $('profile-select').value;
    if (!pid) return;
    if (!window.confirm('确认删除选中的账号配置及其加密凭据？')) return;
    const { ok, data } = await api('/api/duo/profiles', { method: 'POST', body: { action: 'delete', id: pid } });
    if (!ok) return addAlert('error', data.error || '删除失败', 'prof');
    addAlert('info', '已删除账号配置。', 'prof');
    await loadBootstrap({ syncForm: false });
  });

  // 策略表单 dirty 与 bp 实时换算
  for (const el of $('sec-auto').querySelectorAll('input, select')) {
    const mark = () => {
      state.autoDirty = true;
      $('auto-dirty-hint').classList.remove('hidden');
      updateBpHints();
    };
    el.addEventListener('input', mark);
    el.addEventListener('change', mark);
  }

  // 行情筛选
  $('filter-pair').addEventListener('change', loadSpread);
  $('filter-signal-only').addEventListener('change', loadSpread);
  $('filter-limit').addEventListener('change', loadSpread);
  $('filter-search').addEventListener('input', renderSpreadTable);

  // 委托点击：一键「只做此币」
  $('spread-rows').addEventListener('click', (ev) => {
    const btn = ev.target.closest('[data-pick-sym]');
    if (!btn) return;
    const sym = btn.getAttribute('data-pick-sym');
    $('auto-symbols').value = sym;
    state.autoDirty = true;
    $('auto-dirty-hint').classList.remove('hidden');
    addAlert('info', `已将「只做这些币种」填入 ${sym}，请点击「保存策略参数」生效。`, 'pick');
    $('sec-auto').scrollIntoView({ behavior: 'smooth', block: 'start' });
  });

  // 委托点击：单笔平仓
  $('open-pos-rows').addEventListener('click', async (ev) => {
    const btn = ev.target.closest('[data-close-id]');
    if (!btn) return;
    const pid = btn.getAttribute('data-close-id');
    const mode = currentMode();
    if (!window.confirm(`确认平掉仓位 ${pid}？`)) return;
    btn.disabled = true;
    const { ok, data } = await api('/api/duo/close', { method: 'POST', body: { mode, position_id: pid } });
    if (!ok || data.error) {
      addAlert('error', `${pid} 平仓未完成：${data.error || '失败'}`, 'close_one');
    } else {
      addAlert('success', `${pid} 平仓指令已执行完成。`, 'close_one');
    }
    await loadPositions();
    await loadAccounts();
  });

  // 清理未成交记录
  $('btn-clean-failed').addEventListener('click', async () => {
    const mode = currentMode();
    if (!window.confirm('隐藏所有未成交过的记录？（台账原样保留，仅清理页面列表）')) return;
    const { ok, data } = await api('/api/duo/dismiss', {
      method: 'POST',
      body: { mode, ids: [], all_failed: true },
    });
    if (!ok) return addAlert('error', data.error || '清理失败', 'clean');
    await loadPositions();
  });

  // 改密码 & 退出登录
  $('btn-passwd').addEventListener('click', () => {
    $('pw-err').classList.add('hidden');
    $('pw-old').value = '';
    $('pw-new').value = '';
    $('passwd-modal').classList.remove('hidden');
  });
  $('pw-cancel').addEventListener('click', () => $('passwd-modal').classList.add('hidden'));
  $('pw-submit').addEventListener('click', async () => {
    const { ok, data } = await api('/api/auth/password', {
      method: 'POST',
      body: { old_password: $('pw-old').value, new_password: $('pw-new').value },
    });
    if (!ok) {
      $('pw-err').textContent = data.error || '修改失败';
      $('pw-err').classList.remove('hidden');
      return;
    }
    $('passwd-modal').classList.add('hidden');
    addAlert('success', '面板密码已更新。', 'pw');
  });
  $('btn-logout').addEventListener('click', async () => {
    await api('/api/auth/logout', { method: 'POST', body: {} }).catch(() => {});
    location.replace('/');
  });
}

async function init() {
  wireEvents();
  await loadBootstrap({ syncForm: true });
  await Promise.all([loadSpread(), loadAccounts(), loadPositions()]);
  state.timers.push(setInterval(loadSpread, 1500));
  state.timers.push(setInterval(loadAuto, 3000));
  state.timers.push(setInterval(loadPositions, 5000));
  state.timers.push(setInterval(() => loadBootstrap({ syncForm: false }), 10000));
  state.timers.push(setInterval(() => {
    if (state.boot?.settings?.live_enabled && !document.hidden) loadAccounts();
  }, 60000));
}

init().catch((err) => {
  addAlert('error', `控制台初始化失败：${err.message}`, 'init');
});
