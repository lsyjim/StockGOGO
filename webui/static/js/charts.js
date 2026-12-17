// TradingView Lightweight Charts 包裝（科技藍配色、紅漲綠跌）
const LW = window.LightweightCharts;

const base = (el, opts = {}) => LW.createChart(el, {
  autoSize: true,
  layout: { background: { type: 'solid', color: 'transparent' }, textColor: '#7F9BC2',
            fontFamily: "'JetBrains Mono', Menlo, monospace", fontSize: 11, attributionLogo: !!opts.attribution },
  grid: { vertLines: { color: 'rgba(56,225,255,.06)' }, horzLines: { color: 'rgba(56,225,255,.08)' } },
  rightPriceScale: { borderColor: '#12305A' },
  timeScale: { borderColor: '#12305A', timeVisible: false, rightOffset: 2, visible: opts.timeAxis !== false },
  crosshair: { mode: LW.CrosshairMode.Normal, vertLine: { color: '#38E1FF', labelBackgroundColor: '#0B3A75' },
               horzLine: { color: '#38E1FF', labelBackgroundColor: '#0B3A75' } },
  localization: { locale: 'zh-TW', dateFormat: 'yyyy/MM/dd' },
  handleScroll: true, handleScale: true,
  ...opts.extra,
});

export function priceChart(el) {
  const chart = base(el, { attribution: true });
  const candles = chart.addCandlestickSeries({
    upColor: '#FF5A5A', downColor: '#2FE0A0', borderUpColor: '#FF5A5A', borderDownColor: '#2FE0A0',
    wickUpColor: '#FF5A5A', wickDownColor: '#2FE0A0', priceLineColor: '#38E1FF',
  });
  const ma5 = chart.addLineSeries({ color: '#FBBF24', lineWidth: 1.5, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
  const ma20 = chart.addLineSeries({ color: '#38E1FF', lineWidth: 1.5, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
  const vol = chart.addHistogramSeries({ priceScaleId: 'vol', priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false });
  chart.priceScale('vol').applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
  chart.priceScale('right').applyOptions({ scaleMargins: { top: 0.06, bottom: 0.22 } });
  return {
    chart,
    set(d) {
      candles.setData(d.candles); ma5.setData(d.ma5); ma20.setData(d.ma20); vol.setData(d.volume);
      chart.timeScale().fitContent();
    },
  };
}

export function indicatorChart(el, kind) {
  const chart = base(el, { timeAxis: false, extra: { rightPriceScale: { borderColor: '#12305A', scaleMargins: { top: 0.1, bottom: 0.1 } },
    handleScroll: false, handleScale: false } });
  const S = {};
  const line = (color) => chart.addLineSeries({ color, lineWidth: 1.6, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
  const guide = (series, v) => series.createPriceLine({ price: v, color: '#1B4C8A', lineWidth: 1, lineStyle: LW.LineStyle.Dashed, axisLabelVisible: false });
  if (kind === 'kd') {
    S.k = line('#FBBF24'); S.d = line('#38E1FF'); guide(S.k, 80); guide(S.k, 20);
  } else if (kind === 'rsi') {
    S.rsi = line('#A5C8FF'); guide(S.rsi, 70); guide(S.rsi, 30);
  } else {
    S.osc = chart.addHistogramSeries({ priceLineVisible: false, lastValueVisible: false });
    S.dif = line('#FBBF24'); S.macd = line('#38E1FF');
  }
  return {
    chart,
    set(d) {
      if (kind === 'kd') { S.k.setData(d.k); S.d.setData(d.d); }
      else if (kind === 'rsi') { S.rsi.setData(d.rsi); }
      else { S.osc.setData(d.osc); S.dif.setData(d.dif); S.macd.setData(d.macd); }
    },
  };
}

/** 主圖拖曳／縮放時同步副圖可視範圍 */
export function syncRange(main, subs) {
  main.timeScale().subscribeVisibleLogicalRangeChange(r => {
    if (!r) return;
    subs.forEach(s => { try { s.timeScale().setVisibleLogicalRange(r); } catch { /* ignore */ } });
  });
}

export function lineChart(el, { height } = {}) {
  const chart = base(el, { attribution: false });
  return chart;
}
