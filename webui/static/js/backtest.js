// 回測（v2）：用現有評級系統逐日回測。三種模式：策略回測／訊號統計／組合回測。
// 計算全部在後端 backtest_v2；這裡只負責設定、進度、圖表與表格。舊版四個教科書策略不在新介面出現。
import { h, call, waitJob, state, toast, num, chgFmt, store, badge } from './core.js';
import { lineChart, priceChart, resetButton } from './charts.js';
import { info, withInfo } from './help.js';

let R = {};
let opts = null;
let mode = store.get('bt2.mode', 'strategy');
const results = {};
let hosts = [];
let jobId = null;

const COLORS = ['#38E1FF', '#FBBF24', '#FF5A5A', '#A78BFA', '#2FE0A0', '#F472B6'];
const TITLES = { strategy: '策略回測', signals: '訊號統計', portfolio: '組合回測' };
const iso = d => d.toISOString().slice(0, 10);

const pct = (v, dec = 2, style = 'sign') => { const f = chgFmt(v, { dec, pct: true, style }); return h('span', { class: `mono ${f.cls}` }, f.text); };
const plain = (v, dec = 1, unit = '') => (v === null || v === undefined ? '—' : `${num(v, dec)}${unit}`);
const TD = { textAlign: 'right' };

export function init(root) {
  R.root = root;
  R.title = h('h1', {}, TITLES[mode]);
  R.tabs = h('div', { class: 'bt-tabs', role: 'tablist', 'aria-label': '回測模式' },
    ...Object.entries(TITLES).map(([k, t]) => h('button', { role: 'tab', 'aria-selected': String(k === mode), 'data-k': k,
      onclick: () => switchMode(k) }, t)));
  root.append(h('header', { class: 'ph' },
    h('div', { style: { marginRight: 'auto' } }, h('div', { class: 'crumb' }, '回測 · 用你的評級系統'), R.title), R.tabs));
  R.side = h('div', { class: 'bt-side' });
  R.main = h('div', { class: 'bt-main' });
  root.append(h('div', { class: 'bt-wrap' }, R.side, R.main));
  call('bt2_options').then(o => { opts = o; renderSide(); renderMain(); })
    .catch(e => { R.side.append(h('div', { class: 'up' }, `載入回測設定失敗：${e.message}`)); });
}

export function show() {
  if (R.sym && !R.sym.value && state.symbol) R.sym.value = state.symbol;
}

function switchMode(k) {
  if (k === mode) return;
  mode = k; store.set('bt2.mode', k);
  R.title.textContent = TITLES[k];
  [...R.tabs.children].forEach(b => b.setAttribute('aria-selected', String(b.dataset.k === k)));
  renderSide(); renderMain();
}

