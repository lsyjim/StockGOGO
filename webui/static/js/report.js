// 完整報告：01～08 區塊全部取自 build_verdict（單一真相源，前端不重算任何分數）
import { chgFmt } from './core.js';
import { info } from './help.js';
import { h, call, runJob, state, on, toast, num, price, dirClass, signed, ring, gradeColor, ICONS, goto,
         confirmBox } from './core.js';
import { createAIPanel } from './ai_panel.js';
import { loadWatchlist, toneClass } from './data.js';
import { accept, fetchSnapshot, staleBanner, reportNote } from './snapshot.js';

let R = {};
let ai = null;
let running = null;

export function init(root) {
  R.root = root;
  R.crumb = h('div', { class: 'crumb' });
  R.title = h('h1', {});
  R.addBtn = h('button', { class: 'btn', onclick: addToWatchlist }, '加入自選');
  R.rerunBtn = h('button', { class: 'btnp', onclick: () => run(true) }, '重新分析');
  R.modeTag = h('span', { class: 'modetag hidden', role: 'status', 'aria-live': 'polite' });
  root.append(h('header', { class: 'ph' },
    h('div', { style: { marginRight: 'auto' } }, R.crumb, R.title),
    h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: '10px', alignItems: 'center' } }, R.modeTag,
      h('button', { class: 'btn', onclick: () => goto('overview') }, '返回總覽'), R.addBtn, R.rerunBtn)));
  R.priceLine = h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: '12px', alignItems: 'center', fontSize: '13px', color: '#7F9BC2' } });
  root.append(R.priceLine);
  R.status = h('div', { class: 'hidden' });
  root.append(R.status);
  R.left = h('div', { class: 'col', style: { flex: '2 1 640px' } });
  R.ai = h('section', {});
  root.append(h('div', { class: 'row', style: { alignItems: 'flex-start' } }, R.left,
    h('div', { style: { flex: '1 1 340px', minWidth: 0, position: 'sticky', top: '22px' } }, R.ai)));
  ai = createAIPanel(R.ai, { variant: 'full' });
  on('symbol', () => { R.dirty = true; });
  on('snapshot', async evt => {
    if (evt.symbol !== state.symbol || running === evt.symbol) return;
    if (!R.root.classList.contains('active')) { R.dirty = true; return; }
    try { const p = await fetchSnapshot(evt.symbol); if (p && p.symbol === state.symbol) { render(p); toast(`${evt.symbol} 報告已更新（${evt.stamp}）`, 'ok'); } }
    catch (e) { /* ignore */ }
  });
}

export function show() {
  const sym = state.symbol;
  const p = state.analyses[sym];
  ai.setSymbol(sym, !!p);
  if (R.dirty || !R.shown || R.shown !== sym) {
    R.dirty = false;
    if (p) render(p);           // 任何今日快照都直接顯示（快速版會提示可產生完整版）
    else run(false);
  }
  refreshAddBtn();
}

function refreshAddBtn() {
  const inList = (state.watchlist || []).some(r => r.symbol === state.symbol);
  R.addBtn.disabled = inList;
  R.addBtn.textContent = inList ? '已在自選' : '加入自選';
}

async function addToWatchlist() {
  try {
    const r = await call('add_stocks', [state.symbol], null, false);
    if (r.added.length) toast(`已加入自選：${state.symbol}`, 'ok');
    else if (r.over_limit.length) toast(`自選股已達上限（${r.limit} 筆）`, 'warn');
    else toast('該股票已在自選股中', 'warn');
    await loadWatchlist(true);
    refreshAddBtn();
  } catch (e) { toast(e.message, 'error'); }
}

