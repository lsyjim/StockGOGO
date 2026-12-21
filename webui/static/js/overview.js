// 主畫面：今日總覽 // MARKET OVERVIEW
import { $, h, call, runJob, state, on, toast, num, price, pctText, dirClass, signed, badge, ring, barsSvg,
         sparkline, ICONS, setSymbol, goto, store } from './core.js';
import { info } from './help.js';
import { priceChart, indicatorChart, syncHosts, resetButton } from './charts.js';
import { createAIPanel } from './ai_panel.js';
import { loadWatchlist, loadQuotes, toneClass } from './data.js';
import { confirmScanAll, isScanning, scanStatus } from './scan.js';
import { accept, fetchSnapshot, reportNote } from './snapshot.js';

let R = {};               // DOM refs
let charts = null;
let ai = null;
let seq = 0;              // 切換股票時丟棄過期結果
let chartSeq = 0;         // 切換週期／區間時丟棄過期的 K 線
const view = { interval: store.get('ov.interval', 'D'), range: store.get('ov.range', '6M'), filter: 'all' };

export function init(root) {
  R.root = root;
  R.date = h('div', { class: 'crumb' });
  R.taiex = h('div', { class: 'v' }, '—');
  R.search = h('input', { 'aria-label': '搜尋股票', placeholder: '代號或名稱　⌘K', autocomplete: 'off' });
  R.suggest = h('div', { class: 'suggest hidden' });

  root.append(h('header', { class: 'ph' },
    h('div', { style: { marginRight: 'auto' } }, R.date,
      h('h1', {}, '今日總覽 ', h('span', { class: 'en' }, '// MARKET OVERVIEW'))),
    h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: '10px' } },
      h('div', { class: 'stat' }, h('div', { class: 'k' }, '加權指數'), R.taiex),
      h('div', { class: 'stat', title: '現有模組沒有櫃買指數資料來源（已列入待處理清單）' }, h('div', { class: 'k' }, '櫃買指數'), h('div', { class: 'v muted' }, '—')),
      h('div', { class: 'stat', title: '現有模組沒有全市場外資買賣超資料來源（已列入待處理清單）' }, h('div', { class: 'k' }, '外資買賣超'), h('div', { class: 'v muted' }, '— 億'))),
    h('label', { class: 'searchbox' }, h('span', { html: ICONS.search, style: { lineHeight: 0 } }), R.search, R.suggest)));
  setupSearch();

  // ── 第一列：K 線 + 右欄 ──
  R.code = h('div', { style: { fontSize: '13px', color: '#7F9BC2' } }, '');
  R.name = h('h2', { style: { margin: 0, fontSize: '22px', fontWeight: 700 } }, '');
  R.price = h('div', { class: 'mono', style: { fontSize: '30px', fontWeight: 600 } }, '—');
  R.chg = h('div', { class: 'soft flat mono', style: { fontSize: '13px', marginBottom: '6px', padding: '4px 10px' } }, '—');
  R.intSeg = h('div', { class: 'seg', role: 'group', 'aria-label': '週期' });
  R.rngSeg = h('div', { class: 'seg', role: 'group', 'aria-label': '區間' });
  [['D', '日'], ['W', '週'], ['M', '月']].forEach(([k, l]) => R.intSeg.append(h('button', { 'data-k': k, onclick: () => { view.interval = k; store.set('ov.interval', k); loadChart(); } }, l)));
  ['3M', '6M', '1Y', '3Y'].forEach(k => R.rngSeg.append(h('button', { 'data-k': k, onclick: () => { view.range = k; store.set('ov.range', k); loadChart(); } }, k)));
  R.chartEl = h('div', { class: 'chartbox' });
  R.chartMsg = h('div', { class: 'busy hidden', style: { position: 'absolute', inset: '0', justifyContent: 'center', background: 'rgba(3,8,20,.45)', zIndex: 5 } });
  R.kdVal = h('span', {}); R.rsiVal = h('span', {}); R.macdVal = h('span', {});
  R.kdEl = h('div', { class: 'indchart' }); R.rsiEl = h('div', { class: 'indchart' }); R.macdEl = h('div', { class: 'indchart' });
  R.asOf = h('span', {}, '');

  const chartPanel = h('section', { class: 'cy', style: { flex: '2 1 600px' } },
    h('div', { style: { display: 'flex', flexWrap: 'wrap', alignItems: 'flex-end', gap: '14px', marginBottom: '10px' } },
      h('div', {}, R.code, R.name), R.price, R.chg,
      h('div', { style: { marginLeft: 'auto', display: 'flex', gap: '8px' } }, R.intSeg, R.rngSeg)),
    h('div', { style: { position: 'relative' } }, R.chartEl, R.chartMsg),
    h('div', { class: 'legend' }, h('span', {}, h('span', { style: { color: '#FBBF24' } }, '●'), ' MA5'),
      h('span', {}, h('span', { style: { color: '#38E1FF' } }, '●'), ' MA20'), R.asOf, R.resetSlot = h('span', {}),
      h('span', { style: { marginLeft: 'auto' } }, '指標僅供顯示，不參與評分 · 圖表授權見「關於／授權」')),
    h('div', { class: 'ind3' },
      h('div', { class: 'indbox' }, h('div', { class: 'h' }, h('b', {}, 'KD (9)', info('ind.kd', 'KD')), R.kdVal), R.kdEl),
      h('div', { class: 'indbox' }, h('div', { class: 'h' }, h('b', {}, 'RSI', info('ind.rsi', 'RSI')), R.rsiVal), R.rsiEl),
      h('div', { class: 'indbox' }, h('div', { class: 'h' }, h('b', {}, 'MACD', info('ind.macd', 'MACD')), R.macdVal), R.macdEl)));

  R.ring = h('div', {});
  R.score = h('div', { class: 'mono', style: { fontSize: '24px', fontWeight: 600 } }, '—');
  R.tags = h('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap' } });
  R.overall = h('div', { style: { fontSize: '12px', color: '#B9CCE8' } });
  R.gradeLabel = h('div', { style: { fontSize: '13px', color: '#7F9BC2' } }, '綜合評級');
  R.reportBtn = h('button', { class: 'btn sm', onclick: () => goto('report') }, '完整報告');
  const ratingCard = h('section', { class: 'cy', style: { display: 'flex', alignItems: 'center', gap: '18px' } }, R.ring,
    h('div', { style: { display: 'flex', flexDirection: 'column', gap: '6px', minWidth: 0, flex: 1 } },
      h('div', { style: { display: 'flex', alignItems: 'center' } }, R.gradeLabel, h('span', { style: { marginLeft: 'auto' } }, R.reportBtn)),
      R.score, R.tags, R.overall, R.stamp = h('div', { class: 'note mono', style: { fontSize: '11px' } })));

  R.plan = h('div', { style: { display: 'flex', flexDirection: 'column', gap: '14px' } });
  const planCard = h('section', { class: 'cy', style: { display: 'flex', flexDirection: 'column', gap: '14px' } },
    h('h3', { class: 'st' }, '交易計畫 ', h('span', { class: 'tag' }, '// TRADE PLAN')), R.plan);

  R.inst = h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px' } });
  const instCard = h('section', { class: 'cy', style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
    h('h3', { class: 'st' }, '近 10 日法人（張） ', h('span', { class: 'tag' }, '// INSTITUTIONAL')), R.inst);

  root.append(h('div', { class: 'row' }, chartPanel,
    h('div', { class: 'col', style: { flex: '1 1 320px' } }, ratingCard, planCard, instCard)));

  // ── 第二列：自選清單 + AI ──
  R.filters = h('div', { style: { display: 'flex', gap: '10px', alignItems: 'center' } });
  R.wlBody = h('tbody');
  R.wlNote = h('div', { class: 'note', style: { padding: '8px 20px' } });
  R.scanBtn = h('button', { class: 'btnp', style: { height: '34px', fontSize: '13px', padding: '0 14px' }, onclick: confirmScanAll }, '全部重新分析');
  const wlPanel = h('section', { class: 'cy flush', style: { flex: '2 1 600px' } },
    h('div', { style: { display: 'flex', alignItems: 'center', gap: '10px', padding: '0 20px 12px', flexWrap: 'wrap' } },
      h('h3', { class: 'st', style: { marginRight: 'auto' } }, '自選清單 ', h('span', { class: 'tag' }, '// WATCHLIST')), R.filters, R.scanBtn),
    h('div', { style: { padding: '0 20px 12px' } }, scanStatus({ compact: true })),
    h('div', { class: 'tscroll', style: { maxHeight: '520px' } }, h('table', { class: 't' },
      h('thead', {}, h('tr', {},
        h('th', { scope: 'col', style: { width: '20%', textAlign: 'left' } }, '股票'),
        h('th', { scope: 'col', style: { width: '10%', textAlign: 'center' } }, '評級'),
        h('th', { scope: 'col', style: { width: '9%', textAlign: 'right' }, title: '方向位置分（不含時機分級）' }, '分數'),
        h('th', { scope: 'col', style: { width: '13%', textAlign: 'right' } }, '收盤'),
        h('th', { scope: 'col', style: { width: '13%', textAlign: 'right' } }, '漲跌'),
        h('th', { scope: 'col', style: { width: '20%', textAlign: 'center' } }, '20 日'),
        h('th', { scope: 'col', style: { width: '15%', textAlign: 'left' } }, '建議'))), R.wlBody)), R.wlNote);
  R.ai = h('section', { style: { flex: '1 1 320px' } });
  root.append(h('div', { class: 'row' }, wlPanel, R.ai));
  ai = createAIPanel(R.ai, { variant: 'compact' });

  charts = { main: priceChart(R.chartEl, { onRetry: loadChart }), kd: indicatorChart(R.kdEl, 'kd'),
             rsi: indicatorChart(R.rsiEl, 'rsi'), macd: indicatorChart(R.macdEl, 'macd') };
  syncHosts(charts.main, [charts.kd, charts.rsi, charts.macd]);
  R.resetSlot.append(resetButton(charts.main, charts.kd, charts.rsi, charts.macd));

  on('symbol', () => { if (R.root.classList.contains('active')) loadSymbol(); else R.stale = true; });
  on('watchlist', renderWatchlist);
  on('quotes', renderWatchlist);
  on('scan', () => { R.scanBtn.disabled = isScanning(); });
  on('analysis', p => { if (p.symbol === state.symbol) renderAnalysis(p); });
  // 任何頁面重新分析 → 快照版本更新 → 這裡重抓（舊版本不覆蓋新版本）
  on('snapshot', async evt => {
    if (evt.symbol !== state.symbol) return;
    try { const p = await fetchSnapshot(evt.symbol); if (p && p.symbol === state.symbol) renderAnalysis(p); } catch (e) { /* ignore */ }
  });
  document.addEventListener('keydown', e => { if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); goto('overview'); R.search.focus(); } });
  R.loaded = null;
}