// ── 設定面板 ────────────────────────────────────────────────────────────
function seg(items, cur, onPick) {
  const box = h('div', { class: 'seg', role: 'group' });
  items.forEach(([k, label]) => {
    const b = h('button', { type: 'button', class: k === cur ? 'on' : '', 'aria-pressed': String(k === cur) }, label);
    b.onclick = () => {
      [...box.children].forEach(x => { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', String(x === b)); });
      onPick(k);
    };
    box.append(b);
  });
  return box;
}

const cfgVal = (key, dflt) => store.get(`bt2.${key}`, dflt);
function keep(key, el) { el.addEventListener('change', () => store.set(`bt2.${key}`, el.value)); return el; }

function renderSide() {
  R.side.innerHTML = '';
  if (!opts) return;
  const sec = h('section', { class: 'cy', style: { padding: '18px', display: 'flex', flexDirection: 'column', gap: '14px' } },
    h('h3', { class: 'st', style: { margin: 0 } }, mode === 'signals' ? '統計設定 ' : '回測設定 ', h('span', { class: 'tag' }, '// SETUP')));
  R.side.append(sec);
  const today = new Date();
  R.target = cfgVal(`${mode}.target`, mode === 'strategy' ? 'single' : 'watchlist');
  const targets = mode === 'strategy' ? [['single', '單檔'], ['watchlist', '自選清單'], ['theme', '題材']]
    : [['watchlist', '自選清單'], ['theme_all', '題材雷達全部'], ['theme', '指定題材']];
  if (!targets.some(t => t[0] === R.target)) R.target = targets[0][0];
  R.sym = keep('symbol', h('input', { class: 'in', value: cfgVal('symbol', state.symbol || '2330'), placeholder: '股票代號，如 2330', 'aria-label': '股票代號' }));
  R.theme = keep('theme', h('select', { class: 'in', 'aria-label': '題材' },
    ...(opts.themes || []).map(t => h('option', { value: t.id }, `${t.name}（${t.count} 檔）`))));
  if (cfgVal('theme')) R.theme.value = cfgVal('theme');
  const symRow = h('label', { class: 'lb' }, '股票', R.sym);
  const themeRow = h('label', { class: 'lb' }, '題材', R.theme);
  const wlNote = h('div', { class: 'bt-sub' }, `自選清單共 ${opts.watchlist_count} 檔（台股）`);
  const syncTarget = () => {
    symRow.classList.toggle('hidden', R.target !== 'single');
    themeRow.classList.toggle('hidden', R.target !== 'theme');
    wlNote.classList.toggle('hidden', R.target !== 'watchlist');
  };
  sec.append(h('div', { class: 'lb' }, mode === 'signals' ? '範圍' : '標的',
    seg(targets, R.target, k => { R.target = k; store.set(`bt2.${mode}.target`, k); syncTarget(); })), symRow, themeRow, wlNote);
  syncTarget();
  const two = new Date(today); two.setFullYear(two.getFullYear() - 2);
  R.start = keep('start', h('input', { class: 'in mono', type: 'date', min: opts.history_start, max: iso(today), value: cfgVal('start', iso(two)), 'aria-label': '開始日期' }));
  R.end = keep('end', h('input', { class: 'in mono', type: 'date', min: opts.history_start, max: iso(today), value: cfgVal('end', iso(today)), 'aria-label': '結束日期' }));
  sec.append(h('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(2,minmax(0,1fr))', gap: '8px' } },
    h('label', { class: 'lb' }, '開始', R.start), h('label', { class: 'lb' }, '結束', R.end)));

  if (mode === 'signals') {
    R.holds = keep('holds', h('input', { class: 'in mono', value: cfgVal('holds', '5,10,20'), 'aria-label': '持有天數' }));
    sec.append(h('label', { class: 'lb' }, withInfo('持有天數（逗號分隔）', 'bt.signals.holds'), R.holds));
  } else {
    R.entry = keep('entry', h('select', { class: 'in', style: { width: '100%' }, 'aria-label': '進場規則' },
      h('option', { value: 'A' }, '出現 A 級 → 隔日開盤買進'), h('option', { value: 'AB' }, '出現 A 或 B 級 → 隔日開盤買進')));
    R.entry.value = cfgVal('entry', 'A');
    sec.append(h('div', {}, h('div', { class: 'bt-h' }, '進場規則', info('bt.entry', '進場規則')), R.entry));
    sec.append(exitRulesBox());
  }
  if (mode === 'portfolio') {
    R.capital = keep('capital', h('input', { class: 'in mono', value: cfgVal('capital', '1,000,000'), 'aria-label': '初始資金' }));
    R.bench = keep('bench', h('select', { class: 'in', 'aria-label': '對照基準' }, h('option', { value: '0050' }, '0050 買入持有'), h('option', { value: 'TAIEX' }, '加權指數')));
    R.bench.value = cfgVal('bench', '0050');
    sec.append(h('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(2,minmax(0,1fr))', gap: '8px' } },
      h('label', { class: 'lb' }, withInfo('初始資金', 'bt.portfolio.sizing'), R.capital),
      h('label', { class: 'lb' }, withInfo('對照基準', 'bt.portfolio.benchmark'), R.bench)));
  }
  R.disc = keep('disc', h('input', { class: 'in mono', value: cfgVal('disc', '1'), 'aria-label': '手續費折扣', style: { width: '60px', height: '28px', fontSize: '12px' } }));
  R.slip = keep('slip', h('input', { class: 'in mono', value: cfgVal('slip', '0.1'), 'aria-label': '滑價（%）', style: { width: '56px', height: '28px', fontSize: '12px' } }));
  sec.append(h('div', {}, h('div', { class: 'bt-h' }, '成本與成交', info(mode === 'signals' ? 'bt.signals.cost' : 'bt.cost', '成本與成交')),
    h('div', { style: { fontSize: '12px', color: '#B9CCE8', lineHeight: 2 } }, '手續費 0.1425% × 折扣 ', R.disc,
      mode === 'signals' ? '　證交稅 0.3%（不含滑價，同 signal_backtest）' : h('span', {}, '　證交稅 0.3%　滑價 ', R.slip, ' %'))));
  if (mode === 'strategy') {
    R.split = keep('split', h('select', { class: 'in', 'aria-label': '樣本內外切分' },
      h('option', { value: '0.7' }, '前 70% 樣本內／後 30% 樣本外'), h('option', { value: '0.6' }, '前 60%／後 40%'),
      h('option', { value: '0.8' }, '前 80%／後 20%'), h('option', { value: '0' }, '不切分')));
    R.split.value = cfgVal('split', '0.7');
    sec.append(h('label', { class: 'lb' }, withInfo('過度擬合檢查', 'bt.split'), R.split));
  }
  R.force = h('input', { type: 'checkbox' });
  sec.append(h('label', { class: 'bt-rule', style: { borderTop: 0 } }, R.force, '重新計算評級（忽略快取）', info('bt.grade_cache', '評級快取')));
  R.runBtn = h('button', { class: 'btnp', style: { height: '46px', fontSize: '15px', width: '100%' }, onclick: run }, mode === 'signals' ? '執行統計' : '執行回測');
  R.cancelBtn = h('button', { class: 'btn hidden', style: { height: '46px' }, onclick: () => jobId && call('job_cancel', jobId).catch(() => {}) }, '取消');
  R.prog = h('div', { class: 'bt-sub', role: 'status', 'aria-live': 'polite' });
  sec.append(h('div', { style: { display: 'flex', gap: '8px' } }, R.runBtn, R.cancelBtn),
    R.prog, h('div', { style: { fontSize: '11px', color: '#7F9BC2' } }, '逐日只用當日以前的資料重算評級（防前視）；收盤出訊號、隔日開盤成交。'));
}