async function run(manual) {
  const sym = state.symbol;
  if (running === sym) return;
  running = sym;
  R.shown = sym;
  R.crumb.textContent = `${state.boot.today} · ${sym} · 完整量化分析報告`;
  R.title.textContent = sym;
  R.left.innerHTML = '';
  R.priceLine.innerHTML = '';
  R.rerunBtn.disabled = true;
  ai.setSymbol(sym, false);
  const msg = h('span', {}, '完整分析中…');
  const t0 = Date.now();
  R.status.className = 'cy';
  R.status.innerHTML = '';
  R.status.append(h('div', { class: 'busy' }, h('span', { class: 'spinner' }), msg, h('span', { class: 'mono', style: { marginLeft: 'auto' } }, '')),
    h('div', { class: 'progress indet', style: { marginTop: '10px' } }, h('i')),
    h('div', { class: 'note', style: { marginTop: '8px' } }, manual
      ? '重新分析（完整版：含基本面、風險、策略），會覆蓋今日的共用報告；自選清單、題材雷達、個股彈窗同步更新。'
      : '讀取今日的共用報告；今天還沒有才執行完整分析，結果寫入共用報告與分析紀錄。'));
  const timer = setInterval(() => { R.status.querySelector('.mono').textContent = `${Math.round((Date.now() - t0) / 1000)} 秒`; }, 1000);
  try {
    const p = await runJob('start_report', [sym, !!manual], { onProgress: s => { if (s.message) msg.textContent = s.message; } });
    accept(p);
    if (state.symbol === sym) {
      R.status.className = 'hidden';
      render(p);
      ai.setSymbol(sym, true);
      ai.setReady(true);
    }
    if (p.save_error) toast(`報告已產生，但寫回資料庫失敗：${p.save_error}`, 'warn');
    loadWatchlist(true);
    if (manual) toast(`${sym} 已重新分析`, 'ok');
  } catch (e) {
    if (state.symbol === sym) {
      R.status.innerHTML = '';
      R.status.append(h('div', { class: 'up', style: { whiteSpace: 'pre-wrap' } }, `分析失敗：${e.message}`),
        h('div', { style: { marginTop: '10px' } }, h('button', { class: 'btnp', onclick: () => run(true) }, '再試一次')));
    }
  } finally {
    clearInterval(timer);
    running = null;
    R.rerunBtn.disabled = false;
  }
}

// ── 快速版 → 完整版（背景升級，完成後依快照通知更新畫面）──────────────────────
const upgrading = new Set();
function setModeTag(sn) {
  const sym = state.symbol;
  const t = R.modeTag;
  t.classList.remove('hidden', 'on', 'busy');
  if (upgrading.has(sym)) { t.classList.add('busy'); t.textContent = '升級中…'; t.title = '背景執行完整分析（含基本面、風險、策略），完成後自動更新'; }
  else if (sn && sn.mode === 'full') { t.classList.add('on'); t.textContent = '完整版'; t.title = `完整版報告 · ${sn.stamp}`; }
  else if (sn) { t.textContent = '快速版'; t.title = '批次分析產生的快速版（不含基本面、風險、策略）；評級與分數與完整版相同'; }
  else t.classList.add('hidden');
}
async function upgrade(sym) {
  if (upgrading.has(sym)) return;
  upgrading.add(sym);
  setModeTag(null);
  try {
    const p = await runJob('start_upgrade_report', [sym]);
    if (accept(p) && state.symbol === sym && running !== sym) render(p);
  } catch (e) {
    if (state.symbol === sym) toast(`${sym} 升級完整版失敗：${e.message}（目前顯示快速版）`, 'warn', 8000);
  } finally {
    upgrading.delete(sym);
    const cur = state.analyses[state.symbol];
    setModeTag(cur && cur.snapshot);
  }
}

// ── 區塊 ─────────────────────────────────────────────────────────────
const sec = (no, title, en, ...body) => h('section', { class: 'cy', style: { display: 'flex', flexDirection: 'column', gap: '14px' } },
  h('div', { class: 'sechead' }, h('span', { class: 'secno' }, no), h('h3', { class: 'st lg' }, `${title} `, h('span', { class: 'tag' }, `// ${en}`)), info(`rep.${no}`, title)), ...body);
const pair = (a, b) => { a.style.flex = '1'; b.style.flex = '1'; return pair2(a, b); };
const pair2 = (a, b) => h('div', { class: 'row' }, h('div', { style: { flex: '1 1 360px', minWidth: 0, display: 'flex', flexDirection: 'column' } }, a),
  h('div', { style: { flex: '1 1 360px', minWidth: 0, display: 'flex', flexDirection: 'column' } }, b));
const dday = d => (d ? String(d).slice(0, 10) : '—');
const fmtDate = d => (d ? String(d).slice(5, 10).replace('-', '/') : '—');

