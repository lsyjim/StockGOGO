// 題材雷達 // THEME RADAR：總覽（熱圖＋精選股）／題材明細／四象限／排行與推薦
// 題材層的動能、法人、背離等聚合數字只供顯示，不參與任何評分；評級／分數一律讀共用快照。
import { chg, chgFmt } from './core.js';
import { info, withInfo } from './help.js';
import { h, call, runJob, waitJob, state, on, toast, num, price, pctText, dirClass, badge, confirmBox, promptBox,
         modal, goto, setSymbol, store } from './core.js';
import { loadWatchlist, loadThemes, toneClass } from './data.js';
import { accept } from './snapshot.js';
import { openStock } from './stockview.js';

let R = {};
const V = { view: 'overview', id: null, lookback: store.get('theme.lookback', 5), sort: store.get('theme.sort', 'momentum'),
            mode: store.get('theme.mode', 'heat'), rankLb: 1, collapsed: new Set() };
const scan = { jobId: null, snap: null, label: '' };
const busySyms = new Set();

export const openTheme = id => goto(`theme?id=${id}`);

const fmtPct = (v, dec = 1) => (v === null || v === undefined ? '—' : `${v > 0 ? '+' : v < 0 ? '−' : ''}${num(Math.abs(v), dec)}%`);
const md = s => (s ? String(s).slice(5, 10).replace('-', '/') : '—');
const hm = s => (s ? String(s).slice(11, 16) : '');

export function init(root) {
  R.root = root;
  R.crumb = h('div', { class: 'crumb' }, '題材雷達 · THEME RADAR');
  R.title = h('h1', {}, '題材總覽');
  R.tabs = h('div', { class: 'seg', role: 'tablist', 'aria-label': '題材雷達分頁' });
  [['overview', '總覽'], ['quadrant', '四象限'], ['ranking', '排行與推薦']].forEach(([k, l]) =>
    R.tabs.append(h('button', { role: 'tab', 'data-k': k, onclick: () => goto(`theme?view=${k}`) }, l)));
  R.tools = h('div', { style: { display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '8px' } });
  root.append(h('header', { class: 'ph' }, h('div', { style: { marginRight: 'auto' } }, R.crumb, R.title), R.tools));
  R.tabRow = h('div', { style: { display: 'flex', alignItems: 'center', gap: '12px', flexWrap: 'wrap' } }, R.tabs);
  R.progress = h('div', { class: 'tprog', role: 'status', 'aria-live': 'polite' });
  root.append(R.tabRow, R.progress);
  R.body = h('div', { class: 'col' });
  root.append(R.body);
  on('snapshot', evt => { if (R.visible) softRefresh(evt.symbol); });
  on('watchlist', () => { if (R.visible && V.view === 'detail' && R.detail) renderDetail(R.detail); });
  resumeThemeScan();
}

export function show(params) {
  R.visible = true;
  const id = params && params.get('id');
  const view = params && params.get('view');
  V.view = id ? 'detail' : (['quadrant', 'ranking'].includes(view) ? view : 'overview');
  V.id = id ? Number(id) : null;
  R.tabs.querySelectorAll('button').forEach(b => {
    const on_ = b.dataset.k === V.view;
    b.classList.toggle('on', on_); b.setAttribute('aria-selected', String(on_));
  });
  loadWatchlist();
  render();
}

function render() {
  if (V.view !== 'detail') R.crumb.textContent = '題材雷達 · THEME RADAR';
  R.title.textContent = { overview: '題材總覽', detail: '題材明細', quadrant: '動能 × 法人 四象限', ranking: '排行與推薦' }[V.view];
  renderProgress();
  if (V.view === 'overview') return loadOverview();
  if (V.view === 'detail') return loadDetail();
  if (V.view === 'quadrant') return loadOverview();
  if (V.view === 'ranking') return loadRanking();
}

let refreshT = null;
function softRefresh() {
  clearTimeout(refreshT);
  refreshT = setTimeout(() => {
    if (scan.jobId && V.view !== 'detail') return;      // 掃描中不每檔重畫，結束後再刷新
    render();
  }, 600);
}

// ── 共用：工具列、掃描 ─────────────────────────────────────────────────────
function lookbackSeg(value, onPick) {
  const g = h('div', { class: 'seg', role: 'group', 'aria-label': '回看天數' });
  [1, 5, 20].forEach(n => g.append(h('button', { class: value === n ? 'on' : '', 'aria-pressed': String(value === n), onclick: () => onPick(n) }, `${n} 日`)));
  return g;
}

function setTools(...els) { R.tools.innerHTML = ''; R.tools.append(...els.filter(Boolean)); }

function scanBtn(themeId, label = '重新掃描') {
  return h('button', { class: 'btnp', style: { height: '34px', fontSize: '13px' }, disabled: !!scan.jobId,
    onclick: () => startThemeScan(themeId) }, scan.jobId ? '掃描中…' : label);
}

async function startThemeScan(themeId) {
  if (scan.jobId) { toast('題材掃描進行中', 'warn'); return; }
  try {
    const id = await call('start_theme_scan', themeId || null);
    trackScan(id, themeId ? '掃描此題材' : '題材掃描');
  } catch (e) { toast(e.message, 'error'); }
}

async function trackScan(jobId, label) {
  if (scan.jobId === jobId) return;
  scan.jobId = jobId; scan.label = label; scan.snap = null;
  renderProgress(); render();
  let res = null, err = null;
  try { res = await waitJob(jobId, { interval: 900, onProgress: s => { scan.snap = s; renderProgress(); } }); }
  catch (e) { err = e; }
  scan.jobId = null; scan.snap = null;
  if (err) toast(err.cancelled ? `${label}已取消（已完成的部分已保留）` : `${label}失敗：${err.message}`, err.cancelled ? 'warn' : 'error', 8000);
  else if (res.stopped_reason) toast(res.stopped_reason, 'error', 12000);
  else if (res.cancelled) toast(`${label}已取消：完成 ${res.done}/${res.total} 檔（已保留）`, 'warn', 8000);
  else toast(`${label}完成：${res.done}/${res.total} 檔，其中 ${res.reused} 檔沿用今日報告${res.failed ? `，失敗 ${res.failed} 檔` : ''}`, res.failed ? 'warn' : 'ok', 8000);
  if (res && res.chip_note) toast(res.chip_note, 'warn', 10000);
  await loadWatchlist(true);
  render();
}

