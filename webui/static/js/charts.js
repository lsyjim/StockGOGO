// TradingView Lightweight Charts（v4.2.3）包裝：科技藍配色、紅漲綠跌，所有圖表共用同一套規則
//  · 左右邊界鎖定（fixLeftEdge／fixRightEdge、rightOffset 0）：拖不出資料範圍
//  · 最少可視 MIN_BARS 根、最多＝全部資料；載入時剛好填滿；縮放視窗時維持可視範圍
//  · 價格軸不能拖曳縮放（自動縮放），雙擊軸可重置；resetButton(...) 給「重置視圖」
//  · 資料一律清洗（排序、去重、去 NaN／None／≤0），副圖以 whitespace 對齊主圖時間軸
//  · 容器尺寸為 0（隱藏中）時延後建立；出錯時顯示「圖表載入失敗，重試」，並寫入後端 log
//  · 授權標示放在「關於／授權」頁（attributionLogo 關閉）
import { h, call } from './core.js';

const LW = window.LightweightCharts;
export const MIN_BARS = 20;

const C = { text: '#7F9BC2', line: '#12305A', cross: '#38E1FF', crossBg: '#0B3A75' };

export function logChartError(where, e) {
  const msg = `[chart] ${where}: ${(e && (e.stack || e.message)) || e}`;
  console.error(msg);
  call('client_log', 'error', msg).catch(() => {});
}

// ── 資料清洗 ──────────────────────────────────────────────────────────
const okNum = v => typeof v === 'number' && Number.isFinite(v);
const okTime = t => (typeof t === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(t)) || okNum(t);
const tkey = t => (typeof t === 'string' ? t : String(t).padStart(12, '0'));

function sortDedupe(arr) {
  const m = new Map();
  for (const p of arr) m.set(tkey(p.time), p);        // 同一時間保留最後一筆
  return [...m.entries()].sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0)).map(e => e[1]);
}
export function cleanCandles(arr) {
  return sortDedupe((arr || []).filter(p => p && okTime(p.time) && okNum(p.close) && p.close > 0).map(p => {
    const c = p.close;
    const o = okNum(p.open) && p.open > 0 ? p.open : c;
    const hi = Math.max(o, c, okNum(p.high) && p.high > 0 ? p.high : c);
    const lo = Math.min(o, c, okNum(p.low) && p.low > 0 ? p.low : c);
    return { time: p.time, open: o, high: hi, low: lo, close: c };
  }));
}
export function cleanLine(arr, { positive = false } = {}) {
  return sortDedupe((arr || []).filter(p => p && okTime(p.time) && okNum(p.value) && (!positive || p.value > 0))
    .map(p => (p.color ? { time: p.time, value: p.value, color: p.color } : { time: p.time, value: p.value })));
}
/** 依主圖時間軸補 whitespace，讓副圖與主圖的邏輯索引一致（同步縮放不錯位） */
export function alignTo(times, arr) {
  const m = new Map(cleanLine(arr).map(p => [tkey(p.time), p]));
  return times.map(t => m.get(tkey(t)) || { time: t });
}

// ── 建立圖表 ──────────────────────────────────────────────────────────
function createBase(el, { timeAxis = true, interactive = true, extra = {} } = {}) {
  return LW.createChart(el, {
    autoSize: true,
    layout: { background: { type: 'solid', color: 'transparent' }, textColor: C.text,
              fontFamily: "'JetBrains Mono', Menlo, monospace", fontSize: 11, attributionLogo: false },
    grid: { vertLines: { color: 'rgba(56,225,255,.06)' }, horzLines: { color: 'rgba(56,225,255,.08)' } },
    rightPriceScale: { borderColor: C.line, autoScale: true },
    timeScale: { borderColor: C.line, timeVisible: false, visible: timeAxis, rightOffset: 0, fixLeftEdge: true,
                 fixRightEdge: true, lockVisibleTimeRangeOnResize: true, minBarSpacing: 0.5 },
    crosshair: { mode: LW.CrosshairMode.Normal, vertLine: { color: C.cross, labelBackgroundColor: C.crossBg },
                 horzLine: { color: C.cross, labelBackgroundColor: C.crossBg } },
    localization: { locale: 'zh-TW', dateFormat: 'yyyy/MM/dd' },
    handleScroll: interactive ? { mouseWheel: false, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false } : false,
    handleScale: interactive ? { axisPressedMouseMove: { time: true, price: false }, axisDoubleClickReset: { time: true, price: true },
                                 mouseWheel: true, pinch: true } : false,
    ...extra,
  });
}