function render(p) {
  const v = p.verdict || {};
  R.shown = p.symbol;
  const name = String(p.name || p.symbol).replace(new RegExp(`^${p.symbol}\\s*`), '');
  const wl = (state.watchlist || []).find(r => r.symbol === p.symbol);
  const industry = (p.theme_info && p.theme_info.theme_name) || wl?.industry || '';
  R.crumb.textContent = `${(p.analyzed_at || '').slice(0, 10).replace(/-/g, '/')} · ${p.symbol}${industry ? ' · ' + industry : ''} · 完整量化分析報告`;
  R.title.textContent = `${name} ${p.symbol}`;
  const lastChip = (v.chip_detail || []).find(d => !d.is_missing);
  R.status.className = 'hidden';
  R.status.innerHTML = '';
  const sn = p.snapshot || {};
  const banner = staleBanner(sn, () => run(true));
  if (banner) { R.status.className = ''; R.status.append(banner); }
  setModeTag(sn);
  if (sn.mode === 'scan' && sn.is_today && !sn.stale) upgrade(p.symbol);
  R.priceLine.innerHTML = '';
  R.priceLine.append(
    h('span', { class: 'mono', style: { fontSize: '22px', color: '#DCEBFF' } }, price(p.current_price)),
    p.price_change == null ? h('span', { class: 'muted', title: '休市日或開盤前分析，沒有當日漲跌' }, '漲跌 —')
      : h('span', { class: `mono ${chgFmt(p.price_change).cls}` }, `${chgFmt(p.price_change).text.split(' ')[0]} ${price(Math.abs(p.price_change ?? 0))} · ${num(Math.abs(p.price_change_pct ?? 0), 2)}%`),
    h('span', {}, `｜籌碼資料：截至 ${fmtDate(lastChip?.date)}`),
    h('span', {}, `｜資料基準：${dday(v.data_date)}`),
    h('span', { title: `快照版本 v${sn.version || '—'}` }, `｜${reportNote(sn)}`));
  refreshAddBtn();

  R.left.innerHTML = '';
  R.left.append(block01(v, p), pair(block02(v), block04(v)), block03(v), pair(block05(v), block06(v, p)), pair(block07(v), block08(v)));
}

function block01(v, p) {
  const sc = v.scores || {};
  const veto = v.grade === 'SKIP' ? `方向分否決（${num(sc.direction, 0)} < 40）` : v.grade === 'WAIT' ? `位置分否決（${num(sc.position, 0)} < 40）` : null;
  const adj = v.adjustments || [];
  const cs = v.chip_summary || {};
  const basis = p.analysis_basis || {};
  const meta = [`資料基準：${dday(v.data_date)}`, `信心：${v.confidence || '—'}`,
    `籌碼資料：${cs.reliable === false ? `缺 ${(cs.missing_dates || []).length} 日` : '完整'}`];
  if (basis.hist_bars) meta.push(`日K ${basis.hist_bars} 根（${basis.hist_start || ''}~${basis.hist_end || ''}）`);
  return sec('01', '裁決', 'VERDICT',
    h('div', { style: { display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '22px' } },
      ring(v.score, v.grade, (v.plan || {}).is_exit, 120),
      h('div', { style: { flex: '1 1 280px', display: 'flex', flexDirection: 'column', gap: '8px' } },
        h('div', { style: { display: 'flex', alignItems: 'baseline', gap: '10px', flexWrap: 'wrap' } },
          h('span', { class: 'mono', style: { fontSize: '32px', fontWeight: 600 } }, num(v.score, 0)),
          h('span', { style: { color: '#7F9BC2' } }, `/ 100　${v.grade_label || v.grade || ''}`),
          v.action_short ? h('span', { class: `soft ${toneClass(v.action_short)}` }, v.action_short) : null),
        h('div', { class: 'note', style: { marginTop: '-6px' } }, '方向位置分：不含時機分級，非 A/B/C 買進優先序'),
        h('div', { style: { fontSize: '15px', lineHeight: 1.6 }, class: toneClass(v.overall_text) === 'flat' ? '' : toneClass(v.overall_text) }, v.overall_text || '—'),
        h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: '6px' } },
          veto ? h('span', { style: { padding: '3px 10px', border: '1px solid #FBBF24', color: '#FBBF24', fontSize: '12px' } }, veto)
               : h('span', { style: { padding: '3px 10px', border: '1px solid #2FE0A0', color: '#2FE0A0', fontSize: '12px' } }, '無否決'),
          h('span', { style: { padding: '3px 10px', border: '1px solid #1B4C8A', color: '#B9CCE8', fontSize: '12px' } },
            adj.length ? `裁決調整 ${adj.length} 次（見 04）` : '單層通過，無裁決調整')),
        h('div', { class: 'note' }, meta.join('｜')),
        p.scan_compare_note ? h('div', { class: 'warnbox major', style: { fontSize: '13px' } }, p.scan_compare_note) : null)));
}