function exitRulesBox() {
  const box = h('div', {}, h('div', { class: 'bt-h' }, mode === 'portfolio' ? '出場規則（可複選，各跑一次比較）' : '出場規則（可複選，會並排比較）', info('bt.exit_rules', '出場規則')));
  const saved = cfgVal('rules', null);
  const on = new Set(saved ? saved.split(',') : opts.default_rules);
  R.rules = {};
  const param = (key, name, dflt, unit) => {
    const el = keep(`p.${key}.${name}`, h('input', { class: 'in mono', value: cfgVal(`p.${key}.${name}`, dflt), 'aria-label': `${key} 參數 ${name}` }));
    R.rules[key].params[name] = el;
    return h('span', { class: 'pl' }, el, unit);
  };
  const saveRules = () => store.set('bt2.rules', Object.entries(R.rules).filter(([, v]) => v.cb.checked).map(([k]) => k).join(','));
  for (const r of opts.rules) {
    const cb = h('input', { type: 'checkbox', checked: on.has(r.key) });
    cb.addEventListener('change', saveRules);
    R.rules[r.key] = { cb, params: {} };
    const row = h('label', { class: 'bt-rule' }, cb, r.label, info(`bt.exit.${r.key}`, r.label));
    if (r.key === 'fixed') row.append(param('fixed', 'n', 20, '日'));
    if (r.key === 'tiered') row.append(h('span', { class: 'pl' }, '減碼'), param('tiered', 'reduce', 50, '%'));
    if (r.key === 'chandelier') row.append(param('chandelier', 'k', 3.0, '× ATR'));
    if (r.key === 'time_stop') row.append(param('time_stop', 'n', 10, '日'));
    box.append(row);
  }
  const wsaved = cfgVal('warnings', null), csaved = cfgVal('confirms', null);
  const won = new Set(wsaved ? wsaved.split(',') : opts.warnings.map(x => x.key));
  const con = new Set(csaved ? csaved.split(',') : opts.confirms.map(x => x.key));
  R.warn = {}; R.conf = {};
  const lst = (items, set, reg, storeKey, prefix) => h('div', { style: { display: 'grid', gap: '2px' } },
    ...items.map(x => {
      const cb = h('input', { type: 'checkbox', checked: set.has(x.key) });
      reg[x.key] = cb;
      cb.addEventListener('change', () => store.set(`bt2.${storeKey}`, Object.entries(reg).filter(([, v]) => v.checked).map(([k]) => k).join(',')));
      return h('label', { class: 'bt-rule', style: { padding: '3px 0', borderTop: 0, fontSize: '12px' } }, cb, x.label, info(`bt.${prefix}.${x.key}`, x.label));
    }));
  box.append(h('details', { style: { marginTop: '6px' } },
    h('summary', { style: { cursor: 'pointer', fontSize: '12px', color: '#5FE6FF' } }, '分級出場的訊號（可單獨開關）'),
    h('div', { class: 'bt-sub', style: { margin: '6px 0 2px' } }, withInfo('預警 → 減碼', 'bt.tiered.warnings')),
    lst(opts.warnings, won, R.warn, 'warnings', 'w'),
    h('div', { class: 'bt-sub', style: { margin: '8px 0 2px' } }, withInfo('確認 → 出清', 'bt.tiered.confirms')),
    lst(opts.confirms, con, R.conf, 'confirms', 'c')));
  return box;
}

function collect() {
  const cfg = { target: R.target, start: R.start.value, end: R.end.value, discount: R.disc.value, force: R.force.checked };
  if (R.target === 'single') cfg.symbol = R.sym.value.trim();
  if (R.target === 'theme') cfg.theme_id = R.theme.value;
  if (mode === 'signals') {
    cfg.holds = R.holds.value.split(/[,，\s]+/).filter(Boolean).map(Number);
    return cfg;
  }
  cfg.slippage = R.slip.value;
  cfg.entry = R.entry.value;
  cfg.rules = Object.entries(R.rules).filter(([, v]) => v.cb.checked).map(([key, v]) => {
    const p = {};
    for (const [n, el] of Object.entries(v.params)) {
      const x = Number(el.value);
      if (!Number.isFinite(x) || x <= 0) throw new Error(`出場規則參數錯誤：${el.getAttribute('aria-label')}`);
      if (key === 'tiered' && n === 'reduce' && x > 100) throw new Error('減碼比例應在 1～100%');
      p[n] = key === 'tiered' && n === 'reduce' ? x / 100 : x;
    }
    return { key, params: p };
  });
  if (!cfg.rules.length) throw new Error('請至少勾選一個出場規則');
  cfg.warnings = Object.entries(R.warn).filter(([, v]) => v.checked).map(([k]) => k);
  cfg.confirms = Object.entries(R.conf).filter(([, v]) => v.checked).map(([k]) => k);
  if (mode === 'strategy') cfg.split = Number(R.split.value);
  if (mode === 'portfolio') { cfg.capital = R.capital.value; cfg.benchmark = R.bench.value; }
  return cfg;
}

async function run() {
  let cfg;
  try { cfg = collect(); } catch (e) { toast(e.message, 'warn'); return; }
  if (!cfg.start || !cfg.end || cfg.start >= cfg.end) { toast('開始日期必須早於結束日期', 'warn'); return; }
  const my = mode;
  R.runBtn.disabled = true; R.cancelBtn.classList.remove('hidden');
  R.prog.textContent = '準備中…';
  try {
    jobId = await call('start_bt2', my, cfg);
    const res = await waitJob(jobId, { onProgress: s => {
      if (mode === my && R.prog) R.prog.textContent = `${s.message || ''}${s.progress != null ? `（${Math.round(s.progress * 100)}%）` : ''}`;
    } });
    results[my] = res;
    if (mode === my) { R.prog.textContent = `完成：${res.label}`; renderMain(); }
  } catch (e) {
    if (R.prog) R.prog.textContent = e.cancelled ? '已取消' : '';
    if (!e.cancelled) toast(`回測失敗：${e.message}`, 'error', 9000);
  } finally {
    jobId = null;
    if (R.runBtn) { R.runBtn.disabled = false; R.cancelBtn.classList.add('hidden'); }
  }
}