export function show() {
  const b = state.boot;
  R.date.textContent = `${b.today} · ${b.session}`;
  if (R.loaded !== state.symbol || R.stale) { R.stale = false; loadSymbol(); }
  loadIndices();
  loadWatchlist().then(() => loadQuotes());
}

async function loadIndices() {
  try {
    const q = await runJob('start_indices', [], { interval: 800 });
    if (q.taiex) {
      R.taiex.innerHTML = '';
      R.taiex.append(num(q.taiex.price, 0), ' ', h('span', { class: dirClass(q.taiex.pct) }, pctText(q.taiex.pct)));
    }
  } catch (e) { /* 指數失敗不影響主畫面 */ }
}

function markSeg() {
  R.intSeg.querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.k === view.interval));
  R.rngSeg.querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.k === view.range));
}

async function loadSymbol() {
  const sym = state.symbol;
  R.loaded = sym;
  const my = ++seq;
  const row = (state.watchlist || []).find(r => r.symbol === sym);
  R.code.textContent = `${sym} · ${row?.industry || ''}`;
  R.name.textContent = row?.name || sym;
  renderPending();
  loadChart();
  loadInst(sym, my);
  ai.setSymbol(sym, false);
  const cachedPayload = state.analyses[sym];
  if (cachedPayload) renderAnalysis(cachedPayload);
  try {
    // 有今日快照就直接用；沒有才跑一次（來源：個股檢視），結果寫入共用快照
    const p = await runJob('start_quick_analysis', [sym]);
    if (my !== seq) return;
    accept(p);
    renderAnalysis(state.analyses[sym]);
    ai.setReady(true);
  } catch (e) {
    if (my !== seq) return;
    R.overall.textContent = `分析失敗：${e.message}`;
    R.plan.innerHTML = ''; R.plan.append(h('div', { class: 'note' }, '分析失敗，無交易計畫。'));
    if (cachedPayload) ai.setReady(true);
  }
}