function block02(v) {
  const ta = v.term_advice || {};
  return sec('02', '分期建議', 'TERM ADVICE', ...[['短線 5–20 日', ta.short], ['中線 1–3 月', ta.mid], ['長線 3–6 月', ta.long]].map(([lab, a]) =>
    h('div', { class: 'termrow' }, h('span', { class: 'lab' }, lab),
      h('b', { class: toneClass(a?.action), style: { fontSize: '16px' } }, a?.action || '—'),
      a?.reason ? h('span', { style: { color: '#B9CCE8', fontSize: '13px' } }, `— ${a.reason}`) : null)));
}

function block04(v) {
  const sc = v.scores || {}, notes = v.score_notes || {};
  const bar = (lab, key) => {
    const val = sc[key];
    const isNum = typeof val === 'number';
    return h('div', { style: { display: 'flex', flexDirection: 'column', gap: '4px' } },
      h('div', { class: 'scorebar' }, h('span', { class: 'lab' }, lab),
        isNum ? h('div', { class: 'tr' }, h('i', { style: { width: `${Math.max(0, Math.min(100, val))}%`, background: val >= 50 ? null : '#7F9BC2' } }))
              : h('span', { class: 'badge gR', style: { marginRight: 'auto' } }, val || '—'),
        isNum ? h('span', { class: 'mono', style: { width: '30px', textAlign: 'right' } }, num(val, 0)) : null),
      h('div', { class: 'note', style: { paddingLeft: '76px' } }, notes[key] || '—'));
  };
  const adj = v.adjustments || [];
  let trail;
  if (adj.length) {
    trail = h('ol', { class: 'trail' }, ...adj.map(s => h('li', { style: s.from != null && s.to != null ? { color: '#FDE68A' } : null },
      `${s.stage || ''}　${s.from != null && s.to != null ? `${s.from}→${s.to}　` : ''}${s.reason || ''}`)));
  } else if (v.grade === 'SKIP' || v.grade === 'WAIT') {
    const k = v.grade === 'SKIP' ? 'direction' : 'position';
    trail = h('ol', { class: 'trail' }, h('li', {}, `否決　${v.grade === 'SKIP' ? '方向' : '位置'}分否決（${num(sc[k], 0)} < 40）`));
  } else {
    trail = h('div', { class: 'note' }, '無裁決調整（單層通過）');
  }
  return sec('04', '三層分數與裁決軌跡', 'SCORE TRACE',
    h('div', { style: { display: 'flex', flexDirection: 'column', gap: '10px' } }, bar('方向', 'direction'), bar('位置', 'position'), bar('時機', 'timing')),
    h('div', {}, h('div', { class: 'note', style: { marginBottom: '4px' } }, '裁決軌跡'), trail));
}