/** 最少可視 MIN_BARS 根（v4.2 沒有 maxBarSpacing，改以可視邏輯範圍守門） */
function guardMinBars(chart, count) {
  let pending = false;
  chart.timeScale().subscribeVisibleLogicalRangeChange(r => {
    const n = count();
    if (!r || pending || n <= MIN_BARS || r.to - r.from >= MIN_BARS - 1) return;
    pending = true;
    requestAnimationFrame(() => {
      pending = false;
      const c = (r.from + r.to) / 2;
      let from = c - (MIN_BARS - 1) / 2, to = c + (MIN_BARS - 1) / 2;
      if (from < 0) { to -= from; from = 0; }
      if (to > n - 1) { from -= to - (n - 1); to = n - 1; }
      try { chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, from), to }); } catch (e) { /* ignore */ }
    });
  });
}

/** 圖表宿主：延後建立、錯誤保護、重試、銷毀。build(el) → { chart, set(data), count() } */
class Host {
  constructor(el, build, { onRetry, name = 'chart' } = {}) {
    this.el = el; this.build = build; this.onRetry = onRetry; this.name = name;
    this.chart = null; this.api = null; this.data = null; this.pending = false; this.links = [];
    if (!el.style.position) el.style.position = 'relative';
    this.ro = new ResizeObserver(() => { if (this.pending && this._sized()) this._render(); });
    this.ro.observe(el);
  }
  _sized() { return this.el.clientWidth > 0 && this.el.clientHeight > 0; }
  _ensure() {
    if (this.chart) return true;
    if (!this._sized()) return false;
    this.api = this.build(this.el);
    this.chart = this.api.chart;
    guardMinBars(this.chart, () => (this.api && this.api.count ? this.api.count() : 0));
    this.links.forEach(fn => fn());
    return true;
  }
  set(data) { this.data = data; this._render(); }
  _render() {
    if (!this.data) return;
    try {
      if (!this._ensure()) { this.pending = true; return; }
      this.pending = false;
      this.api.set(this.data);
      this.fit();
      this._err(null);
    } catch (e) {
      logChartError(`${this.name} 繪製`, e);
      this._err(e);
    }
  }
  fit() {
    if (!this.chart) return;
    try {
      this.chart.timeScale().fitContent();
      this.chart.priceScale('right').applyOptions({ autoScale: true });
    } catch (e) { /* ignore */ }
  }
  reset() { this.fit(); }
  _err(e) {
    if (this.errEl) { this.errEl.remove(); this.errEl = null; }
    if (!e) return;
    this.errEl = h('div', { class: 'charterr', role: 'alert' }, h('span', {}, '圖表載入失敗'),
      h('button', { class: 'btn sm', onclick: () => this.retry() }, '重試'));
    this.el.append(this.errEl);
  }
  /** 外部（資料抓取失敗）也用同一個錯誤畫面 */
  fail(e) { logChartError(`${this.name} 資料`, e); this._err(e); }
  retry() {
    this._err(null);
    this.destroyChart();
    if (this.onRetry) this.onRetry(); else this._render();
  }
  destroyChart() {
    if (this.chart) { try { this.chart.remove(); } catch (e) { /* ignore */ } }
    this.chart = null; this.api = null;
  }
  destroy() { this.ro.disconnect(); this.destroyChart(); this._err(null); this.data = null; }
  visible(key, on) { if (this.api && this.api.visible) this.api.visible(key, on); }
}

