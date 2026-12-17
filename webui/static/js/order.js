// 下單頁（安全優先）
// - 不顯示、不輸入任何帳號／密碼／憑證；登入沿用舊介面既有流程（新介面不登入）。
// - webui_live_order_enabled 預設 false → 只能看報價、庫存與委託，送出鈕停用並顯示「新介面下單尚未啟用」。
// - 啟用時：每筆委託先 order_preview（後端驗證、算預估金額、發一次性確認碼）→ 確認視窗 → order_submit。
import { h, call, runJob, state, toast, num, price, dirClass, modal, confirmBox } from './core.js';

let R = {};
let st = null;
const F = { side: 'buy', price_type: '限價', time_in_force: '當日有效', market_type: '一般' };
let lastQuote = null;

export function init(root) {
  R.root = root;
  root.append(h('header', { class: 'ph' },
    h('div', { style: { marginRight: 'auto' } }, h('div', { class: 'crumb' }, '交易 · 富邦證券'), h('h1', {}, '下單'))));
  R.statusBar = h('section', { class: 'cy', style: { display: 'flex', alignItems: 'center', gap: '14px', flexWrap: 'wrap', padding: '14px 20px' } });
  root.append(R.statusBar);
  R.entry = h('section', { class: 'cy accent', style: { flex: '0 1 440px', minWidth: '340px', display: 'flex', flexDirection: 'column', gap: '14px' } });
  R.right = h('div', { class: 'col', style: { flex: '1 1 520px', minWidth: 0 } });
  root.append(h('div', { class: 'row', style: { alignItems: 'flex-start' } }, R.entry, R.right));
  buildEntry();
  buildRight();
  root.append(h('div', { class: 'note' }, '帳號與憑證資料只在登入視窗輸入，這個畫面不顯示。'));
}

export async function show() {
  await refreshStatus();
  if (!R.sym.value) R.sym.value = state.symbol;
  refreshLists();
  if (!lastQuote && R.sym.value) getQuote();
}

async function refreshStatus() {
  try { st = await call('order_status'); } catch (e) { toast(`下單狀態讀取失敗：${e.message}`, 'error'); return; }
  R.statusBar.innerHTML = '';
  const dot = c => h('span', { class: 'dot', style: { background: c, boxShadow: `0 0 8px ${c}` } });
  R.statusBar.append(...[
    st.logged_in ? dot('#2FE0A0') : dot('#7F9BC2'),
    h('b', {}, st.logged_in ? '富邦證券 · 已登入' : '富邦證券 · 未登入（新介面）'),
    h('span', { class: 'note' }, st.logged_in ? '登入沿用既有機制' : st.login_note),
    st.sdk_available ? null : h('span', { class: 'chip warn' }, '富邦 SDK 未安裝'),
    h('span', { class: `chip ${st.live_enabled ? '' : 'warn'}`, style: { marginLeft: 'auto' } },
      st.live_enabled ? '新介面下單：已啟用' : '新介面下單尚未啟用'),
    h('button', { class: 'btn', onclick: () => { refreshStatus(); refreshLists(); } }, '重新整理')].filter(Boolean));
  updateSubmit();
}

// ── 委託輸入 ───────────────────────────────────────────────────────────
function optGroup(key, values, onChange) {
  const box = h('div', { class: 'opt', role: 'radiogroup' });
  const draw = () => {
    box.innerHTML = '';
    values.forEach(v => box.append(h('button', { class: F[key] === v ? 'on' : '', role: 'radio', 'aria-checked': String(F[key] === v),
      onclick: () => { F[key] = v; draw(); onChange && onChange(); } }, v)));
  };
  draw();
  return box;
}

function stepper(input, step) {
  const b = (t, d) => h('button', { class: 'btn', style: { width: '40px', padding: 0 }, 'aria-label': d > 0 ? '增加' : '減少',
    onclick: () => { const v = Number(input.value) || 0; input.value = String(Math.max(0, +(v + d * step()).toFixed(2))); recalc(); } }, t);
  return h('div', { style: { display: 'flex', gap: '4px', minWidth: 0 } }, b('−', -1), input, b('+', 1));
}

// 台股升降單位（顯示用的步進，不參與任何計算）
const tick = p => (p < 10 ? 0.01 : p < 50 ? 0.05 : p < 100 ? 0.1 : p < 500 ? 0.5 : p < 1000 ? 1 : 5);