function block03(v) {
  const pl = v.plan || {};
  const card = (k, val, cls, n) => h('div', {}, h('div', { class: 'k' }, k), h('div', { class: `v ${cls || ''}` }, val), h('div', { class: 'n' }, n || ''));
  let cards, basisLine = null;
  if (pl.is_exit) {
    cards = [card('出場參考', price(pl.exit_ref), ''), card('持有者停損', price(pl.holder_stop), 'down', pl.holder_stop ? `ATR × ${num(pl.stop_atr_mult, 1)}` : ''),
      card('下檔風險參考', price(pl.downside_ref), 'down'), card('建議部位', '出清 / 避開', '', '賣出族')];
  } else {
    const ez = pl.entry_zone;
    const ezTxt = Array.isArray(ez) && price(ez[0]) !== price(ez[1]) ? `${price(ez[0])}–${price(ez[1])}` : '—';
    const hasPos = pl.position_pct > 0;
    cards = [card('進場區', ezTxt, '', '支撐 ～ 現價'), card('停損', price(pl.stop_loss), 'down', pl.stop_loss ? `ATR × ${num(pl.stop_atr_mult, 1)}` : ''),
      card('目標', price(pl.target), 'up', `RR ${pl.rr > 0 ? num(pl.rr, 1) : '—'}`),
      card('建議部位', hasPos ? `${num(pl.position_pct, 1)}%` : (pl.position_note || '—'), '', hasPos && pl.position_shares ? `約 ${num(pl.position_shares, 0)} 股（${num(pl.position_shares / 1000, 1)} 張）` : '')];
    cards[3].querySelector('.v').style.color = '#38E1FF';
    if (!hasPos) cards[3].querySelector('.v').style.fontSize = '14px';
    if (hasPos) {
      const names = { gross_exposure_cap: '曝險', concentration_limits: '題材', correlation_limits: '相關性' };
      basisLine = `部位依據：風險預算法 · ${v.grade}級 · 風險 ${num(pl.position_risk_pct, 2)}% · 止損 ${num(pl.stop_atr_mult, 1)}×ATR`
        + ((pl.position_capped_by || []).length ? `（受${pl.position_capped_by.map(c => names[c] || c).join('/')}限制縮減）` : '');
    }
  }
  return sec('03', pl.is_exit ? '交易計畫（出場）' : '交易計畫', 'TRADE PLAN', h('div', { class: 'plan4' }, ...cards),
    basisLine ? h('div', { class: 'note' }, basisLine) : null);
}

function kvList(rows) {
  return h('ul', { class: 'evlist' }, ...rows.map(([k, val, cls]) =>
    h('li', {}, h('span', { class: 'k' }, k), h('span', { class: `mono ${cls || ''}`, style: { fontFamily: /[一-鿿]/.test(val) ? 'inherit' : null } }, val))));
}

function block05(v) {
  const vp = v.volume_profile || {};
  const rows = [['今日量（張）', num(vp.today_volume, 0)], ['20 日均量', num(vp.avg_volume, 0)], ['量比', num(vp.vol_ratio, 2)],
    ['量能 Z', num(vp.volume_zscore, 2)], ['均量結構', vp.volume_trend || '—'], ['量價配合', (vp.vp_signals || []).join('、') || '—']];
  if (vp.vp_score != null) rows.push(['量價分數', num(vp.vp_score, 0)]);
  if (vp.spike_signal) rows.push(['爆量／背離', String(vp.spike_signal), 'amber']);
  return sec('05', '量價分析', 'VOLUME PROFILE', kvList(rows),
    h('div', { class: 'note' }, '資料來源：build_verdict.volume_profile（價位分布圖尚無引擎資料，見待處理清單）'));
}