// ── 結果 ────────────────────────────────────────────────────────────────
function clearMain() {
  hosts.forEach(x => { try { x.destroy(); } catch (e) { /* ignore */ } });
  hosts = [];
  R.main.innerHTML = '';
}

function renderMain() {
  clearMain();
  const res = results[mode];
  if (!res) {
    R.main.append(h('section', { class: 'cy', style: { padding: '28px', color: '#7F9BC2', lineHeight: 1.8 } },
      mode === 'strategy' ? '設定好標的與出場規則後按「執行回測」。每條出場規則都用同一套 A 級訊號並排比較。'
        : mode === 'signals' ? '統計各評級出現後 5／10／20 日的勝率與期望值（含成本），檢驗評級有沒有鑑別度。'
          : '模擬一個真實帳戶：A 級優先進場、部位大小由 portfolio_engine 決定、不加碼，畫出每日資金曲線並與基準比較。'));
    return;
  }
  try {
    if (mode === 'strategy') renderStrategy(res);
    else if (mode === 'signals') renderSignals(res);
    else renderPortfolio(res);
  } catch (e) {
    console.error(e);
    call('client_log', 'error', `回測結果顯示失敗：${e && e.stack ? e.stack : e}`).catch(() => {});
    R.main.append(h('div', { class: 'up' }, `結果顯示失敗：${e.message}`));
  }
}

function warnBox(res, statsList) {
  const min = opts ? opts.min_trades : 30;
  const msgs = [...(res.warnings || [])];
  if (res.skipped && res.skipped.length) msgs.push(`資料不足而略過：${res.skipped.join('、')}`);
  const low = statsList.filter(x => x.n < min);
  if (low.length) msgs.push(`樣本不足：${low.map(x => `${x.label} ${x.n} 筆`).join('、')}（少於 ${min} 筆，結果容易被單筆交易左右，僅供參考）`);
  return msgs.length ? h('div', { class: 'bt-warn', role: 'note' }, ...msgs.map(m => h('div', {}, '⚠ ', m))) : null;
}

function kpi(label, key, value, sub) {
  return h('div', { class: 'cy' }, h('div', { class: 'k' }, label, info(key, label)), h('div', { class: 'v' }, value), sub ? h('div', { class: 's' }, sub) : null);
}

function ruleTable(res, sel, onPick, portfolio = false) {
  const cols = ['出場規則', '筆數', '每筆期望值', '勝率', '獲利因子', '最大回撤', '平均持有(日)', '平均回吐'];
  const keys = [null, 'bt.sample', 'bt.expectancy', 'bt.win_rate', 'bt.profit_factor', 'bt.max_drawdown', 'bt.avg_hold', 'bt.giveback'];
  return h('section', { class: 'cy', style: { padding: '16px', display: 'flex', flexDirection: 'column', gap: '10px' } },
    h('h3', { class: 'st', style: { margin: 0 } }, '出場規則比較 ', h('span', { class: 'tag' }, '// EXIT RULES'), info('bt.exit_compare', '出場規則比較')),
    h('div', { class: 'tscroll' }, h('table', { class: 't' },
      h('thead', {}, h('tr', {}, ...cols.map((c, i) => h('th', { scope: 'col', style: { textAlign: i ? 'right' : 'left' } }, keys[i] ? withInfo(c, keys[i]) : c)))),
      h('tbody', {}, ...res.results.map((r, i) => {
        const s = r.stats;
        return h('tr', { class: r.key === sel ? 'bt-sel' : '', style: { cursor: 'pointer' }, tabindex: '0', 'aria-selected': String(r.key === sel),
          onclick: () => onPick(r.key), onkeydown: e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onPick(r.key); } } },
          h('th', { scope: 'row', style: { textAlign: 'left', fontWeight: 500 } },
            h('i', { style: { display: 'inline-block', width: '10px', height: '10px', background: COLORS[i % COLORS.length], marginRight: '8px' } }),
            r.label, r.key === res.best ? h('span', { class: 'bt-best' }, '最佳') : null),
          h('td', { class: 'mono', style: TD }, s.n),
          h('td', { style: TD }, pct(s.expectancy)),
          h('td', { class: 'mono', style: TD }, plain(s.win_rate, 1, '%')),
          h('td', { class: 'mono', style: TD }, s.pf_inf ? '∞' : plain(s.profit_factor, 2)),
          h('td', { style: TD }, pct(r.equity_stats.max_drawdown)),
          h('td', { class: 'mono', style: TD }, plain(s.avg_hold, 1)),
          h('td', { class: 'mono', style: TD }, plain(s.avg_giveback, 2, '%')));
      })))),
    h('div', { class: 'bt-sub' }, portfolio ? '點一列切換下方的 KPI、回撤與交易明細。最佳＝樣本達 30 筆的規則中，每筆期望值最高。'
      : '點一列切換下方的 KPI、買賣點與交易明細。最佳＝樣本達 30 筆的規則中，每筆期望值最高（都不足就不標）。'));
}