function buildEntry() {
  R.sym = h('input', { class: 'in', style: { flex: 1 }, onkeydown: e => { if (e.key === 'Enter') getQuote(); } });
  R.quote = h('div', { class: 'quote5' });
  drawQuote(null);
  R.sideBox = h('div', { class: 'side2' });
  drawSides();
  R.price = h('input', { class: 'in mono', style: { flex: 1, minWidth: 0, width: '100%', textAlign: 'center' }, inputmode: 'decimal', oninput: recalc });
  R.qty = h('input', { class: 'in mono', style: { flex: 1, minWidth: 0, width: '100%', textAlign: 'center' }, value: '1', inputmode: 'numeric', oninput: recalc });
  R.qtyLabel = h('span', {}, '委託張數（1 張 = 1,000 股）');
  R.priceWrap = h('label', { class: 'lb', style: { flex: 1, minWidth: 0 } }, '委託價格', stepper(R.price, () => tick(Number(R.price.value) || 0)));
  R.est = h('div', { class: 'mono', style: { fontSize: '22px' } }, '—');
  R.submit = h('button', { class: 'submit', onclick: submit });
  R.submitNote = h('div', { class: 'note', style: { textAlign: 'center' } });
  R.entry.append(
    h('h3', { class: 'st' }, '委託下單 ', h('span', { class: 'tag' }, '// ORDER ENTRY')),
    h('label', { class: 'lb' }, '股票代號', h('div', { style: { display: 'flex', gap: '8px' } }, R.sym,
      h('button', { class: 'btn', onclick: getQuote }, '查詢報價'))),
    R.quote, R.sideBox,
    h('div', { class: 'lb' }, '價格類型', optGroup('price_type', st?.options?.price_types || ['限價', '市價', '平盤價'], () => { syncPriceType(); recalc(); })),
    h('div', { style: { display: 'flex', gap: '12px' } }, R.priceWrap,
      h('label', { class: 'lb', style: { flex: 1, minWidth: 0 } }, R.qtyLabel, stepper(R.qty, () => 1))),
    h('div', { class: 'lb' }, '委託時效', optGroup('time_in_force', ['當日有效', '立即成交否則取消', '全部成交否則取消'])),
    h('div', { class: 'lb' }, '市場類型', optGroup('market_type', ['一般', '盤中零股', '定盤'], () => {
      R.qtyLabel.textContent = F.market_type === '盤中零股' ? '委託股數（零股，< 1,000 股）' : '委託張數（1 張 = 1,000 股）';
      R.qty.value = F.market_type === '盤中零股' ? '100' : '1';
      recalc();
    })),
    h('div', { class: 'well', style: { padding: '12px 14px' } }, h('div', { class: 'note' }, '預估金額（未含手續費）'), R.est),
    R.submit, R.submitNote);
  syncPriceType();
  updateSubmit();
}

function drawSides() {
  R.sideBox.innerHTML = '';
  [['buy', '買進', '#FF5A5A'], ['sell', '賣出', '#2FE0A0']].forEach(([k, l, c]) => R.sideBox.append(h('button', {
    'aria-pressed': String(F.side === k),
    style: F.side === k ? { borderColor: c, background: c, color: '#030814' } : { color: c },
    onclick: () => { F.side = k; drawSides(); updateSubmit(); } }, l)));
}

function syncPriceType() {
  const lim = F.price_type === '限價';
  R.price.disabled = !lim;
  R.priceWrap.style.opacity = lim ? '1' : '.5';
}

function drawQuote(q) {
  R.quote.innerHTML = '';
  const cell = (k, v, cls) => h('div', {}, h('div', { class: 'k' }, k), h('div', { class: `mono ${cls || ''}` }, v));
  const chg = q && q.change != null ? `${q.change > 0 ? '▲' : q.change < 0 ? '▼' : ''}${num(Math.abs(q.change), 2)}` : '—';
  R.quote.append(
    cell('成交', q ? price(q.price) : '—', q ? dirClass(q.change) : ''),
    cell('漲跌', chg, q ? dirClass(q.change) : ''),
    cell('買一', q && q.bid != null ? price(q.bid) : '—'),
    cell('賣一', q && q.ask != null ? price(q.ask) : '—'),
    cell('漲停／跌停', '— / —'));
  R.quote.title = q ? `來源：${q.source}${q.time ? ' · ' + q.time : ''}（漲跌停價無資料來源，見待處理清單）` : '';
}

