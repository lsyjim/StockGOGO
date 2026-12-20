// 個股快速檢視彈窗（題材雷達各頁共用）
// 報告內容一律讀共用快照；K 線、量能、指標標籤只供顯示，不參與評分。
import { chgFmt } from './core.js';
import { info } from './help.js';
import { h, call, runJob, state, on, toast, num, price, pctText, dirClass, badge, goto, setSymbol } from './core.js';
import { priceChart, resetButton } from './charts.js';
import { loadWatchlist } from './data.js';
import { accept, staleBanner } from './snapshot.js';

let cur = null;      // { sym, el, refresh }

const chip = (text, title) => h('span', { class: 'tchip', title: title || null }, text);

export function closeStock() {
  if (!cur) return;
  if (cur.chart) cur.chart.destroy();          // 釋放圖表，避免重複開啟累積
  cur.bg.remove();
  document.removeEventListener('keydown', cur.onKey);
  cur = null;
}

export async function openStock(sym, { onChanged } = {}) {
  sym = String(sym).trim();
  closeStock();
  const bg = h('div', { class: 'modal-bg' });
  const box = h('div', { class: 'modal cy accent stockmodal', role: 'dialog', 'aria-modal': 'true', 'aria-label': `${sym} 個股檢視` });
  const onKey = e => { if (e.key === 'Escape') closeStock(); };
  document.addEventListener('keydown', onKey);
  bg.addEventListener('mousedown', e => { if (e.target === bg) closeStock(); });
  bg.append(box);
  document.body.append(bg);
  cur = { sym, bg, onKey };

  const head = h('div', { style: { display: 'flex', alignItems: 'flex-end', gap: '14px', flexWrap: 'wrap' } });
  const themesRow = h('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap', alignItems: 'center' } });
  const chartEl = h('div', { style: { height: '260px', position: 'relative' } });
  const resetSlot = h('span', {});
  const chartMsg = h('div', { class: 'busy', style: { position: 'absolute', inset: 0, justifyContent: 'center' } }, h('span', { class: 'spinner' }), '載入 K 線…');
  const tags = h('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap' } });
  const snapBox = h('div', {});
  const acts = h('div', { class: 'acts', style: { flexWrap: 'wrap' } });
  box.append(head, themesRow, h('div', { style: { position: 'relative' } }, chartEl, chartMsg),
    h('div', { class: 'legend' }, h('span', {}, h('span', { style: { color: '#FBBF24' } }, '●'), ' MA5'),
      h('span', {}, h('span', { style: { color: '#38E1FF' } }, '●'), ' MA20'), h('span', {}, '量（底部）'),
      h('span', { style: { marginLeft: 'auto' } }, '日 K · 近 3 個月'), resetSlot), tags, snapBox, acts);

  let view = null, chartLast = null, busy = false;

  const renderHead = () => {
    const m = view.metrics || {};
    const sm = (view.snapshot && view.snapshot.summary) || {};
    const px = m.price ?? sm.current_price ?? chartLast?.close;
    const chg = m.chg1 ?? sm.price_change_pct ?? (chartLast && chartLast.prev_close ? (chartLast.close / chartLast.prev_close - 1) * 100 : null);
    head.innerHTML = '';
    head.append(
      h('div', {}, h('div', { class: 'mono', style: { fontSize: '13px', color: '#7F9BC2' } }, sym),
        h('h3', { style: { fontSize: '22px' } }, view.name || sym)),
      h('div', { class: 'mono', style: { fontSize: '26px', fontWeight: 600 } }, price(px)),
      h('div', { class: `mono ${dirClass(chg)}`, style: { fontSize: '15px', marginBottom: '4px' } }, pctText(chg)),
      h('button', { class: 'btn sm', style: { marginLeft: 'auto' }, 'aria-label': '關閉', onclick: closeStock }, '✕'));
    themesRow.innerHTML = '';
    themesRow.append(h('span', { class: 'note' }, '所屬題材'));
    if (!view.themes.length) themesRow.append(h('span', { class: 'note' }, '—'));
    view.themes.forEach(t => themesRow.append(h('a', { href: '#', class: 'grp',
      onclick: e => { e.preventDefault(); closeStock(); goto(`theme?id=${t.theme_id}`); } }, t.sub ? `${t.theme} › ${t.sub}` : t.theme)));
  };

  const renderTags = () => {
    const m = view.metrics || {};
    const sm = (view.snapshot && view.snapshot.summary) || {};
    tags.innerHTML = '';
    const rs = m.rs ?? sm.rs_score;
    if (rs != null) { const c = chip(`RS 相對強度 ${Math.round(rs)}`, '相對加權指數的超額報酬換算 0～100（快照）'); c.append(info('rs', 'RS 相對強度')); tags.append(c); }
    if (chartLast && chartLast.k != null && chartLast.d != null) tags.append(chip(chartLast.k >= chartLast.d ? 'KD 多方（K≥D）' : 'KD 空方（K<D）', `K ${num(chartLast.k, 1)} / D ${num(chartLast.d, 1)}`));
    if (chartLast && chartLast.ma5 != null && chartLast.ma20 != null) {
      const bull = chartLast.close > chartLast.ma5 && chartLast.ma5 > chartLast.ma20;
      const bear = chartLast.close < chartLast.ma5 && chartLast.ma5 < chartLast.ma20;
      if (bull || bear) tags.append(chip(bull ? '均線多頭排列' : '均線空頭排列', '收盤 / MA5 / MA20'));
    }
    const vr = m.vol_ratio ?? sm.vol_ratio;
    if (vr != null) tags.append(chip(`量 ${vr >= 1 ? '+' : '−'}${num(Math.abs(vr - 1) * 100, 0)}%`, '今日量 ÷ 5 日均量'));
    if (m.cons_buy >= 2) tags.append(chip(`法人連買 ${m.cons_buy} 日`, '外資或投信連續買超天數（取較大者）'));
    if (m.inst_ok && m.inst != null) { const f = chgFmt(m.inst, { dec: 0, style: 'sign', unit: '張' }); const c = chip(`法人 5 日 ${f.text}`); c.classList.add(f.cls); tags.append(c); }
    const bias = m.bias ?? sm.bias_20_mr;
    if (bias != null) tags.append(chip(`乖離 ${bias > 0 ? '+' : ''}${num(bias, 1)}%`, '20 日乖離'));
    if (!tags.children.length) tags.append(h('span', { class: 'note' }, '尚無指標（題材掃描或分析後顯示）'));
  };

  const renderSnap = () => {
    const sn = view.snapshot;
    snapBox.innerHTML = '';
    const wrap = h('div', { class: 'well', style: { padding: '12px 14px', display: 'flex', alignItems: 'center', gap: '12px', flexWrap: 'wrap' } });
    if (sn && sn.valid_today) {
      wrap.append(h('div', {}, h('b', { style: { color: '#2FE0A0' } }, '今日分析報告已存在'),
        h('div', { class: 'note' }, `${sn.stamp.split(' · ')[0]} 由${sn.source_label}產生${sn.mode === 'full' ? '（完整版）' : '（快速版）'} · 各頁共用同一份報告`)));
    } else if (sn) {
      wrap.append(h('div', {}, h('b', { style: { color: '#FBBF24' } }, sn.stale ? (sn.stale_reason || '舊介面有較新的分析') : '報告不是今天的'),
        h('div', { class: 'note' }, `上次報告 ${sn.stamp}`)));
    } else {
      wrap.append(h('div', {}, h('b', {}, '今日尚無分析報告'), h('div', { class: 'note' }, '按「產生報告」或「重新分析」產生，各頁共用')));
    }
    if (sn) {
      const vb = sn.verdict_brief || {};
      wrap.append(h('span', { style: { display: 'inline-flex', alignItems: 'center', gap: '6px' } }, badge(sn.grade),
        h('span', { class: 'mono' }, `${vb.grade_label || (sn.grade + ' 級')} · ${num(sn.score, 0)} 分`)));
    }
    wrap.append(h('button', { class: 'btn', style: { marginLeft: 'auto' }, onclick: () => { closeStock(); setSymbol(sym); goto('report'); } },
      sn ? '開啟完整報告' : '產生報告'));
    snapBox.append(wrap);
    const b = staleBanner(sn, () => rerun());
    if (b) snapBox.append(b);
  };

  const renderActs = () => {
    acts.innerHTML = '';
    acts.append(view.in_watchlist
      ? h('button', { class: 'btn', disabled: true, title: '移除請到自選清單頁' }, '★ 已在自選')
      : h('button', { class: 'btn', onclick: addWatch }, '＋ 加入自選清單'),
      h('button', { class: 'btnp', disabled: busy, onclick: rerun }, busy ? '分析中…' : '重新分析（覆蓋今日報告）'));
  };

  const load = async () => {
    view = await call('stock_view', sym);
    if (!cur || cur.sym !== sym) return;
    renderHead(); renderTags(); renderSnap(); renderActs();
  };

  async function addWatch() {
    try {
      const r = await call('add_stocks', [sym], false);
      if (r.added.length) toast(`已加入自選：${view.name || ''} ${sym}`, 'ok');
      else if (r.over_limit.length) toast(`自選股已達上限（${r.limit} 筆）`, 'warn');
      else toast('該股票已在自選股中', 'warn');
      await loadWatchlist(true);
      await load();
      onChanged && onChanged();
    } catch (e) { toast(e.message, 'error'); }
  }

  async function rerun() {
    if (busy) return;
    busy = true; renderActs();
    try {
      const p = await runJob('start_reanalyze', [sym, 'stock_view', null]);
      accept(p);
      toast(`${sym} 已重新分析（${p.snapshot.stamp}）`, 'ok');
    } catch (e) { toast(`${sym} 分析失敗：${e.message}`, 'error'); }
    busy = false;
    if (cur && cur.sym === sym) await load();
    onChanged && onChanged();
  }

  cur.refresh = load;
  try { await load(); }
  catch (e) { head.append(h('div', { class: 'up' }, `讀取失敗：${e.message}`)); }

  try {
    const d = await runJob('start_chart', [sym, 'D', '3M']);
    if (!cur || cur.sym !== sym) return;
    const c = priceChart(chartEl);
    cur.chart = c;
    c.set(d);
    resetSlot.append(resetButton(c));
    const lastV = a => (a && a.length ? a[a.length - 1].value : null);
    chartLast = d.last ? { ...d.last, ma5: lastV(d.ma5), ma20: lastV(d.ma20) } : null;
    chartMsg.remove();
    if (view) { renderHead(); renderTags(); }
  } catch (e) {
    chartMsg.innerHTML = '';
    chartMsg.append(h('span', { class: 'up' }, `K 線載入失敗：${e.message}`));
  }
}

// 其他頁重新分析 → 彈窗內同步更新
on('snapshot', evt => { if (cur && cur.refresh && evt.symbol === cur.sym) cur.refresh().catch(() => {}); });
export { state };