function equityPanel(res, sel, { base = 1, bench = null, benchLabel = '買入持有' } = {}) {
  const series = res.results.map((r, i) => ({ key: r.key, color: COLORS[i % COLORS.length], width: r.key === sel ? 3 : 2, percent: true }));
  series.push({ key: '__bh', color: '#7F9BC2', dash: true, width: 1, percent: true });
  const toPct = (arr, b) => (arr || []).map(p => ({ time: p.time, value: (p.value / b - 1) * 100 }));
  const data = {};
  res.results.forEach(r => { data[r.key] = toPct(r.equity, base); });
  data.__bh = bench ? toPct(bench, base) : toPct(res.results[0] && res.results[0].buy_hold, base);
  const el = h('div', { class: 'chartbox', style: { height: '260px' } });
  const host = lineChart(el, series, { name: '資金曲線' });
  hosts.push(host);
  const lg = h('div', { class: 'legend bt-lgd', role: 'group', 'aria-label': '顯示／隱藏曲線' },
    ...series.map((s, i) => {
      const label = s.key === '__bh' ? benchLabel : res.results[i].label;
      const b = h('button', { type: 'button', 'aria-pressed': 'true' }, h('i', { style: { background: s.color } }), label);
      b.onclick = () => { const on = b.getAttribute('aria-pressed') !== 'true'; b.setAttribute('aria-pressed', String(on)); host.visible(s.key, on); };
      return b;
    }), h('span', { style: { marginLeft: 'auto' } }, resetButton(host)));
  queueMicrotask(() => host.set(data));
  return h('section', { class: 'cy', style: { padding: '16px', display: 'flex', flexDirection: 'column', gap: '8px' } },
    h('h3', { class: 'st', style: { margin: 0 } }, '資金曲線（累積報酬 %） ', h('span', { class: 'tag' }, '// EQUITY'), info('bt.equity', '資金曲線')), el, lg);
}

function drawdownPanel(r) {
  const el = h('div', { class: 'chartbox', style: { height: '150px' } });
  const host = lineChart(el, [{ key: 'dd', color: '#2FE0A0', area: true, invert: true, percent: true, top: 'rgba(47,224,160,.35)', bottom: 'rgba(47,224,160,.05)' }], { name: '回撤' });
  hosts.push(host);
  queueMicrotask(() => host.set({ dd: r.drawdown }));
  return h('section', { class: 'cy', style: { padding: '16px', display: 'flex', flexDirection: 'column', gap: '8px' } },
    h('div', { class: 'row', style: { alignItems: 'center' } },
      h('h3', { class: 'st', style: { margin: 0, marginRight: 'auto' } }, `回撤：${r.label} `, h('span', { class: 'tag' }, '// DRAWDOWN'), info('bt.drawdown_chart', '回撤圖')),
      resetButton(host)), el);
}

function tradesTable(trades, multi) {
  const head = [...(multi ? ['股票'] : []), '進場', '出場', '出場原因', '報酬', '最大順勢', '最大逆勢', '獲利回吐', '持有'];
  const hk = { 出場原因: 'bt.exit_reason', 報酬: 'bt.trade_ret', 最大順勢: 'bt.mfe', 最大逆勢: 'bt.mae', 獲利回吐: 'bt.giveback', 持有: 'bt.avg_hold' };
  const left = new Set(['股票', '進場', '出場', '出場原因']);
  const rows = trades.slice().reverse();
  const MAX = 300;
  return h('section', { class: 'cy', style: { padding: '16px', display: 'flex', flexDirection: 'column', gap: '10px' } },
    h('h3', { class: 'st', style: { margin: 0 } }, `交易明細（${trades.length} 筆） `, h('span', { class: 'tag' }, '// TRADES')),
    trades.length ? h('div', { class: 'tscroll', style: { maxHeight: '420px', overflow: 'auto' } }, h('table', { class: 't' },
      h('thead', {}, h('tr', {}, ...head.map(c => h('th', { scope: 'col', style: { textAlign: left.has(c) ? 'left' : 'right', position: 'sticky', top: 0, zIndex: 1 } }, hk[c] ? withInfo(c, hk[c]) : c)))),
      h('tbody', {}, ...rows.slice(0, MAX).map(t => h('tr', {},
        multi ? h('td', { class: 'mono' }, t.symbol) : null,
        h('td', { class: 'mono' }, t.entry_date, h('div', { class: 'bt-sub' }, `${t.grade} 級 @ ${num(t.entry_px, 2)}`)),
        h('td', { class: 'mono' }, t.exit_date, h('div', { class: 'bt-sub' }, `@ ${num(t.exit_px, 2)}`)),
        h('td', { style: { fontSize: '12px', maxWidth: '280px' } }, t.reason, t.reduce_reason ? h('div', { class: 'bt-sub' }, `減碼：${t.reduce_reason}`) : null),
        h('td', { style: TD }, pct(t.ret)),
        h('td', { style: TD }, pct(t.mfe)),
        h('td', { style: TD }, pct(t.mae)),
        h('td', { class: 'mono', style: TD }, plain(t.giveback, 2, '%')),
        h('td', { class: 'mono', style: TD }, `${t.held} 日`)))))) : h('div', { class: 'empty' }, '這段期間沒有任何進場訊號。'),
    trades.length > MAX ? h('div', { class: 'bt-sub' }, `只列出最近 ${MAX} 筆；統計數字涵蓋全部 ${trades.length} 筆。`) : null);
}