// ── K 線（含 MA5／MA20／量、可選買賣點標記 d.markers）───────────────────
export function priceChart(el, opts = {}) {
  return new Host(el, node => {
    const chart = createBase(node);
    const candles = chart.addCandlestickSeries({
      upColor: '#FF5A5A', downColor: '#2FE0A0', borderUpColor: '#FF5A5A', borderDownColor: '#2FE0A0',
      wickUpColor: '#FF5A5A', wickDownColor: '#2FE0A0', priceLineColor: '#38E1FF',
    });
    const ln = color => chart.addLineSeries({ color, lineWidth: 1.5, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    const ma5 = ln('#FBBF24'), ma20 = ln('#38E1FF');
    const vol = chart.addHistogramSeries({ priceScaleId: 'vol', priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false });
    chart.priceScale('vol').applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    chart.priceScale('right').applyOptions({ scaleMargins: { top: 0.06, bottom: 0.22 } });
    let n = 0;
    return {
      chart,
      count: () => n,
      set(d) {
        const c = cleanCandles(d.candles);
        if (!c.length) throw new Error('沒有有效的 K 線資料');
        const times = c.map(x => x.time);
        n = c.length;
        candles.setData(c);
        ma5.setData(alignTo(times, d.ma5));
        ma20.setData(alignTo(times, d.ma20));
        vol.setData(alignTo(times, d.volume));
        const valid = new Set(times.map(tkey));
        candles.setMarkers((d.markers || []).filter(m => valid.has(tkey(m.time)))
          .sort((a, b) => (tkey(a.time) < tkey(b.time) ? -1 : 1)));
      },
    };
  }, { name: 'K 線', ...opts });
}

// ── 副圖（KD／RSI／MACD）：不能自己縮放，跟主圖同步 ─────────────────────
export function indicatorChart(el, kind, opts = {}) {
  return new Host(el, node => {
    const chart = createBase(node, { timeAxis: false, interactive: false,
      extra: { rightPriceScale: { borderColor: C.line, autoScale: true, scaleMargins: { top: 0.1, bottom: 0.1 } } } });
    const S = {};
    const line = color => chart.addLineSeries({ color, lineWidth: 1.6, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    const guide = (series, v) => series.createPriceLine({ price: v, color: '#1B4C8A', lineWidth: 1, lineStyle: LW.LineStyle.Dashed, axisLabelVisible: false });
    if (kind === 'kd') { S.k = line('#FBBF24'); S.d = line('#38E1FF'); guide(S.k, 80); guide(S.k, 20); }
    else if (kind === 'rsi') { S.rsi = line('#A5C8FF'); guide(S.rsi, 70); guide(S.rsi, 30); }
    else { S.osc = chart.addHistogramSeries({ priceLineVisible: false, lastValueVisible: false }); S.dif = line('#FBBF24'); S.macd = line('#38E1FF'); }
    let n = 0;
    return {
      chart,
      count: () => n,
      set(d) {
        const times = cleanCandles(d.candles).map(x => x.time);
        n = times.length;
        for (const [k, s] of Object.entries(S)) s.setData(alignTo(times, d[k]));
      },
    };
  }, { name: `副圖 ${kind}`, ...opts });
}

// ── 折線（資金曲線、回撤）：series: [{ key, color, width, dash, area, percent }] ─────────
export function lineChart(el, series, opts = {}) {
  return new Host(el, node => {
    const chart = createBase(node, { timeAxis: opts.timeAxis !== false, interactive: opts.interactive !== false });
    const S = {};
    for (const s of series) {
      const fmt = s.percent ? { type: 'custom', formatter: v => `${v.toFixed(1)}%`, minMove: 0.01 } : { type: 'price', precision: 0, minMove: 1 };
      S[s.key] = s.area
        ? chart.addAreaSeries({ lineColor: s.color, topColor: s.top || 'rgba(47,224,160,.05)', bottomColor: s.bottom || 'rgba(47,224,160,.35)',
            lineWidth: s.width || 1, priceLineVisible: false, invertFilledArea: !!s.invert, priceFormat: fmt })
        : chart.addLineSeries({ color: s.color, lineWidth: s.width || 2, lineStyle: s.dash ? 2 : 0, priceLineVisible: false, priceFormat: fmt });
    }
    let n = 0;
    return {
      chart,
      count: () => n,
      set(d) {
        // 以所有序列時間聯集為軸，缺的補 whitespace（各出場規則的序列長度可能不同）
        const all = new Set();
        series.forEach(s => cleanLine(d[s.key]).forEach(p => all.add(p.time)));
        const times = [...all].sort();
        n = times.length;
        series.forEach(s => S[s.key].setData(alignTo(times, d[s.key])));
      },
      visible(key, on) { if (S[key]) S[key].applyOptions({ visible: !!on }); },
    };
  }, { name: opts.name || '折線圖', onRetry: opts.onRetry });
}

/** 主圖拖曳／縮放時同步副圖（副圖本身不可互動）；任一方晚建立都會補連結 */
export function syncHosts(main, subs) {
  const push = () => {
    const r = main.chart && main.chart.timeScale().getVisibleLogicalRange();
    if (!r) return;
    subs.forEach(s => { if (s.chart) { try { s.chart.timeScale().setVisibleLogicalRange(r); } catch (e) { /* ignore */ } } });
  };
  main.links.push(() => main.chart.timeScale().subscribeVisibleLogicalRangeChange(r => { if (r) push(); }));
  if (main.chart) main.links[main.links.length - 1]();
  subs.forEach(s => s.links.push(() => requestAnimationFrame(push)));
}

/** 「重置視圖」按鈕 */
export function resetButton(...hs) {
  return h('button', { class: 'btn sm', title: '回到完整範圍並自動縮放價格軸', 'aria-label': '重置視圖',
    onclick: () => hs.forEach(x => x && x.reset()) }, '重置視圖');
}