function block06(v, p) {
  const cs = v.chip_summary || {};
  const days = d => (typeof d !== 'number' || d === 0 ? h('span', { class: 'flat' }, '—') : h('span', { class: d > 0 ? 'up' : 'down' }, `連 ${Math.abs(d)} 日${d > 0 ? '買' : '賣'}超`));
  const rows = (v.chip_detail || []);
  const td = val => { const f = chgFmt(val, { dec: 0, style: 'sign' }); return h('td', { class: `mono ${f.cls}`, style: { textAlign: 'right' } }, f.text); };
  const body = h('tbody', {}, ...rows.map(d => d.is_missing
    ? h('tr', {}, h('th', { scope: 'row', class: 'mono', style: { textAlign: 'left', fontWeight: 500 } }, fmtDate(d.date)),
        h('td', { colspan: 4, style: { color: '#FBBF24', fontSize: '12px' } }, '資料缺漏（已排除於連買計算）'))
    : h('tr', {}, h('th', { scope: 'row', class: 'mono', style: { textAlign: 'left', fontWeight: 500 } }, fmtDate(d.date)),
        td(d.foreign_net), td(d.trust_net), td(d.dealer_net), td(d.total_net))));
  return sec('06', '籌碼近 10 日明細', 'INSTITUTIONAL',
    h('div', { class: 'tscroll' }, h('table', { class: 't c' },
      h('thead', {}, h('tr', {}, ...['日期', '外資', '投信', '自營', '合計'].map((t, i) =>
        h('th', { scope: 'col', style: { width: i ? '21%' : '16%', textAlign: i ? 'right' : 'left' } }, t)))),
      rows.length ? body : h('tbody', {}, h('tr', {}, h('td', { colspan: 5, class: 'empty' }, '無籌碼資料'))))),
    h('div', { class: 'note' }, '外資 ', days(cs.foreign_days), ' · 投信 ', days(cs.trust_days), ' · 單位：張',
      cs.reliable === false ? ` · 資料不完整（缺 ${(cs.missing_dates || []).length} 日）` : ''),
    p.chip_line ? h('div', { class: 'note' }, p.chip_line, h('br'), '※ 法人均價（≈）為當日收盤價近似，非真實逐筆成交均價') : null);
}

function block07(v) {
  const ev = v.evidence || {};
  const tf = ev.timeframe || {};
  const th = ev.theme || {};
  const items = [];
  const add = (state_, label, val) => items.push({ s: state_, label, val });
  if (ev.pth != null) add(ev.pth >= 0.9 ? 'ok' : 'info', 'PTH 52 週高', `${num(ev.pth, 3)}（距 52 週高 ${signed(ev.dist_from_high, 1)}%）`);
  else add('info', 'PTH 52 週高', '—');
  add('info', h('span', { class: 'withinfo' }, 'RS 相對強度', info('rs', 'RS 相對強度')), ev.rs_score != null ? num(ev.rs_score, 0) : '—');
  if (ev.rs_rank != null) add('info', h('span', { class: 'withinfo' }, 'RS 同儕排名', info('rs_rank', 'RS 同儕排名')), num(ev.rs_rank, 0));
  const trig = ev.triggers || [];
  add(trig.length ? 'ok' : 'no', '突破觸發', trig.length ? trig.slice(0, 3).join('；') : '無');
  add(tf.short_swing ? 'ok' : 'no', '短波段條件', tf.short_swing ? '成立' : '未成立');
  add(tf.position_trend ? 'ok' : 'no', '趨勢波段條件', tf.position_trend ? '成立' : '未成立');
  if (ev.revenue_yoy == null) add('info', '月營收動能', '—');
  else add(ev.revenue_yoy > 0 ? 'ok' : 'no', '月營收動能', `YoY ${signed(ev.revenue_yoy * 100, 1)}%${ev.rev_12m_high ? '　創 12 月高' : ''}`);
  if (ev.combo_tag) add('info', '組合標籤', ev.combo_tag);
  if (th.theme_name) {
    const parts = [];
    if (th.theme_rank_pct != null) parts.push(`題材強度 ${num(th.theme_rank_pct, 0)}`);
    if (th.is_theme_leader) parts.push('領導股'); else if (th.is_top_theme) parts.push('主流題材');
    add(th.is_top_theme || th.is_theme_leader ? 'ok' : 'info', '所屬題材', th.theme_name + (parts.length ? `（${parts.join('・')}）` : ''));
  }
  return sec('07', '證據明細', 'EVIDENCE', h('ul', { class: 'evlist' }, ...items.map(it =>
    h('li', {}, h('span', { html: ICONS[it.s], style: { lineHeight: 0 } }), h('span', { class: 'k' }, it.label), h('span', {}, it.val)))));
}

function block08(v) {
  const w = v.warnings || [];
  return sec('08', '風險與警示', 'RISK',
    h('div', { style: { display: 'flex', flexDirection: 'column', gap: '8px' } },
      ...(w.length ? w.map((x, i) => h('div', { class: `warnbox ${i === 0 ? 'major' : ''}` }, x)) : [h('div', { class: 'warnbox' }, '無重大警示')])),
    h('div', { class: 'note' }, '本報告為量化模型輸出，僅供研究參考，不構成投資建議；投資有風險，決策請自負盈虧。'));
}