async function loadChart() {
  markSeg();
  const sym = state.symbol;
  const my = ++chartSeq;
  R.chartMsg.classList.remove('hidden');
  R.chartMsg.innerHTML = '';
  R.chartMsg.append(h('span', { class: 'spinner' }), '載入 K 線…');
  try {
    const d = await runJob('start_chart', [sym, view.interval, view.range]);
    if (my !== chartSeq || sym !== state.symbol) return;          // 晚到的舊資料不覆蓋新圖
    charts.main.set(d); charts.kd.set(d); charts.rsi.set(d); charts.macd.set(d);
    const L = d.last || {};
    lastBar = { sym, ...L };
    R.kdVal.innerHTML = `<span class="mono" style="color:#FBBF24">K ${num(L.k, 1)}</span> <span class="mono" style="color:#38E1FF">D ${num(L.d, 1)}</span>`;
    R.rsiVal.innerHTML = `<span class="mono" style="color:#A5C8FF">RSI14 ${num(L.rsi, 1)}</span>`;
    R.macdVal.innerHTML = `<span class="mono" style="color:#FBBF24">DIF ${num(L.dif, 2)}</span> <span class="mono" style="color:#38E1FF">MACD ${num(L.macd, 2)}</span> <span class="mono ${L.osc >= 0 ? 'up' : 'down'}">OSC ${signed(L.osc, 2)}</span>`;
    R.asOf.textContent = `資料至 ${L.date || ''}`;
    if (state.analyses[sym]?.price_change == null) setPriceHeader(L.close, L.close - L.prev_close, (L.close / L.prev_close - 1) * 100);
    R.chartMsg.classList.add('hidden');
  } catch (e) {
    if (my !== chartSeq) return;
    R.chartMsg.classList.add('hidden');
    charts.main.fail(e);
  }
}