async function resumeThemeScan() {
  try {
    const j = (await call('jobs_running') || []).find(x => x.kind === 'theme_scan');
    if (j) trackScan(j.id, j.label || '題材掃描');
  } catch { /* ignore */ }
}

function renderProgress(lastRun) {
  const el = R.progress;
  el.innerHTML = '';
  if (scan.jobId) {
    const s = scan.snap || {};
    const pct = Math.round(100 * (s.progress || 0));
    el.append(h('span', {}, '掃描進度'),
      h('div', { class: 'tbar' }, h('i', { style: { width: `${pct}%` } })),
      h('span', { class: 'mono' }, s.message || `${scan.label}準備中…`),
      h('span', { class: 'mono' }, `${Math.round(s.elapsed || 0)} 秒`),
      h('button', { class: 'btn', style: { height: '28px', fontSize: '12px', padding: '0 10px' },
        onclick: () => call('job_cancel', scan.jobId).catch(() => {}) }, '取消'));
    return;
  }
  const r = lastRun || R.lastRun;
  if (!r) { el.append(h('span', {}, '尚未掃描：按「重新掃描」計算題材動能、法人與今日精選股')); return; }
  const st = { done: '完成', cancelled: '已取消', stopped: '已停止' }[r.status] || r.status;
  el.append(h('span', {}, '掃描進度'),
    h('div', { class: 'tbar' }, h('i', { style: { width: `${r.total ? Math.round(100 * r.done / r.total) : 0}%` } })),
    h('span', { class: 'mono' }, `${r.done} / ${r.total} · ${r.is_today ? '' : md(r.finished_at) + ' '}${hm(r.finished_at)} ${st} · 其中 ${r.reused} 檔沿用今日已產生的分析報告`
      + (r.failed ? ` · 失敗 ${r.failed} 檔` : '')));
  if (r.note) el.append(h('span', { style: { color: '#FBBF24' } }, r.note));
}

// ── 總覽 ─────────────────────────────────────────────────────────────
async function loadOverview() {
  const lb = V.lookback;
  let d;
  try { d = await call('theme_overview', lb); }
  catch (e) { R.body.innerHTML = ''; R.body.append(h('div', { class: 'cy empty' }, `讀取失敗：${e.message}`)); return; }
  if (V.view !== 'overview' && V.view !== 'quadrant') return;
  R.ov = d; R.lastRun = d.last_run;
  renderProgress();
  const pick = n => { V.lookback = n; store.set('theme.lookback', n); render(); };
  setTools(
    h('span', { class: 'hchip' }, `題材 ${d.themes.length} 類 · ${d.total_symbols} 檔`),
    d.inst_date ? h('span', { class: 'hchip amber' }, `法人 截至 ${md(d.inst_date)} 收盤`) : null,
    lookbackSeg(lb, pick), scanBtn(null));
  if (V.view === 'quadrant') return renderQuadrant(d);
  R.body.innerHTML = '';
  R.body.append(kpis(d), heatmap(d), picks(d));
}

function kpis(d) {
  const k = d.kpi;
  const card = (label, main, sub) => h('div', { class: 'cy', style: { padding: '14px 16px' } },
    h('div', { style: { fontSize: '12px', color: '#7F9BC2' } }, label),
    h('div', { style: { fontSize: '20px', fontWeight: 700, margin: '4px 0 2px' } }, main), h('div', { style: { fontSize: '12px' } }, sub));
  const taiex = h('span', { class: 'mono' }, '—'), taiexChg = h('span', { class: 'mono' }, '');
  runJob('start_indices', [], { interval: 800 }).then(q => {
    if (q.taiex) { taiex.textContent = num(q.taiex.price, 0); taiexChg.className = `mono ${dirClass(q.taiex.pct)}`; taiexChg.textContent = pctText(q.taiex.pct); }
  }).catch(() => {});
  const lbTxt = `${V.lookback} 日`;
  return h('div', { class: 'kpi4' },
    card(withInfo('動能最強', 'theme.momentum'), k.strongest ? k.strongest.name : '—',
      k.strongest ? h('span', {}, `${lbTxt} `, h('span', { class: `mono ${dirClass(k.strongest.momentum)}` }, pctText(k.strongest.momentum, 1))) : h('span', { class: 'note' }, '尚未掃描')),
    card(withInfo('法人最買超', 'theme.inst_net'), k.most_inst ? k.most_inst.name : '—',
      k.most_inst ? h('span', { style: { color: '#FBBF24' } }, `${k.most_inst.inst_buy}/${k.most_inst.inst_avail} 檔近 5 日三大法人淨買`) : h('span', { class: 'note' }, '尚無法人資料')),
    card('加權指數', taiex, taiexChg),
    card(withInfo('背離警示', 'theme.diverge'), h('span', {}, h('span', { class: 'mono' }, String(k.diverge_count)), ' 個題材'), h('span', { style: { color: '#7F9BC2' } }, '價量與籌碼方向不一致')));
}

const SORTS = { momentum: ['動能', t => t.momentum ?? -999], inst: ['法人', t => t.inst_net ?? -999],
  today: ['今日漲幅', t => t.today ?? -999], count: ['成分股數', t => t.count] };

