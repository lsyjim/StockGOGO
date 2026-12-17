// 策略回測：策略／指標以 backtesting.BacktestEngine 實際提供者為準（同舊介面「回測」）
import { h, call, runJob, state, toast, num, dirClass, store } from './core.js';
import { lineChart } from './charts.js';

let R = {};
let opts = null;

const iso = d => d.toISOString().slice(0, 10);

export function init(root) {
  R.root = root;
  R.title = h('h1', {});
  // 「匯出交易明細 CSV」「組合回測」：現有回測功能沒有 → 依規格隱藏（列入待處理清單）
  root.append(h('header', { class: 'ph' },
    h('div', { style: { marginRight: 'auto' } }, h('div', { class: 'crumb' }, '策略回測'), R.title)));

  const today = new Date();
  const start = new Date(today); start.setFullYear(start.getFullYear() - 2);
  R.sym = h('input', { class: 'in', style: { width: '100%' }, value: state.symbol, onkeydown: e => { if (e.key === 'Enter') run(); } });
  R.strategy = h('select', { class: 'in', style: { width: '100%' } });
  R.start = h('input', { class: 'in', type: 'date', value: store.get('bt.start', iso(start)), style: { width: '100%' } });
  R.end = h('input', { class: 'in', type: 'date', value: iso(today), max: iso(today), style: { width: '100%' } });
  R.capital = h('input', { class: 'in mono', value: store.get('bt.capital', '1,000,000'), style: { width: '100%' },
    onblur: () => { const v = Number(String(R.capital.value).replace(/,/g, '')); if (v > 0) R.capital.value = v.toLocaleString('en-US'); } });
  R.slip = h('input', { class: 'in mono', type: 'number', step: '0.05', min: '0', max: '5', style: { width: '100%' } });
  R.runBtn = h('button', { class: 'btnp', style: { width: '100%' }, onclick: run }, '執行回測');
  R.status = h('div', { class: 'note' });
  const f = (lab, el, flex = '1 1 150px') => h('label', { class: 'lb', style: { flex } }, lab, el);
  root.append(h('section', { class: 'cy', style: { display: 'flex', flexDirection: 'column', gap: '12px' } },
    h('div', { class: 'row', style: { alignItems: 'flex-end', gap: '14px' } },
      f('股票', R.sym, '1 1 140px'), f('策略', R.strategy, '1 1 170px'), f('開始', R.start), f('結束', R.end),
      f('初始資金', R.capital), f('滑價（%）', R.slip, '0 1 110px'),
      h('div', { style: { flex: '0 0 140px' } }, R.runBtn)),
    R.status));

  R.kpis = h('div', { style: { display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0, 1fr))', gap: '12px' } });
  root.append(R.kpis);
  renderKpis(null);

  R.eqEl = h('div', { style: { height: '300px' } });
  R.ddEl = h('div', { style: { height: '130px' } });
  R.legend = h('div', { class: 'legend' });
  root.append(h('section', { class: 'cy', style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
    h('div', { style: { display: 'flex', alignItems: 'center', gap: '18px', flexWrap: 'wrap' } },
      h('h3', { class: 'st' }, '淨值曲線 ', h('span', { class: 'tag' }, '// EQUITY CURVE')),
      h('span', { style: { fontSize: '12px', color: '#38E1FF' } }, '━ 策略'),
      h('span', { style: { fontSize: '12px', color: '#B9CCE8' } }, '┄ 買入持有'),
      h('span', { style: { marginLeft: 'auto' } }, R.legend)),
    R.eqEl,
    h('div', { class: 'note' }, '回撤（%）'), R.ddEl));

  R.trades = h('div');
  root.append(h('section', { class: 'cy', style: { display: 'flex', flexDirection: 'column', gap: '10px' } },
    h('h3', { class: 'st' }, '交易明細 ', h('span', { class: 'tag' }, '// TRADES')), R.trades));
  renderTrades(null);
}

export async function show() {
  if (!opts) {
    try {
      opts = await call('backtest_options');
      opts.strategies.forEach(s => R.strategy.append(h('option', { value: s }, s)));
      R.strategy.value = store.get('bt.strategy', opts.strategies[0]);
      if (!R.strategy.value) R.strategy.value = opts.strategies[0];
      R.slip.value = opts.slippage;
    } catch (e) { toast(`回測選項讀取失敗：${e.message}`, 'error'); }
  }
  if (!R.ran) R.sym.value = state.symbol;
  R.title.textContent = `回測 · ${R.sym.value}`;
}

const pct = (v, dec = 2) => (v == null ? '—' : `${v > 0 ? '+' : ''}${num(v, dec)}%`);

function renderKpis(m) {
  m = m || {};
  const card = (k, v, cls, note) => h('div', { class: 'cy', style: { padding: '14px 16px' } },
    h('div', { style: { fontSize: '12px', color: '#7F9BC2' } }, k),
    h('div', { class: `mono ${cls || ''}`, style: { fontSize: '22px', marginTop: '6px' } }, v),
    note ? h('div', { class: 'note', style: { marginTop: '2px' } }, note) : null);
  const arrowPct = v => (v == null ? '—' : `${v > 0 ? '▲' : v < 0 ? '▼' : ''} ${pct(v)}`);
  R.kpis.innerHTML = '';
  R.kpis.append(
    card('總報酬率', arrowPct(m.total_return), dirClass(m.total_return)),
    card('年化報酬率', arrowPct(m.annual_return), dirClass(m.annual_return)),
    card('買入持有報酬', arrowPct(m.buy_hold_return), dirClass(m.buy_hold_return), '對照基準'),
    card('最大回撤', m.max_drawdown == null ? '—' : `${num(m.max_drawdown, 2)}%`, m.max_drawdown < 0 ? 'down' : ''),
    card('Sharpe Ratio', num(m.sharpe_ratio, 2), '', '> 1 為佳'),
    card('Sortino Ratio', num(m.sortino_ratio, 2), ''),
    card('勝率', m.win_rate == null ? '—' : `${num(m.win_rate, 2)}%`, '', m.total_trades != null ? `交易 ${num(m.total_trades, 0)} 次（引擎計數）` : null),
    card('無風險利率', m.risk_free_rate == null ? '—' : `${num(m.risk_free_rate, 2)}%`, ''));
}

function renderTrades(res) {
  R.trades.innerHTML = '';
  const head = h('thead', {}, h('tr', {}, ...['進場日', '出場日', '進場價', '出場價', '報酬', '持有天數', '出場原因'].map(t => h('th', { scope: 'col' }, t))));
  const msg = res ? (res.trades_note || '無交易明細') : '執行回測後顯示';
  R.trades.append(h('div', { class: 'tscroll' }, h('table', { class: 't' }, head,
    h('tbody', {}, h('tr', {}, h('td', { colspan: 7, class: 'empty' }, msg))))));
}

function drawCharts(res) {
  if (!R.eqChart) {
    R.eqChart = lineChart(R.eqEl);
    const intFmt = { type: 'price', precision: 0, minMove: 1 };
    R.eqS = R.eqChart.addLineSeries({ color: '#38E1FF', lineWidth: 2, priceLineVisible: false, priceFormat: intFmt });
    R.bhS = R.eqChart.addLineSeries({ color: '#B9CCE8', lineWidth: 1, lineStyle: 2, priceLineVisible: false, priceFormat: intFmt });
    R.ddChart = lineChart(R.ddEl);
    R.ddS = R.ddChart.addAreaSeries({ lineColor: '#2FE0A0', topColor: 'rgba(47,224,160,.05)', bottomColor: 'rgba(47,224,160,.35)',
      lineWidth: 1, priceLineVisible: false, invertFilledArea: true });
    const sync = (a, b) => a.timeScale().subscribeVisibleLogicalRangeChange(r => { if (r) try { b.timeScale().setVisibleLogicalRange(r); } catch { /* */ } });
    sync(R.eqChart, R.ddChart);
  }
  R.eqS.setData(res.equity || []);
  R.bhS.setData(res.buy_hold || []);
  R.ddS.setData(res.drawdown || []);
  R.eqChart.timeScale().fitContent();
  R.ddChart.timeScale().fitContent();
  R.legend.innerHTML = '';
  R.legend.append(h('span', {}, `期末淨值 `, h('b', { class: 'mono' }, num(res.final_equity, 0))),
    h('span', {}, `初始資金 `, h('b', { class: 'mono' }, num(res.capital, 0))));
}

async function run() {
  const sym = R.sym.value.trim();
  if (!sym) { toast('請輸入股票代號', 'warn'); R.sym.focus(); return; }
  store.set('bt.start', R.start.value);
  store.set('bt.capital', R.capital.value);
  store.set('bt.strategy', R.strategy.value);
  R.runBtn.disabled = true;
  R.title.textContent = `回測 · ${sym}`;
  R.status.innerHTML = '';
  const msg = h('span', {}, '回測中…');
  R.status.append(h('span', { class: 'busy' }, h('span', { class: 'spinner' }), msg));
  try {
    const res = await runJob('start_backtest', [sym, R.strategy.value, R.start.value, R.end.value, R.capital.value, R.slip.value],
      { onProgress: s => { if (s.message) msg.textContent = s.message; } });
    R.ran = true;
    renderKpis(res.metrics);
    drawCharts(res);
    renderTrades(res);
    R.status.textContent = `${res.symbol} · ${res.strategy} · ${res.start} ~ ${res.end} · 滑價 ${res.slippage}%（同舊介面回測引擎；年化、Sharpe 等指標由引擎計算）`;
  } catch (e) {
    R.status.innerHTML = '';
    R.status.append(h('span', { class: 'up' }, `回測失敗：${e.message}`));
  } finally {
    R.runBtn.disabled = false;
  }
}