async function loadInst(sym, my) {
  R.inst.innerHTML = '';
  R.inst.append(h('div', { class: 'busy' }, h('span', { class: 'spinner' }), '讀取法人資料…'));
  try {
    const rows = await call('chip10', sym);
    if (my !== seq) return;
    R.inst.innerHTML = '';
    if (!rows.length) { R.inst.append(h('div', { class: 'note' }, '尚無籌碼資料（交易日曆未同步）')); return; }
    const f = rows.map(r => (r.is_missing ? null : r.foreign_net));
    const t = rows.map(r => (r.is_missing ? null : r.trust_net));
    const sum = a => a.filter(v => v !== null).reduce((x, y) => x + y, 0);
    R.inst.append(
      h('div', { class: 'instrow' }, h('span', { class: 'lab' }, '外資'), barsSvg(f), h('span', { class: `mono ${dirClass(sum(f))}`, style: { fontSize: '12px', marginLeft: 'auto' } }, signed(sum(f)))),
      h('div', { class: 'instrow' }, h('span', { class: 'lab' }, '投信'), barsSvg(t), h('span', { class: `mono ${dirClass(sum(t))}`, style: { fontSize: '12px', marginLeft: 'auto' } }, signed(sum(t)))),
      h('div', { class: 'note' }, `${rows[0].date.slice(5).replace('-', '/')} ~ ${rows[rows.length - 1].date.slice(5).replace('-', '/')} · 紅買綠賣 · 右側為 10 日合計`
        + (rows.some(r => r.is_missing) ? ` · 缺 ${rows.filter(r => r.is_missing).length} 日` : '')));
  } catch (e) {
    R.inst.innerHTML = '';
    R.inst.append(h('div', { class: 'note' }, `法人資料讀取失敗：${e.message}`));
  }
}