async function getQuote() {
  const sym = R.sym.value.trim();
  if (!sym) { R.sym.focus(); return; }
  try {
    const q = await runJob('start_order_quote', [sym]);
    lastQuote = q;
    drawQuote(q);
    if (!R.price.value && q.price) R.price.value = q.price;
    recalc();
  } catch (e) { toast(e.message, 'error'); }
}

function recalc() {
  const p = F.price_type === '限價' ? Number(R.price.value) : Number(lastQuote?.price);
  const q = Number(R.qty.value);
  const shares = F.market_type === '盤中零股' ? q : q * 1000;
  R.est.textContent = p > 0 && q > 0 ? num(Math.round(p * shares), 0) : '—';
  if (F.price_type !== '限價' && p > 0) R.est.title = '以最新成交價估算';
}

function updateSubmit() {
  if (!R.submit) return;
  const buy = F.side === 'buy';
  const live = !!(st && st.live_enabled);
  const logged = !!(st && st.logged_in);
  R.submit.style.background = buy ? '#FF5A5A' : '#2FE0A0';
  if (!live) {
    R.submit.disabled = true;
    R.submit.textContent = '新介面下單尚未啟用';
    R.submitNote.textContent = '目前只能查看報價、庫存與委託；請在舊介面下單。';
  } else if (!logged) {
    R.submit.disabled = true;
    R.submit.textContent = '尚未登入富邦';
    R.submitNote.textContent = '請先以舊介面的既有流程登入富邦。';
  } else {
    R.submit.disabled = false;
    R.submit.textContent = buy ? '送出買進委託' : '送出賣出委託';
    R.submitNote.textContent = '送出前會再顯示一次確認視窗';
  }
}

async function submit() {
  if (R.submit.disabled) return;
  const order = { symbol: R.sym.value.trim(), side: F.side, price_type: F.price_type, price: R.price.value,
    quantity: R.qty.value, time_in_force: F.time_in_force, market_type: F.market_type,
    ref_price: lastQuote?.price, name: lastQuote?.name };
  let pv;
  try { pv = await call('order_preview', order); } catch (e) { toast(e.message, 'error'); return; }
  if (pv.blocked) { toast(pv.blocked, 'warn'); refreshStatus(); return; }
  const row = (k, v, cls) => h('div', { style: { display: 'contents' } }, h('span', { class: 'k' }, k), h('b', { class: cls || '' }, v));
  const ok = await modal({
    title: '確認委託',
    content: h('div', { class: 'kv', style: { margin: '6px 0 4px' } },
      row('股票', `${pv.symbol} ${pv.name || ''}`),
      row('買賣', pv.side_label, pv.side === 'buy' ? 'up' : 'down'),
      row('價格', pv.price_type === '限價' ? price(pv.price) : pv.price_type),
      row(pv.unit === '股' ? '股數' : '張數', pv.unit === '股' ? `${num(pv.shares, 0)} 股` : `${num(pv.quantity_input, 0)} 張（${num(pv.shares, 0)} 股）`),
      row('預估金額', pv.est_amount ? `${num(pv.est_amount, 0)} 元（未含手續費）` : '—'),
      row('條件', `${pv.time_in_force} · ${pv.market_type}`)),
    actions: [{ label: '取消', value: false },
      { label: `確認${pv.side_label}`, value: true, primary: true, style: { background: pv.side === 'buy' ? '#FF5A5A' : '#2FE0A0', color: '#030814', borderColor: 'transparent' } }],
  });
  if (!ok) { toast('已取消，未送出委託', 'info'); return; }
  try {
    const r = await call('order_submit', pv.token);
    toast(r.success ? `委託已送出${r.order_no ? `（委託書號 ${r.order_no}）` : ''}` : `委託失敗：${r.message}`, r.success ? 'ok' : 'error', 8000);
    refreshLists();
  } catch (e) { toast(e.message, 'error'); }
}

// ── 庫存／今日委託 ────────────────────────────────────────────────────
function buildRight() {
  R.pnl = h('span', { class: 'mono', style: { marginLeft: 'auto' } });
  R.inv = h('tbody');
  R.ord = h('tbody');
  const th = (cols, right) => h('thead', {}, h('tr', {}, ...cols.map((c, i) => h('th', { scope: 'col', style: { textAlign: right.includes(i) ? 'right' : 'left' } }, c))));
  R.right.append(
    h('section', { class: 'cy', style: { padding: 0 } },
      h('div', { style: { display: 'flex', alignItems: 'center', gap: '12px', padding: '18px 20px 12px' } },
        h('h3', { class: 'st' }, '庫存 ', h('span', { class: 'tag' }, '// INVENTORY')), R.pnl),
      h('div', { class: 'tscroll' }, h('table', { class: 't' }, th(['股票', '股數', '成本', '現價', '損益', '報酬'], [1, 2, 3, 4, 5]), R.inv))),
    h('section', { class: 'cy', style: { padding: 0 } },
      h('div', { style: { padding: '18px 20px 12px' } }, h('h3', { class: 'st' }, '今日委託 ', h('span', { class: 'tag' }, '// ORDERS'))),
      h('div', { class: 'tscroll' }, h('table', { class: 't' }, th(['時間', '股票', '買賣', '價格', '數量', '已成交', '狀態', '操作'], [3, 4, 5, 7]), R.ord))));
}