function isoosBox(r, cut) {
  if (!cut) return null;
  const row = (name, s) => h('tr', {}, h('th', { scope: 'row', style: { textAlign: 'left', fontWeight: 500 } }, name),
    h('td', { class: 'mono', style: TD }, s.n), h('td', { style: TD }, pct(s.expectancy)),
    h('td', { class: 'mono', style: TD }, plain(s.win_rate, 1, '%')),
    h('td', { class: 'mono', style: TD }, s.pf_inf ? '∞' : plain(s.profit_factor, 2)),
    h('td', { class: 'mono', style: { ...TD, color: s.low_sample ? '#FBBF24' : '' } }, s.low_sample ? '樣本不足' : ''));
  return h('section', { class: 'cy', style: { padding: '16px' } },
    h('h3', { class: 'st', style: { margin: '0 0 8px' } }, `樣本內／樣本外：${r.label} `, h('span', { class: 'tag' }, '// IN / OUT OF SAMPLE'), info('bt.split', '過度擬合檢查')),
    h('table', { class: 't' }, h('thead', {}, h('tr', {}, ...['區間', '筆數', '每筆期望值', '勝率', '獲利因子', ''].map((c, i) => h('th', { scope: 'col', style: { textAlign: i ? 'right' : 'left' } }, c)))),
      h('tbody', {}, row(`樣本內（訊號日 < ${cut}）`, r.stats_is), row(`樣本外（訊號日 ≥ ${cut}）`, r.stats_oos))),
    h('div', { class: 'bt-sub', style: { marginTop: '6px' } }, '兩段的期望值方向一致才比較可信；樣本外明顯變差代表可能過度擬合。'));
}

function markerPanel(res, sel, onPick) {
  const syms = Object.keys(res.candles || {});
  if (!syms.length) return null;
  const cur = res.results.find(r => r.key === sel);
  if (!R.mSym || !syms.includes(R.mSym)) R.mSym = syms.find(s => (cur.markers[s] || []).length) || syms[0];
  const ruleSel = h('select', { class: 'in', style: { height: '32px' }, 'aria-label': '顯示規則' },
    ...res.results.map(r => h('option', { value: r.key, selected: r.key === sel }, r.label)));
  ruleSel.onchange = () => onPick(ruleSel.value);
  const symSel = syms.length > 1 ? h('select', { class: 'in', style: { height: '32px' }, 'aria-label': '股票' }, ...syms.map(s => h('option', { value: s, selected: s === R.mSym }, s))) : null;
  const el = h('div', { class: 'chartbox', style: { height: '320px' } });
  const host = priceChart(el, { name: '買賣點 K 線' });
  hosts.push(host);
  const draw = () => {
    const mk = (cur.markers[R.mSym] || []).map(m => (m.kind === 'buy'
      ? { time: m.time, position: 'belowBar', color: '#FF5A5A', shape: 'arrowUp', text: '買' }
      : m.kind === 'reduce' ? { time: m.time, position: 'aboveBar', color: '#FBBF24', shape: 'circle', text: '減' }
        : { time: m.time, position: 'aboveBar', color: '#2FE0A0', shape: 'arrowDown', text: '賣' }));
    host.set({ candles: res.candles[R.mSym], markers: mk });
  };
  if (symSel) symSel.onchange = () => { R.mSym = symSel.value; draw(); };
  queueMicrotask(draw);
  return h('section', { class: 'cy', style: { padding: '16px', display: 'flex', flexDirection: 'column', gap: '8px' } },
    h('div', { class: 'row', style: { alignItems: 'center', gap: '10px' } },
      h('h3', { class: 'st', style: { margin: 0, marginRight: 'auto' } }, '買賣點 ', h('span', { class: 'tag' }, '// MARKERS'), info('bt.markers', '買賣點')),
      symSel, h('span', { class: 'bt-sub' }, '顯示規則'), ruleSel, resetButton(host)),
    el,
    h('div', { class: 'legend' }, h('span', { style: { color: '#FF5A5A' } }, '▲ 買：評級進場（隔日開盤）'), h('span', { style: { color: '#FBBF24' } }, '● 減：預警減碼'),
      h('span', { style: { color: '#2FE0A0' } }, '▼ 賣：出清'), h('span', {}, '價格為還原權值日線')));
}