function setPriceHeader(p, chg, pct) {
  R.price.textContent = price(p);
  R.chg.className = `soft ${dirClass(chg)} mono`;
  R.chg.style.cssText += ';font-size:13px;margin-bottom:6px;padding:4px 10px';
  R.chg.textContent = (chg === null || chg === undefined || Number.isNaN(chg)) ? '—' : `${chg > 0 ? '▲' : chg < 0 ? '▼' : ''} ${price(Math.abs(chg))} · ${num(Math.abs(pct), 2)}%`;
}

let lastBar = null;

function renderPending() {
  R.ring.innerHTML = ''; R.ring.append(ring(0, '…', false));
  R.score.innerHTML = '<span class="muted" style="font-size:14px">分析中…</span>';
  R.tags.innerHTML = ''; R.overall.textContent = '';
  R.plan.innerHTML = ''; R.plan.append(h('div', { class: 'busy' }, h('span', { class: 'spinner' }), '計算交易計畫…'));
}

function renderAnalysis(p) {
  const v = p.verdict || {};
  const plan = v.plan || {};
  if (p.name) R.name.textContent = String(p.name).replace(new RegExp(`^${p.symbol}\\s*`), '');
  if (p.price_change == null && lastBar && lastBar.sym === p.symbol && lastBar.prev_close) {      // 休市日分析：用 K 線的前一日收盤
    setPriceHeader(lastBar.close, lastBar.close - lastBar.prev_close, (lastBar.close / lastBar.prev_close - 1) * 100);
  } else setPriceHeader(p.current_price, p.price_change, p.price_change_pct);
  R.ring.innerHTML = ''; R.ring.append(ring(v.score, v.grade, plan.is_exit));
  R.gradeLabel.textContent = `綜合評級 · ${v.grade_label || v.grade || '—'}`;
  R.score.innerHTML = '';
  R.score.append(num(v.score, 0), ' ', h('span', { style: { fontSize: '13px', color: '#7F9BC2' } }, '/ 100'));
  R.score.title = '方向位置分：只含方向×位置，不含時機分級，非 A/B/C 買進優先序';
  R.tags.innerHTML = '';
  const ta = v.term_advice || {};
  [['短線', ta.short], ['長線', ta.long]].forEach(([k, a]) => {
    if (a && a.action) R.tags.append(h('span', { class: `soft ${toneClass(a.action)}`, title: a.reason || '' }, `${k} ${a.action}`));
  });
  R.overall.textContent = v.overall_text || '';
  R.stamp.textContent = reportNote(p.snapshot);
  R.stamp.style.color = p.snapshot && p.snapshot.stale ? '#FBBF24' : '';
  if (p.snapshot && p.snapshot.stale) R.stamp.textContent += ' · 舊介面有較新的分析（開完整報告可更新）';
  renderPlan(v, p);
}