function heatmap(d) {
  const sortSel = h('select', { class: 'in', style: { height: '34px', fontSize: '12px' }, 'aria-label': '排序',
    onchange: e => { V.sort = e.target.value; store.set('theme.sort', V.sort); render(); } },
    ...Object.entries(SORTS).map(([k, [l]]) => h('option', { value: k }, l)));
  sortSel.value = V.sort;
  const modeSeg = h('div', { class: 'seg', role: 'group', 'aria-label': '檢視' },
    ...[['heat', '熱圖'], ['list', '列表']].map(([k, l]) => h('button', { class: V.mode === k ? 'on' : '', 'aria-pressed': String(V.mode === k),
      onclick: () => { V.mode = k; store.set('theme.mode', k); render(); } }, l)));
  const key = SORTS[V.sort][1];
  const themes = [...d.themes].sort((a, b) => key(b) - key(a));
  const sec = h('section', { class: 'cy', style: { display: 'flex', flexDirection: 'column', gap: '12px' } },
    h('div', { style: { display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '14px' } },
      h('h3', { class: 'st', style: { marginRight: 'auto', fontSize: '16px' } }, '題材熱度 + 法人 ', h('span', { class: 'tag' }, '// HEATMAP')),
      h('span', { class: 'lgd' }, h('i', { style: { width: '12px', height: '10px', background: 'rgba(255,90,90,.6)' } }), ` 填色 = ${V.lookback} 日動能（紅漲綠跌）`),
      h('span', { class: 'lgd' }, h('i', { style: { width: '12px', height: '4px', background: '#FBBF24' } }), ' 底條 = 法人買超家數比'),
      h('span', { class: 'lgd' }, '△ 背離'),
      h('label', { class: 'lgd', style: { color: '#7F9BC2' } }, '排序', sortSel), modeSeg));
  if (V.mode === 'heat') {
    const box = h('div', { class: 'heat' });
    themes.forEach(t => box.append(tile(t)));
    box.append(h('button', { class: 'tile-new', onclick: newTheme }, '＋ 新題材'));
    sec.append(box, h('div', { class: 'note' }, `塊大小依成分股數。點題材進入明細；點「＋ 新題材」直接新增。${d.scanned ? '' : '尚未掃描，數字待「重新掃描」後顯示。'}`));
  } else {
    sec.append(listTable(themes), h('div', { style: { display: 'flex' } }, h('button', { class: 'btn', onclick: newTheme }, '＋ 新題材')));
  }
  return sec;
}

function tileColor(m) {
  if (m === null || m === undefined) return { bg: 'rgba(27,76,138,.18)', bd: '#1B4C8A' };
  const a = Math.min(0.62, 0.14 + 0.044 * Math.abs(m)).toFixed(2);
  return m >= 0 ? { bg: `rgba(255,90,90,${a})`, bd: '#FF5A5A' } : { bg: `rgba(16,150,110,${a})`, bd: '#2FE0A0' };
}