function renderStrategy(res) {
  R.sel = res.results.some(r => r.key === R.sel) ? R.sel : (res.best || res.results[0].key);
  const r = res.results.find(x => x.key === R.sel);
  const s = r.stats, e = r.equity_stats, b = r.bh_stats;
  const pick = k => { R.sel = k; renderMain(); };
  R.main.append(h('div', { class: 'bt-sub' }, `${res.label}　${res.start} ～ ${res.end}　進場：${res.entry === 'AB' ? 'A 或 B' : 'A'} 級　來回成本 ${num(res.cost.round_trip_pct, 3)}%`,
    res.symbols.length > 1 ? '　（多檔：每檔一個等額子帳戶，資金曲線為等權平均）' : ''));
  const w = warnBox(res, res.results.map(x => ({ label: x.label, n: x.stats.n })));
  if (w) R.main.append(w);
  R.main.append(h('div', { class: 'bt-kpis' },
    kpi('每筆期望值', 'bt.expectancy', pct(s.expectancy), `${r.label}・扣成本後`),
    kpi('勝率（以交易計）', 'bt.win_rate', h('span', { class: 'mono' }, plain(s.win_rate, 1, '%')), `${s.wins} 勝 / ${s.n} 筆`),
    kpi('獲利因子', 'bt.profit_factor', h('span', { class: 'mono' }, s.pf_inf ? '∞' : plain(s.profit_factor, 2)), '總獲利 ÷ 總虧損'),
    kpi('最大回撤', 'bt.max_drawdown', pct(e.max_drawdown), '資金曲線高點回落'),
    kpi('年化報酬', 'bt.annual_return', pct(e.annual_return), h('span', {}, '對照買入持有 ', pct(b.annual_return), info('bt.buy_hold', '買入持有'))),
    kpi('平均持有', 'bt.avg_hold', h('span', { class: 'mono' }, plain(s.avg_hold, 1, ' 日')), `中位報酬 ${plain(s.median, 2, '%')}`),
    kpi('平均獲利回吐', 'bt.giveback', h('span', { class: 'mono' }, plain(s.avg_giveback, 2, '%')), '出場價 vs 持有期最高收盤'),
    kpi('最大順勢／逆勢', 'bt.mfe', h('span', {}, pct(s.avg_mfe, 1), ' / ', pct(s.avg_mae, 1)), h('span', {}, '平均 MFE / MAE', info('bt.mae', '最大逆勢')))));
  R.main.append(ruleTable(res, R.sel, pick));
  const io = isoosBox(r, res.cut);
  if (io) R.main.append(io);
  R.main.append(equityPanel(res, R.sel));
  R.main.append(drawdownPanel(r));
  const mp = markerPanel(res, R.sel, pick);
  if (mp) R.main.append(mp);
  R.main.append(tradesTable(r.trades, res.symbols.length > 1));
  const d = r.deferred || {};
  R.main.append(h('div', { class: 'bt-sub' }, `漲停買不到順延 ${d.buy || 0} 次、跌停賣不掉順延 ${d.sell || 0} 次`, info('bt.limit', '漲跌停順延'),
    `　評級分布（交易日）：${Object.entries(res.grade_dist || {}).map(([g, n]) => `${g} ${n}`).join('、')}`));
}

function renderSignals(res) {
  R.main.append(h('div', { class: 'bt-sub' }, `${res.label}　${res.start} ～ ${res.end}　共 ${res.total} 個訊號樣本　來回成本 ${num(res.cost_pct, 3)}%（手續費折扣 ${res.discount}）`));
  const w = warnBox(res, res.table.map(r => ({ label: r.group, n: r.n })));
  if (w) R.main.append(w);
  const H = res.holds;
  const tbl = h('table', { class: 't' },
    h('thead', {},
      h('tr', {}, h('th', { scope: 'col', rowspan: 2, style: { textAlign: 'left' } }, withInfo('評級', 'bt.signals.groups')),
        h('th', { scope: 'col', rowspan: 2, style: TD }, withInfo('樣本數', 'bt.sample')),
        ...H.map(N => h('th', { scope: 'colgroup', colspan: 2, style: { textAlign: 'center' } }, `${N} 日`))),
      h('tr', {}, ...H.flatMap(() => [h('th', { scope: 'col', style: TD }, withInfo('勝率', 'bt.signals.win_rate')),
        h('th', { scope: 'col', style: TD }, withInfo('期望值', 'bt.signals.expectancy'))]))),
    h('tbody', {}, ...res.table.map(r => h('tr', {},
      h('th', { scope: 'row', style: { textAlign: 'left' } }, r.group === 'R' ? h('span', { class: 'badge gR' }, 'R') : badge(r.group),
        r.group === 'R' ? info('bt.signals.R', 'R 軌') : null),
      h('td', { class: 'mono', style: { ...TD, color: r.low_sample ? '#FBBF24' : '' } }, r.n, r.low_sample ? ' ⚠' : ''),
      ...H.flatMap(N => { const c = r.stats[N]; return [h('td', { class: 'mono', style: TD }, c ? `${num(c.win_rate, 1)}%` : '—'),
        h('td', { style: TD }, c ? pct(c.expectancy) : '—')]; })))));
  R.main.append(h('section', { class: 'cy', style: { padding: '16px', display: 'flex', flexDirection: 'column', gap: '10px' } },
    h('h3', { class: 'st', style: { margin: 0 } }, '評級 × 持有期 ', h('span', { class: 'tag' }, '// GRADE STATS'), info('bt.signals.table', '訊號統計')),
    h('div', { class: 'tscroll' }, tbl),
    h('div', { class: 'bt-sub' }, 'SELL 列的報酬一樣以「買進」計算：期望值越負代表賣訊越有效。R＝R 軌（超跌反彈）訊號，與評級獨立，同一天可同時計入 C 與 R。')));
  R.main.append(expectancyBars(res));
  const tr = res.triggers || [];
  R.main.append(h('section', { class: 'cy', style: { padding: '16px', display: 'flex', flexDirection: 'column', gap: '10px' } },
    h('h3', { class: 'st', style: { margin: 0 } }, 'A 級觸發原因拆解 ', h('span', { class: 'tag' }, '// A TRIGGERS'), info('bt.signals.trigger', 'A 級觸發原因')),
    tr.length ? h('table', { class: 't' }, h('thead', {}, h('tr', {}, ...['主要觸發原因', '樣本', `${res.trigger_hold} 日勝率`, `${res.trigger_hold} 日期望值`].map((c, i) => h('th', { scope: 'col', style: { textAlign: i ? 'right' : 'left' } }, c)))),
      h('tbody', {}, ...tr.map(t => h('tr', {}, h('th', { scope: 'row', style: { textAlign: 'left', fontWeight: 500 } }, t.trigger),
        h('td', { class: 'mono', style: { ...TD, color: t.n < 30 ? '#FBBF24' : '' } }, t.n),
        h('td', { class: 'mono', style: TD }, `${num(t.win_rate, 1)}%`),
        h('td', { style: TD }, pct(t.expectancy)))))) : h('div', { class: 'empty' }, '期間內沒有 A 級訊號。')));
}