function renderPlan(v, p) {
  const pl = v.plan || {};
  R.plan.innerHTML = '';
  const cell = (k, val, cls = '') => h('div', {}, h('div', { class: 'k' }, k), h('div', { class: `mono ${cls}`, style: { fontSize: '17px' } }, val));
  if (pl.is_exit) {
    R.plan.append(h('div', { class: 'plan3' }, cell('出場參考', price(pl.exit_ref)), cell('持有者停損', price(pl.holder_stop), 'down'), cell('下檔風險', price(pl.downside_ref), 'down')),
      h('div', { class: 'note' }, '賣出族：出清 / 避開'));
    return;
  }
  const ez = pl.entry_zone;
  const ezTxt = Array.isArray(ez) && price(ez[0]) !== price(ez[1]) ? `${price(ez[0])}–${price(ez[1])}` : '—';
  R.plan.append(h('div', { class: 'plan3' }, cell('停損', price(pl.stop_loss), 'down'), cell('進場區', ezTxt), cell('目標', price(pl.target), 'up')));
  const stop = Number(pl.stop_loss), tgt = Number(pl.target), cur = Number(p.current_price);
  if (stop > 0 && tgt > stop) {
    const lo = stop - (tgt - stop) * 0.15, hi = tgt + (tgt - stop) * 0.05;
    const pos = x => `${Math.max(0, Math.min(100, (x - lo) / (hi - lo) * 100)).toFixed(1)}%`;
    const bar = h('div', { class: 'planbar', title: '綠：停損以下 ｜ 藍：進場區 ｜ 白線：現價' },
      h('i', { style: { left: 0, width: pos(stop), background: '#2FE0A0', borderRadius: '4px 0 0 4px' } }));
    if (Array.isArray(ez) && Number(ez[1]) > Number(ez[0])) {
      bar.append(h('i', { style: { left: pos(ez[0]), width: `calc(${pos(ez[1])} - ${pos(ez[0])})`, background: '#1D4ED8' } }));
    }
    if (cur > 0) bar.append(h('div', { class: 'mark', style: { left: pos(cur) } }));
    R.plan.append(bar);
  }
  const shares = pl.position_shares;
  const posTxt = pl.position_pct > 0 ? `${num(pl.position_pct, 1)}%${shares ? `（約 ${num(shares / 1000, shares % 1000 ? 1 : 0)} 張）` : ''}` : (pl.position_note || '—');
  R.plan.append(h('div', { style: { display: 'flex', justifyContent: 'space-between', gap: '10px', fontSize: '12px', color: '#7F9BC2' } },
    h('span', {}, `R 倍數 ${pl.rr > 0 ? num(pl.rr, 1) : '—'}`), h('span', { style: { textAlign: 'right' } }, `建議部位 ${posTxt}`)));
}

// 篩選：A／B／C＝grade（verdict 為 A/B/C），賣出＝is_sell 且非 SKIP（與舊介面 _row_matches 相同）
const OV_FILTERS = [
  ['all', '全部', () => true],
  ['A', 'A', r => r.grade === 'A'],
  ['B', 'B', r => r.grade === 'B'],
  ['C', 'C', r => r.grade === 'C'],
  ['SELL', '賣出', r => r.is_sell && !r.is_skip],
];