function tile(t) {
  const c = tileColor(t.momentum);
  const grow = Math.min(Math.sqrt(Math.max(t.count, 1)), 5.83).toFixed(2);
  const basis = Math.round(120 + 12 * Math.min(Math.sqrt(Math.max(t.count, 1)), 5.83));
  const ratio = Math.round((t.inst_ratio || 0) * 100);
  const el = h('a', { href: `#/theme?id=${t.id}`, class: 'tile', style: { flex: `${grow} 1 ${basis}px`, background: c.bg, borderColor: c.bd },
    title: `${t.name}\n${V.lookback} 日動能 ${fmtPct(t.momentum)} · 今日 ${fmtPct(t.today)}\n法人：${t.inst_avail ? `${t.inst_buy}/${t.inst_avail} 檔淨買（${t.inst_net > 0 ? '+' : ''}${t.inst_net}）` : '無資料'}\n強勢（A/B）比例 ${num((t.strong_ratio || 0) * 100, 0)}%` },
    t.diverge ? h('span', { class: 'warnico', role: 'img', 'aria-label': '背離', html: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#FBBF24" stroke-width="2.2"><path d="M12 3l10 18H2z"/><path d="M12 10v4M12 17v.5"/></svg>' }) : null,
    h('b', {}, t.name),
    h('div', { class: 'tl' }, h('span', { class: 'mono', style: { fontSize: '15px' } }, t.pending ? '—' : fmtPct(t.momentum)), h('span', { style: { opacity: 0.85 } }, `${t.count} 檔`)),
    h('div', { class: 'tbarb' }, t.inst_avail ? h('i', { style: { width: `${Math.max(ratio, 3)}%`, background: t.inst_net >= 0 ? '#FBBF24' : 'repeating-linear-gradient(90deg,#2FE0A0 0 3px,transparent 3px 6px)' } }) : null));
  return el;
}

function listTable(themes) {
  const tb = h('tbody');
  themes.forEach(t => tb.append(h('tr', { class: 'clickable', onclick: () => openTheme(t.id) },
    h('th', { scope: 'row', style: { textAlign: 'left' } }, t.name, t.diverge ? h('span', { style: { color: '#FBBF24', marginLeft: '6px' }, title: '背離' }, '△') : null),
    h('td', { class: 'mono', style: { textAlign: 'right' } }, t.count),
    h('td', { class: `mono ${dirClass(t.momentum)}`, style: { textAlign: 'right' } }, pctText(t.momentum, 1)),
    h('td', { class: `mono ${dirClass(t.today)}`, style: { textAlign: 'right' } }, pctText(t.today, 1)),
    h('td', { class: 'mono', style: { textAlign: 'right' } }, t.inst_avail ? `${t.inst_buy}/${t.inst_avail}` : '—'),
    h('td', { class: 'mono', style: { textAlign: 'right' } }, `${num((t.strong_ratio || 0) * 100, 0)}%`),
    h('td', { class: 'mono', style: { textAlign: 'right' } }, `${t.up}▲ ${t.down}▼`))));
  return h('div', { class: 'tscroll' }, h('table', { class: 't m' },
    h('thead', {}, h('tr', {}, ...['題材', '家數', `${V.lookback} 日動能`, '今日', '法人淨買家數', 'A/B 比例', '漲 / 跌'].map((x, i) =>
      h('th', { scope: 'col', style: { textAlign: i ? 'right' : 'left' } }, x)))), tb));
}

function stockChips(s) {
  const out = [];
  if (s.grade) out.push(`${s.grade} 級`);
  if (s.rs != null) out.push(`RS 相對強度 ${s.rs}`);
  if ((s.cons_buy || 0) >= 2) out.push(`法人連買 ${s.cons_buy} 日`);
  if ((s.vol_ratio || 0) >= 1.2) out.push(`量增 ${num((s.vol_ratio - 1) * 100, 0)}%`);
  if (s.bias != null) out.push(`乖離 ${num(Math.abs(s.bias), 0)}%`);
  return out.map(t => h('span', { class: 'tchip' }, t));
}

function picks(d) {
  const p = d.picks;
  const sec = h('section', { class: 'cy', style: { display: 'flex', flexDirection: 'column', gap: '4px' } },
    h('div', { style: { display: 'flex', flexWrap: 'wrap', alignItems: 'baseline', gap: '10px', marginBottom: '6px' } },
      h('h3', { class: 'st', style: { fontSize: '16px' } }, '今日精選股 ', h('span', { class: 'tag' }, '// TOP PICKS')),
      h('span', { class: 'note' }, '五因子全中：A/B 級・RS 相對強度 ≥ 80・法人連買・量增・低乖離且非背離（評級讀今日共用報告）', info('theme.five', '五因子'))));
  if (!p.full.length) sec.append(h('div', { class: 'note', style: { padding: '8px 4px' } },
    d.scanned ? '今日沒有五因子全中的個股。' : '尚未掃描，按「重新掃描」後產生。'));
  p.full.forEach((s, i) => sec.append(h('a', { href: '#', class: 'pick', onclick: e => { e.preventDefault(); openStock(s.symbol); } },
    h('span', { class: 'mono', style: { width: '18px', color: '#7F9BC2' } }, i + 1),
    h('span', { class: 'mono', style: { color: '#7F9BC2' } }, s.symbol), h('b', {}, s.name),
    h('span', { class: 'mono' }, price(s.price)), h('span', { class: `mono ${dirClass(s.chg1)}` }, pctText(s.chg1, 1)),
    ...stockChips(s), h('span', { style: { marginLeft: 'auto', fontSize: '12px', color: '#7F9BC2' } }, s.theme))));
  if (p.near.length) {
    sec.append(h('div', { style: { fontSize: '12px', color: '#B9CCE8', margin: '10px 0 0' } },
      `差一項候選（4/5）・觀察名單${p.near_total > p.near.length ? `（前 ${p.near.length} / ${p.near_total}）` : ''}`));
    p.near.forEach(s => sec.append(h('a', { href: '#', class: 'pick near', onclick: e => { e.preventDefault(); openStock(s.symbol); } },
      h('span', { style: { width: '18px', color: '#7F9BC2' } }, '›'), h('span', { class: 'mono', style: { color: '#7F9BC2' } }, s.symbol), s.name,
      h('span', { class: 'misschip' }, `缺：${s.miss_label}`), h('span', { style: { marginLeft: 'auto', fontSize: '12px', color: '#7F9BC2' } }, s.theme))));
  }
  return sec;
}

// ── 四象限 ────────────────────────────────────────────────────────────
const QUADS = [
  ['ul', '跌但法人買 △', '#FDE68A', t => t.momentum < 0 && t.inst_net > 0],
  ['ur', '量價籌俱揚', '#FF8A8A', t => t.momentum >= 0 && t.inst_net > 0],
  ['lr', '漲但法人賣 △', '#FDE68A', t => t.momentum >= 0 && t.inst_net <= 0],
  ['ll', '弱勢續跌', '#2FE0A0', t => t.momentum < 0 && t.inst_net <= 0],
];

function renderQuadrant(d) {
  R.body.innerHTML = '';
  const ts = d.themes.filter(t => t.momentum !== null && t.momentum !== undefined);
  const W = 900, H = 520, cx = W / 2, cy = H / 2;
  const mMax = Math.max(1, ...ts.map(t => Math.abs(t.momentum))) * 1.15;
  const iMax = Math.max(20, ...ts.map(t => Math.abs(t.inst_net))) * 1.15;
  const ns = 'http://www.w3.org/2000/svg';
  let s = `<rect x="${cx}" y="0" width="${cx}" height="${cy}" fill="rgba(255,90,90,.05)"/><rect x="0" y="${cy}" width="${cx}" height="${cy}" fill="rgba(47,224,160,.05)"/>
    <line x1="0" x2="${W}" y1="${cy}" y2="${cy}" stroke="#1B4C8A"/><line x1="${cx}" x2="${cx}" y1="0" y2="${H}" stroke="#1B4C8A"/>
    <text x="${W - 10}" y="${cy - 8}" text-anchor="end" fill="#7F9BC2" font-size="12">${V.lookback} 日動能 →</text>
    <text x="${cx + 8}" y="16" fill="#7F9BC2" font-size="12">↑ 法人買超</text>
    <text x="${W - 14}" y="30" text-anchor="end" fill="#FF8A8A" font-size="14" font-weight="700">量價籌俱揚</text>
    <text x="14" y="30" fill="#FDE68A" font-size="14" font-weight="700">跌但法人買 △</text>
    <text x="14" y="${H - 14}" fill="#2FE0A0" font-size="14" font-weight="700">弱勢續跌</text>
    <text x="${W - 14}" y="${H - 14}" text-anchor="end" fill="#FDE68A" font-size="14" font-weight="700">漲但法人賣 △</text>`;
  const esc = x => String(x).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  [...ts].sort((a, b) => b.count - a.count).forEach(t => {
    const x = cx + (t.momentum / mMax) * (cx - 40);
    const y = cy - (t.inst_net / iMax) * (cy - 30);
    const r = Math.max(12, Math.min(30, 8 + 3.6 * Math.sqrt(t.count)));
    const col = t.momentum >= 0 ? '#FF5A5A' : '#2FE0A0';
    s += `<g class="bub" data-id="${t.id}" tabindex="0" role="link" aria-label="${esc(t.name)}：動能 ${fmtPct(t.momentum)}，法人 ${t.inst_net}">
      <title>${esc(t.name)}\n${V.lookback} 日動能 ${fmtPct(t.momentum)}\n法人淨買指標 ${t.inst_net}（${t.inst_buy}/${t.inst_avail} 檔）\n${t.count} 檔</title>
      <circle cx="${x.toFixed(0)}" cy="${y.toFixed(0)}" r="${r.toFixed(0)}" fill="${col}" fill-opacity=".35" stroke="${col}"/>
      <text x="${x.toFixed(0)}" y="${(y + r + 13).toFixed(0)}" text-anchor="middle" fill="#DCEBFF" font-size="11">${esc(t.name)}</text></g>`;
  });
  const svgWrap = h('div', { html: `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="題材動能與法人四象限泡泡圖" style="width:100%;height:auto;display:block">${s}</svg>` });
  svgWrap.querySelectorAll('g.bub').forEach(g => {
    g.style.cursor = 'pointer';
    g.addEventListener('click', () => openTheme(g.dataset.id));
    g.addEventListener('keydown', e => { if (e.key === 'Enter') openTheme(g.dataset.id); });
  });
  void ns;
  const lists = h('div', { class: 'col', style: { flex: '1 1 280px', gap: '12px' } });
  [QUADS[1], QUADS[2], QUADS[0], QUADS[3]].forEach(([, label, color, fn]) => {
    const items = ts.filter(fn).sort((a, b) => b.momentum - a.momentum);
    const sec = h('section', { class: 'cy', style: { padding: '14px 16px' } },
      h('div', { style: { fontWeight: 700, color, marginBottom: '6px' } }, `${label} `, h('span', { class: 'mono', style: { color: '#7F9BC2', fontWeight: 400 } }, items.length)));
    if (!items.length) sec.append(h('div', { class: 'note' }, '—'));
    items.forEach(t => sec.append(h('a', { href: `#/theme?id=${t.id}`, class: 'qrow' }, h('span', {}, t.name),
      h('span', { class: `mono ${dirClass(t.momentum)}` }, pctText(t.momentum, 1)))));
    lists.append(sec);
  });
  R.body.append(h('div', { class: 'row', style: { alignItems: 'flex-start' } },
    h('section', { class: 'cy', style: { flex: '3 1 640px', minWidth: 0 } }, svgWrap,
      h('div', { class: 'note', style: { marginTop: '8px' } }, ts.length
        ? `泡泡大小 = 成分股數；顏色 = 動能方向；縱軸 = 法人淨買指標（買超家數比換算 −100～+100）。點泡泡進入題材明細。`
        : '尚未掃描，按「重新掃描」後顯示。')), lists));
}

// ── 排行與推薦 ──────────────────────────────────────────────────────────
async function loadRanking() {
  let rk, rec;
  try { [rk, rec] = await Promise.all([call('theme_ranking', V.rankLb), call('theme_recommended')]); }
  catch (e) { R.body.innerHTML = ''; R.body.append(h('div', { class: 'cy empty' }, `讀取失敗：${e.message}`)); return; }
  if (V.view !== 'ranking') return;
  R.lastRun = rk.last_run; renderProgress();
  const lbLabel = { 1: '今日', 5: '5 日', 20: '20 日' };
  const seg = h('div', { class: 'seg', role: 'group', 'aria-label': '區間' }, ...[1, 5, 20].map(n =>
    h('button', { class: V.rankLb === n ? 'on' : '', 'aria-pressed': String(V.rankLb === n), onclick: () => { V.rankLb = n; render(); } }, lbLabel[n])));
  setTools(seg, scanBtn(null));
  const tt = h('tbody');
  if (!rk.themes.length) tt.append(h('tr', {}, h('td', { colspan: 4, class: 'empty' }, '尚未掃描')));
  rk.themes.forEach((t, i) => tt.append(h('tr', { class: 'clickable', onclick: () => openTheme(t.id) },
    h('td', { class: 'mono', style: { color: '#7F9BC2' } }, i + 1), h('th', { scope: 'row', style: { textAlign: 'left' } }, t.name),
    h('td', { class: 'mono', style: { textAlign: 'right' } }, t.count),
    h('td', { class: `mono ${dirClass(t.avg)}`, style: { textAlign: 'right' } }, pctText(t.avg)))));
  const st = h('tbody');
  if (!rk.stocks.length) st.append(h('tr', {}, h('td', { colspan: 4, class: 'empty' }, '尚未掃描')));
  rk.stocks.forEach((s, i) => st.append(h('tr', { class: 'clickable', onclick: () => openStock(s.symbol) },
    h('td', { class: 'mono', style: { color: '#7F9BC2' } }, i + 1),
    h('th', { scope: 'row', style: { textAlign: 'left' } }, s.name || s.symbol, h('span', { class: 'mono', style: { color: '#7F9BC2', marginLeft: '6px', fontSize: '12px' } }, s.symbol)),
    h('td', { style: { color: '#B9CCE8', fontSize: '13px' } }, s.theme),
    h('td', { class: `mono ${dirClass(s.chg)}`, style: { textAlign: 'right' } }, pctText(s.chg)))));
  const rt = h('tbody');
  if (!rec.length) rt.append(h('tr', {}, h('td', { colspan: 6, class: 'empty' }, '目前題材成分股中沒有 A／B 級的共用報告')));
  rec.forEach(r => rt.append(h('tr', {},
    h('th', { scope: 'row', style: { textAlign: 'left' } }, h('a', { href: '#', onclick: e => { e.preventDefault(); openStock(r.symbol); } }, r.name || r.symbol),
      h('span', { class: 'mono', style: { color: '#7F9BC2', marginLeft: '6px', fontSize: '12px' } }, r.symbol)),
    h('td', { style: { color: '#B9CCE8', fontSize: '13px' } }, r.theme),
    h('td', {}, badge(r.grade)),
    h('td', { class: 'mono', style: { textAlign: 'right' } }, r.rs != null ? Math.round(r.rs) : '—'),
    h('td', { class: 'mono', style: { fontSize: '12px', color: r.valid_today ? '#B5F4FF' : '#FBBF24' } }, r.stamp + (r.stale ? ' · 舊介面較新' : r.valid_today ? '' : ' · 非今日')),
    h('td', { style: { textAlign: 'right' } }, h('button', { class: 'btn sm', onclick: () => { setSymbol(r.symbol); goto('report'); } }, '查看報告')))));
  const tbl = (head, body, align) => h('div', { class: 'tscroll' }, h('table', { class: 't m' },
    h('thead', {}, h('tr', {}, ...head.map((x, i) => h('th', { scope: 'col', style: { textAlign: align[i] || 'left' } }, x)))), body));
  R.body.innerHTML = '';
  R.body.append(
    h('div', { class: 'row', style: { alignItems: 'flex-start' } },
      h('section', { class: 'cy flush', style: { flex: '1 1 380px', minWidth: 0 } },
        h('h3', { class: 'st', style: { padding: '0 20px 12px' } }, '題材排行 ', h('span', { class: 'tag' }, '// THEMES')),
        tbl(['#', '題材', '家數', `平均漲幅（${lbLabel[V.rankLb]}）`], tt, ['left', 'left', 'right', 'right'])),
      h('section', { class: 'cy flush', style: { flex: '1 1 380px', minWidth: 0 } },
        h('h3', { class: 'st', style: { padding: '0 20px 12px' } }, '個股排行 ', h('span', { class: 'tag' }, '// STOCKS'), h('span', { class: 'note', style: { marginLeft: '8px' } }, '前 30 名')),
        tbl(['#', '股票', '題材', `漲幅（${lbLabel[V.rankLb]}）`], st, ['left', 'left', 'left', 'right']))),
    h('section', { class: 'cy flush' },
      h('div', { style: { display: 'flex', alignItems: 'baseline', gap: '10px', padding: '0 20px 12px', flexWrap: 'wrap' } },
        h('h3', { class: 'st' }, '推薦名單 ', h('span', { class: 'tag' }, '// RECOMMEND')),
        h('span', { class: 'note' }, '題材成分股中共用報告為 A／B 級者；A 優先，再依 RS 由高到低。評級直接讀報告快照。')),
      tbl(['股票', '題材', '訊號', withInfo('RS 相對強度', 'rs'), '報告時間 · 來源', ''], rt, ['left', 'left', 'left', 'right', 'left', 'right'])),
    h('div', { class: 'note' }, '排行數字取自題材掃描的當日快取（只供顯示，不參與評分）。'));
}

// ── 題材明細 ───────────────────────────────────────────────────────────
async function loadDetail() {
  let d;
  try { d = await call('theme_detail', V.id, V.lookback); }
  catch (e) {
    R.body.innerHTML = '';
    R.body.append(h('div', { class: 'cy empty' }, `讀取失敗：${e.message}`, h('div', { style: { marginTop: '12px' } },
      h('button', { class: 'btn', onclick: () => goto('theme') }, '返回題材總覽'))));
    return;
  }
  if (V.view !== 'detail' || d.id !== V.id) return;
  R.detail = d;
  R.lastRun = d.last_run; renderProgress();
  if (!V.seen) V.seen = new Set();
  if (!V.seen.has(d.id)) {               // 同設計稿：第一個子題材展開，其餘先收合
    V.seen.add(d.id);
    d.subs.forEach((s, i) => { if (i > 0) V.collapsed.add(`s${s.id}`); });
  }
  renderDetail(d);
}

function biasBadge(a) {
  if (a.momentum === null || a.momentum === undefined) return h('span', { class: 'soft flat' }, '待掃描');
  const dir = a.momentum >= 0 ? '偏多' : '偏空';
  const sub = a.diverge ? '分歧' : (a.inst_net > 20 ? '法人同步' : a.inst_net < -20 ? '法人反向' : '法人中性');
  return h('span', { class: `soft ${a.diverge ? 'amber' : dirClass(a.momentum)}` }, `${dir}・${sub}`);
}

function renderDetail(d) {
  R.crumb.innerHTML = '';
  R.crumb.append(h('a', { href: '#/theme' }, '題材雷達'), ' › 題材明細');
  R.title.textContent = d.name;
  const pick = n => { V.lookback = n; store.set('theme.lookback', n); loadDetail(); };
  setTools(lookbackSeg(V.lookback, pick),
    h('button', { class: 'btn', style: { height: '34px', fontSize: '13px' }, onclick: () => renameTheme(d) }, '改名'),
    h('button', { class: 'btn danger', style: { height: '34px', fontSize: '13px' }, onclick: () => deleteTheme(d) }, '刪除題材'),
    h('button', { class: 'btn', style: { height: '34px', fontSize: '13px' }, onclick: () => addSub(d) }, '＋ 子題材'),
    scanBtn(d.id, '掃描此題材'));
  const a = d.agg;
  const stat = (k, v) => h('div', { class: 'stat' }, h('div', { class: 'k' }, k), h('div', { class: 'v' }, v));
  const head = h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: '10px', alignItems: 'center' } },
    stat(withInfo(`${V.lookback} 日動能`, 'theme.momentum'), h('span', { class: dirClass(a.momentum) }, pctText(a.momentum, 1))),
    stat(withInfo('法人', 'theme.inst_net'), a.inst_avail ? h('span', { class: dirClass(a.inst_net) }, `${a.inst_buy}/${a.inst_avail} 檔淨買`) : '—'),
    stat('家數', `${d.count} 檔`),
    stat('今日報告覆蓋', `${d.reports_today} / ${d.count}`),
    biasBadge(a),
    h('span', { class: 'note', style: { marginLeft: 'auto' } }, '動能、法人等題材數字只供顯示，不參與評分'));
  R.body.innerHTML = '';
  R.body.append(head);
  if (d.members.length || !d.subs.length) R.body.append(memberBlock(d, null, '未分子題材', d.members, null));
  d.subs.forEach((s, i) => R.body.append(memberBlock(d, s, s.name, s.members, s.agg, i)));
}