function expectancyBars(res) {
  const N = res.holds.includes(20) ? 20 : res.holds[res.holds.length - 1];
  const rows = res.table.map(r => ({ g: r.group, v: r.stats[N] ? r.stats[N].expectancy : null }));
  const max = Math.max(0.5, ...rows.map(r => Math.abs(r.v || 0)));
  const W = 640, RH = 34, H = rows.length * RH + 10, X0 = 70, MID = X0 + (W - X0 - 80) / 2, SC = (W - X0 - 80) / 2 / max;
  const parts = rows.map((r, i) => {
    const y = 6 + i * RH;
    const label = `<text x="${X0 - 12}" y="${y + 20}" fill="#DCEBFF" text-anchor="end" font-size="13">${r.g}</text>`;
    if (r.v === null) return `${label}<text x="${MID + 6}" y="${y + 20}" fill="#7F9BC2" font-size="12">無樣本</text>`;
    const wpx = Math.abs(r.v) * SC, x = r.v >= 0 ? MID : MID - wpx, col = r.v > 0 ? '#FF5A5A' : r.v < 0 ? '#2FE0A0' : '#7F9BC2';
    return `${label}<rect x="${x}" y="${y + 6}" width="${Math.max(1, wpx)}" height="20" fill="${col}" fill-opacity=".75"/>
      <text x="${r.v >= 0 ? x + wpx + 6 : x - 6}" y="${y + 20}" fill="${col}" font-size="12" text-anchor="${r.v >= 0 ? 'start' : 'end'}" font-family="JetBrains Mono, monospace">${r.v > 0 ? '+' : r.v < 0 ? '−' : ''}${Math.abs(r.v).toFixed(2)}%</text>`;
  }).join('');
  const box = h('div', {});
  box.innerHTML = `<svg class="bt-bars" viewBox="0 0 ${W} ${H}" role="img" aria-label="${N} 日期望值長條圖"><line x1="${MID}" x2="${MID}" y1="0" y2="${H}" stroke="#1B4C8A"/>${parts}</svg>`;
  return h('section', { class: 'cy', style: { padding: '16px' } },
    h('h3', { class: 'st', style: { margin: '0 0 8px' } }, `${N} 日期望值（扣成本） `, h('span', { class: 'tag' }, '// EXPECTANCY'), info('bt.signals.expectancy', '期望值')),
    box, h('div', { class: 'bt-sub' }, '評級有鑑別度時，應該 A > B > C，且 SELL 為負。'));
}

function renderPortfolio(res) {
  R.psel = res.results.some(r => r.key === R.psel) ? R.psel : (res.best || res.results[0].key);
  const r = res.results.find(x => x.key === R.psel);
  const s = r.stats, e = r.equity_stats, b = res.bench_stats || {};
  const benchLabel = res.benchmark === 'TAIEX' ? '加權指數' : '0050 買入持有';
  R.main.append(h('div', { class: 'bt-sub' }, `${res.label}　${res.start} ～ ${res.end}　初始資金 ${num(res.capital, 0)}　來回成本 ${num(res.cost.round_trip_pct, 3)}%`));
  const w = warnBox(res, res.results.map(x => ({ label: x.label, n: x.stats.n })));
  if (w) R.main.append(w);
  const es = r.engine_stats || {};
  R.main.append(h('div', { class: 'bt-kpis' },
    kpi('總報酬', 'bt.total_return', pct(e.total_return), h('span', {}, `${benchLabel} `, pct(b.total_return))),
    kpi('年化報酬', 'bt.annual_return', pct(e.annual_return), h('span', {}, `${benchLabel} `, pct(b.annual_return))),
    kpi('最大回撤', 'bt.max_drawdown', pct(e.max_drawdown), h('span', {}, `${benchLabel} `, pct(b.max_drawdown))),
    kpi('夏普值', 'bt.sharpe', h('span', { class: 'mono' }, plain(e.sharpe, 2)), `無風險利率 ${num((e.risk_free || 0) * 100, 2)}%（台灣）`),
    kpi('每筆期望值', 'bt.expectancy', pct(s.expectancy), r.label),
    kpi('勝率（以交易計）', 'bt.win_rate', h('span', { class: 'mono' }, plain(s.win_rate, 1, '%')), `${s.wins} 勝 / ${s.n} 筆`),
    kpi('獲利因子', 'bt.profit_factor', h('span', { class: 'mono' }, s.pf_inf ? '∞' : plain(s.profit_factor, 2)), '總獲利 ÷ 總虧損'),
    kpi('部位管理', 'bt.portfolio.sizing', h('span', { class: 'mono', style: { fontSize: '15px' } }, `拒絕 ${es.rejected || 0} 次`),
      `候選 ${es.candidates || 0}・現金不足 ${es.skip_cash || 0}・順延 ${(es.deferred_buy || 0) + (es.deferred_sell || 0)}`)));
  R.main.append(ruleTable(res, R.psel, k => { R.psel = k; renderMain(); }, true));
  R.main.append(equityPanel(res, R.psel, { base: res.capital, bench: res.bench, benchLabel }));
  R.main.append(drawdownPanel(r));
  R.main.append(tradesTable(r.trades, true));
}