const empty = (tb, cols, text) => { tb.innerHTML = ''; tb.append(h('tr', {}, h('td', { colspan: cols, class: 'empty' }, text))); };

async function refreshLists() {
  try {
    const inv = await call('order_inventory');
    if (!inv.logged_in) { empty(R.inv, 6, '未登入富邦：新介面不登入，庫存請在舊介面查看'); R.pnl.textContent = ''; }
    else if (!inv.rows.length) { empty(R.inv, 6, inv.message || '目前無庫存'); }
    else {
      R.inv.innerHTML = '';
      inv.rows.forEach(r => R.inv.append(h('tr', {},
        h('th', { scope: 'row', style: { textAlign: 'left', fontWeight: 500 } }, `${r.name || ''} `, h('span', { class: 'mono', style: { color: '#7F9BC2', fontSize: '12px' } }, r.symbol)),
        h('td', { class: 'mono', style: { textAlign: 'right' } }, `${num(r.qty, 0)}${r.qty_note ? ' ' + r.qty_note : ''}`),
        h('td', { class: 'mono', style: { textAlign: 'right' } }, price(r.price_avg)),
        h('td', { class: 'mono', style: { textAlign: 'right' } }, price(r.price_now)),
        h('td', { class: `mono ${dirClass(r.pnl)}`, style: { textAlign: 'right' } }, num(r.pnl, 0, { sign: true })),
        h('td', { class: `mono ${dirClass(r.pnl_percent)}`, style: { textAlign: 'right' } }, `${num(r.pnl_percent, 2, { sign: true })}%`))));
      R.pnl.className = `mono ${dirClass(inv.total_pnl)}`;
      R.pnl.textContent = inv.total_pnl == null ? '' : `總損益 ${num(inv.total_pnl, 0, { sign: true })}`;
    }
  } catch (e) { empty(R.inv, 6, `讀取失敗：${e.message}`); }
  try {
    const od = await call('order_today');
    if (!od.logged_in) empty(R.ord, 8, '未登入富邦：新介面不登入，委託請在舊介面查看');
    else if (!od.rows.length) empty(R.ord, 8, od.message || '今日無委託');
    else {
      R.ord.innerHTML = '';
      const live = st && st.live_enabled;
      od.rows.forEach(r => {
        const buy = /buy|買/i.test(r.buy_sell);
        R.ord.append(h('tr', {},
          h('td', { class: 'mono' }, String(r.time || '').slice(0, 8)),
          h('th', { scope: 'row', class: 'mono', style: { textAlign: 'left', fontWeight: 500 } }, r.symbol),
          h('td', { class: buy ? 'up' : 'down' }, buy ? '買進' : '賣出'),
          h('td', { class: 'mono', style: { textAlign: 'right' } }, price(r.price)),
          h('td', { class: 'mono', style: { textAlign: 'right' } }, num(r.quantity, 0)),
          h('td', { class: 'mono', style: { textAlign: 'right' } }, num(r.filled_qty, 0)),
          h('td', {}, String(r.status ?? '')),
          h('td', { style: { textAlign: 'right' } }, live && r.order_no ? h('button', { class: 'btn', style: { height: '28px', fontSize: '12px' },
            onclick: () => cancelOrder(r) }, '取消') : null)));
      });
    }
  } catch (e) { empty(R.ord, 8, `讀取失敗：${e.message}`); }
}

async function cancelOrder(r) {
  const ok = await confirmBox('取消委託', `取消委託 ${r.symbol}（委託書號 ${r.order_no}）？`, '取消委託', true);
  if (!ok) return;
  try {
    const res = await call('order_cancel', r.order_no);
    toast(res.success ? '已送出取消' : `取消失敗：${res.message}`, res.success ? 'ok' : 'error');
    refreshLists();
  } catch (e) { toast(e.message, 'error'); }
}