function memberBlock(d, sub, title, members, agg, idx) {
  const key = sub ? `s${sub.id}` : `t${d.id}`;
  const collapsed = V.collapsed.has(key);
  const tb = h('tbody');
  members.forEach((m, i) => tb.append(memberRow(d, m, i)));
  if (!members.length) tb.append(h('tr', {}, h('td', { colspan: 12, class: 'empty' }, '尚無成分股')));
  const addIn = h('input', { class: 'in', placeholder: '代號或名稱', style: { width: '180px', height: '34px' },
    onkeydown: e => { if (e.key === 'Enter') addMember(d, sub, addIn); } });
  tb.append(h('tr', { class: 'addrow' }, h('td', { colspan: 12 },
    h('div', { style: { display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' } },
      h('span', { style: { color: '#5FE6FF' } }, `＋ 新增個股到「${title}」`), addIn,
      h('span', { class: 'note' }, '名稱自動帶出；查無時可手動輸入（標示為手動）'),
      h('button', { class: 'btnp', style: { height: '34px', marginLeft: 'auto' }, onclick: () => addMember(d, sub, addIn) }, '加入')))));
  const toggle = () => { collapsed ? V.collapsed.delete(key) : V.collapsed.add(key); renderDetail(d); };
  const subTools = sub ? h('span', { style: { display: 'flex', gap: '6px', marginLeft: '8px' } },
    h('button', { class: 'btn sm', title: '上移', disabled: idx === 0, onclick: () => moveSub(d, idx, -1) }, '↑'),
    h('button', { class: 'btn sm', title: '下移', disabled: idx === d.subs.length - 1, onclick: () => moveSub(d, idx, 1) }, '↓'),
    h('button', { class: 'btn sm', onclick: () => renameSub(sub) }, '改名'),
    h('button', { class: 'btn sm danger', onclick: () => deleteSub(sub) }, '刪除')) : null;
  return h('section', { class: 'cy flush' },
    h('div', { style: { display: 'flex', alignItems: 'center', gap: '12px', padding: '0 20px 12px', flexWrap: 'wrap' } },
      h('button', { class: 'btn sm', 'aria-expanded': String(!collapsed), onclick: toggle }, collapsed ? '▸' : '▾'),
      h('h3', { class: 'st' }, title),
      agg && agg.momentum !== null && agg.momentum !== undefined ? h('span', { class: 'note' }, '動能 ', h('span', { class: `mono ${dirClass(agg.momentum)}` }, pctText(agg.momentum, 1))) : null,
      agg && agg.inst_avail ? h('span', { class: 'note', title: '法人淨買指標（−100～+100）' }, '法人 ', chg(agg.inst_net, { dec: 0, style: 'sign' })) : null,
      agg && agg.diverge ? h('span', { style: { color: '#FBBF24' }, title: '價量與籌碼方向不一致' }, '△ 背離') : null,
      h('span', { class: 'note' }, `${members.length} 檔`), subTools),
    collapsed ? null : h('div', { class: 'tscroll' }, h('table', { class: 't c' },
      h('thead', {}, h('tr', {}, ...['#', '代號 名稱', '現價', '今日', `${V.lookback === 1 ? 5 : V.lookback} 日`, withInfo('RS 相對強度', 'rs'), '法人（張）', '訊號', '分析報告', '自選', '移除'].map((x, i) =>
        h('th', { scope: 'col', style: { textAlign: [2, 3, 4, 5, 6].includes(i) ? 'right' : [9, 10].includes(i) ? 'center' : 'left' } }, x)))),
      tb)));
}

function memberRow(d, m, i) {
  const x = m.metrics || {};
  const sn = m.snapshot;
  const lb = V.lookback === 1 ? 5 : V.lookback;
  const chg = x[`chg${lb}`];
  let rep;
  if (busySyms.has(m.symbol)) rep = h('span', { class: 'busy' }, h('span', { class: 'spinner' }), '分析中…');
  else if (sn && sn.valid_today) rep = h('span', { class: 'repcell' },
    h('a', { href: '#', onclick: e => { e.preventDefault(); setSymbol(m.symbol); goto('report'); } }, '查看報告'),
    h('span', { class: 'note mono' }, `今日 ${sn.stamp}`));
  else if (sn) rep = h('span', { class: 'repcell' },
    h('button', { class: 'btn sm', onclick: () => regen(m.symbol) }, '更新報告'),
    h('span', { class: 'note mono', style: { color: sn.stale ? '#FBBF24' : null } }, sn.stale ? '舊介面較新' : `上次 ${md(sn.generated_at)}`));
  else rep = h('button', { class: 'btn sm', onclick: () => regen(m.symbol) }, '產生報告');
  const inWl = m.in_watchlist;
  return h('tr', {},
    h('td', { class: 'mono', style: { color: '#7F9BC2' } }, i + 1),
    h('th', { scope: 'row', style: { textAlign: 'left', fontWeight: 500 } },
      h('a', { href: '#', onclick: e => { e.preventDefault(); openStock(m.symbol, { onChanged: () => loadDetail() }); } },
        h('span', { class: 'mono', style: { color: '#7F9BC2', marginRight: '8px' } }, m.symbol), m.name || '—'),
      m.in_master ? null : h('span', { class: 'note', style: { marginLeft: '6px' }, title: '手動輸入的名稱（不在股票主檔）' }, '手動')),
    h('td', { class: 'mono', style: { textAlign: 'right' } }, price(x.price)),
    h('td', { class: `mono ${dirClass(x.chg1)}`, style: { textAlign: 'right' } }, pctText(x.chg1, 1)),
    h('td', { class: `mono ${dirClass(chg)}`, style: { textAlign: 'right' } }, pctText(chg, 1)),
    h('td', { class: 'mono', style: { textAlign: 'right' } }, x.rs ?? '—'),
    (() => { const f = x.inst_ok ? chgFmt(x.inst, { dec: 0, style: 'sign' }) : { text: '—', cls: 'flat' };
      return h('td', { class: `mono ${f.cls}`, style: { textAlign: 'right' },
        title: x.inst_ok ? `外資 ${chgFmt(x.foreign_5d, { dec: 0, style: 'sign' }).text}／投信 ${chgFmt(x.trust_5d, { dec: 0, style: 'sign' }).text}／自營 ${chgFmt(x.dealer_5d, { dec: 0, style: 'sign' }).text}（近 5 日，張）` : '無法人資料' }, f.text); })(),
    h('td', { style: { whiteSpace: 'nowrap' } }, sn ? h('span', { style: { display: 'inline-flex', gap: '6px', alignItems: 'center' } }, badge(sn.grade, false, 'small'),
      sn.short_act ? h('span', { class: `soft ${toneClass(sn.short_act)}`, title: sn.short_act, style: { display: 'inline-block', maxWidth: '130px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', verticalAlign: 'middle' } }, sn.short_act) : null) : h('span', { class: 'note' }, '—')),
    h('td', {}, rep),
    h('td', { style: { textAlign: 'center' } }, inWl
      ? h('span', { class: 'star on', title: '已在自選（移除請到自選清單頁）', 'aria-label': '已在自選' }, '★')
      : h('button', { class: 'star', title: '加入自選清單', 'aria-label': `把 ${m.symbol} 加入自選`, onclick: () => addWatch(m) }, '☆')),
    h('td', { style: { textAlign: 'center' } }, h('button', { class: 'xbtn', title: '從此題材移除（不影響自選清單）', 'aria-label': `從題材移除 ${m.symbol}`, onclick: () => removeMember(d, m) }, '×')));
}

async function regen(sym) {
  if (busySyms.has(sym)) return;
  busySyms.add(sym);
  if (R.detail) renderDetail(R.detail);
  try {
    const p = await runJob('start_reanalyze', [sym, 'manual', null]);
    accept(p);
    toast(`${sym} 報告已產生（${p.snapshot.stamp}）`, 'ok');
  } catch (e) { toast(`${sym} 分析失敗：${e.message}`, 'error'); }
  busySyms.delete(sym);
  if (V.view === 'detail') loadDetail();
}

async function addWatch(m) {
  const ok = await confirmBox('加入自選清單', `把 ${m.name || ''} ${m.symbol} 加入自選清單？\n（與舊介面相同的自選清單，兩邊都看得到；移除請到自選清單頁。）`, '加入');
  if (!ok) return;
  try {
    const r = await call('add_stocks', [m.symbol], false);
    if (r.added.length) toast(`已加入自選：${m.symbol}`, 'ok');
    else if (r.over_limit.length) toast(`自選股已達上限（${r.limit} 筆）`, 'warn');
    else toast('該股票已在自選股中', 'warn');
    await loadWatchlist(true);
    loadDetail();
  } catch (e) { toast(e.message, 'error'); }
}

// ── 題材維護 ───────────────────────────────────────────────────────────
async function newTheme() {
  const nameIn = h('input', { class: 'in' });
  const subsIn = h('textarea', { class: 'in', rows: 3, placeholder: '每行一個子題材（可留空）', style: { height: '84px', padding: '8px 12px' } });
  const r = await modal({ title: '新增題材', content: h('div', { class: 'col', style: { gap: '12px' } },
    h('label', { class: 'lb' }, '題材名稱', nameIn), h('label', { class: 'lb' }, '子題材（選填）', subsIn)),
    actions: [{ label: '取消', value: null }, { label: '新增', primary: true, value: () => ({ name: nameIn.value, subs: subsIn.value.split('\n') }) }] });
  if (!r || !r.name.trim()) return;
  try {
    const id = await call('theme_create', r.name.trim(), r.subs.map(s => s.trim()).filter(Boolean));
    toast(`已新增題材「${r.name.trim()}」`, 'ok');
    await loadThemes();
    openTheme(id);
  } catch (e) { toast(e.message, 'error'); }
}

async function renameTheme(d) {
  const n = await promptBox('題材改名', '題材名稱', d.name);
  if (!n || !n.trim() || n.trim() === d.name) return;
  try { await call('theme_rename', d.id, n.trim()); await loadThemes(); loadDetail(); } catch (e) { toast(e.message, 'error'); }
}

async function deleteTheme(d) {
  const ok = await confirmBox('刪除題材', `刪除「${d.name}」？\n其子題材與 ${d.count} 檔成分股紀錄會一併從題材雷達移除。\n不會影響自選清單、分析報告與舊介面。此動作無法復原。`, '刪除', true);
  if (!ok) return;
  try { await call('theme_delete', d.id); toast(`已刪除題材「${d.name}」`, 'ok'); await loadThemes(); goto('theme'); }
  catch (e) { toast(e.message, 'error'); }
}

async function addSub(d) {
  const n = await promptBox(`新增子題材到「${d.name}」`, '子題材名稱');
  if (!n || !n.trim()) return;
  try { await call('theme_sub_create', d.id, n.trim()); loadDetail(); } catch (e) { toast(e.message, 'error'); }
}

async function renameSub(s) {
  const n = await promptBox('子題材改名', '子題材名稱', s.name);
  if (!n || !n.trim() || n.trim() === s.name) return;
  try { await call('theme_sub_rename', s.id, n.trim()); loadDetail(); } catch (e) { toast(e.message, 'error'); }
}

async function deleteSub(s) {
  const ok = await confirmBox('刪除子題材', `刪除子題材「${s.name}」與其中 ${s.members.length} 檔成分股紀錄？\n不會影響自選清單與分析報告。此動作無法復原。`, '刪除', true);
  if (!ok) return;
  try { await call('theme_sub_delete', s.id); loadDetail(); } catch (e) { toast(e.message, 'error'); }
}

async function moveSub(d, idx, dir) {
  const ids = d.subs.map(s => s.id);
  const j = idx + dir;
  if (j < 0 || j >= ids.length) return;
  [ids[idx], ids[j]] = [ids[j], ids[idx]];
  try { await call('theme_sub_reorder', d.id, ids); loadDetail(); } catch (e) { toast(e.message, 'error'); }
}

async function addMember(d, sub, input) {
  const q = input.value.trim();
  if (!q) { input.focus(); return; }
  try {
    let r = await call('theme_member_add', d.id, q, sub ? sub.id : null, null);
    if (r.need_name) {
      const n = await promptBox('查無此股票名稱', `股票主檔找不到「${r.symbol}」。輸入名稱後以手動方式加入（標示為手動）：`);
      if (!n || !n.trim()) return;
      r = await call('theme_member_add', d.id, r.symbol, sub ? sub.id : null, n.trim());
    }
    toast(`已加入 ${r.name || ''} ${r.symbol}${r.in_master ? '' : '（手動名稱）'}`, 'ok');
    input.value = '';
    loadDetail();
  } catch (e) { toast(e.message, 'error'); }
}

async function removeMember(d, m) {
  const ok = await confirmBox('從題材移除', `把 ${m.name || ''} ${m.symbol} 從「${d.name}」移除？\n只影響題材雷達，不會從自選清單移除，也不刪除分析報告。`, '移除', true);
  if (!ok) return;
  try { await call('theme_member_remove', m.id); loadDetail(); } catch (e) { toast(e.message, 'error'); }
}