function renderWatchlist() {
  if (!R.wlBody) return;
  const rows = state.watchlist || [];
  R.filters.innerHTML = '';
  OV_FILTERS.forEach(([k, l, fn]) =>
    R.filters.append(h('button', { class: `pill ${view.filter === k ? 'on' : ''}`, onclick: () => { view.filter = k; renderWatchlist(); } }, `${l} ${rows.filter(fn).length}`)));
  R.filters.append(h('button', { class: 'pill', onclick: () => goto('watchlist') }, '管理'));
  const pass = (OV_FILTERS.find(f => f[0] === view.filter) || OV_FILTERS[0])[2];
  const list = rows.filter(pass);
  R.wlBody.innerHTML = '';
  if (!list.length) {
    R.wlBody.append(h('tr', {}, h('td', { colspan: 7, class: 'empty' }, rows.length ? '沒有符合篩選的股票' : '尚無自選股，請到「自選清單」新增')));
  }
  for (const r of list) {
    const q = state.quotes[r.symbol];
    const tr = h('tr', { class: `clickable ${r.symbol === state.symbol ? 'sel' : ''}`, onclick: () => { setSymbol(r.symbol); window.scrollTo({ top: 0, behavior: 'smooth' }); } },
      h('th', { scope: 'row', style: { textAlign: 'left' } }, h('div', { style: { display: 'flex', flexDirection: 'column' } },
        h('span', { style: { fontWeight: 600 } }, r.name || r.symbol), h('span', { class: 'mono', style: { fontSize: '12px', color: '#7F9BC2' } }, r.symbol))),
      h('td', { style: { textAlign: 'center' } }, r.analyzed ? badge(r.verdict) : h('span', { class: 'muted' }, '—'),
        r.r_signal === 'R-TRADE' ? h('span', { class: 'badge gR small', style: { marginLeft: '4px' }, title: 'R 軌：可交易' }, 'R') : null),
      h('td', { class: 'mono', style: { textAlign: 'right' } }, r.quant_score ? num(r.quant_score, 0) : '—'),
      h('td', { class: 'mono', style: { textAlign: 'right' } }, q ? price(q.close) : '…'),
      h('td', { class: `mono ${q ? dirClass(q.pct) : ''}`, style: { textAlign: 'right' } }, q ? pctText(q.pct) : '…'),
      h('td', { style: { textAlign: 'center' } }, q ? sparkline(q.spark) : ''),
      h('td', { style: { textAlign: 'left', color: '#B9CCE8', maxWidth: '160px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }, title: r.signal }, (r.short_act || r.signal || '').replace('建議', '')));
    R.wlBody.append(tr);
  }
  R.wlNote.textContent = `評級：A 紅、B 琥珀、C／跳過／等待 灰藍、賣出 綠 · 收盤與走勢每次開啟時更新`;
}

function setupSearch() {
  let timer, items = [], idx = -1;
  const pick = it => { R.suggest.classList.add('hidden'); R.search.value = ''; R.search.blur(); setSymbol(it.symbol); };
  R.search.addEventListener('input', () => {
    clearTimeout(timer);
    const q = R.search.value.trim();
    if (!q) { R.suggest.classList.add('hidden'); return; }
    timer = setTimeout(async () => {
      try { items = await call('search', q); } catch { items = []; }
      idx = -1;
      R.suggest.innerHTML = '';
      items.forEach((it, i) => R.suggest.append(h('div', { onmousedown: e => { e.preventDefault(); pick(it); } },
        h('span', { class: 'mono' }, it.symbol), h('span', {}, it.name), h('span', { class: 'muted', style: { marginLeft: 'auto' } }, it.industry))));
      R.suggest.classList.toggle('hidden', !items.length);
    }, 180);
  });
  R.search.addEventListener('keydown', async e => {
    const divs = [...R.suggest.children];
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      idx = (idx + (e.key === 'ArrowDown' ? 1 : -1) + divs.length) % Math.max(1, divs.length);
      divs.forEach((d, i) => d.classList.toggle('on', i === idx));
    } else if (e.key === 'Enter') {
      if (idx >= 0 && items[idx]) return pick(items[idx]);
      if (items[0]) return pick(items[0]);
      try { const r = await call('resolve_symbol', R.search.value); pick(r); } catch (err) { toast(err.message, 'warn'); }
    } else if (e.key === 'Escape') { R.suggest.classList.add('hidden'); R.search.blur(); }
  });
  R.search.addEventListener('blur', () => setTimeout(() => R.suggest.classList.add('hidden'), 150));
}
