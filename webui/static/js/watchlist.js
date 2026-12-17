// 自選股管理：新增／批次匯入／族群／搜尋篩選排序／多選批次操作／忽略清單
import { h, call, runJob, waitJob, state, on, toast, num, badge, confirmBox, promptBox, modal, goto,
         setSymbol, store, ICONS } from './core.js';
import { loadWatchlist, loadGroups, toneClass } from './data.js';
import { startScan, confirmScanAll, track, isScanning, scanStatus } from './scan.js';

let R = {};
const F = { group: 'all', grade: 'all', q: '', sort: store.get('wl.sort', 'score') };
const sel = new Set();
let ignoreCount = 0;

// 篩選規則與舊介面 StockAnalysisApp._passes_filter 相同：
// A／B = grade；R = R 軌 R-TRADE（◆R 可交易）；賣出 = is_sell 且非 SKIP
const isSell = r => r.is_sell && !r.is_skip;
const GRADE_FILTERS = [
  ['all', '全部', () => true],
  ['A', 'A', r => r.grade === 'A'],
  ['B', 'B', r => r.grade === 'B'],
  ['R', '◆R', r => r.r_signal === 'R-TRADE'],
  ['SELL', '賣出', isSell],
];
const SORTS = [
  ['score', '分數 高→低', (a, b) => (b.quant_score ?? -1) - (a.quant_score ?? -1)],
  ['grade', '評級', (a, b) => gradeRank(a) - gradeRank(b) || (b.quant_score ?? -1) - (a.quant_score ?? -1)],
  ['rs', 'RS 排名', (a, b) => (a.rs_rank_60d ?? 1e9) - (b.rs_rank_60d ?? 1e9)],
  ['symbol', '代號', (a, b) => String(a.symbol).localeCompare(String(b.symbol))],
  ['last', '上次分析時間', (a, b) => String(b.last_analyzed || '').localeCompare(String(a.last_analyzed || ''))],
  ['custom', '自訂順序（同舊介面）', (a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0)],
];
const gradeRank = r => (isSell(r) ? 7 : { A: 0, B: 1, C: 2, WAIT: 3, SKIP: 4, X: 5 }[r.verdict] ?? 6);

export function init(root) {
  R.root = root;
  R.lastScan = h('span', { class: 'note' });
  R.scanBtn = h('button', { class: 'btnp', onclick: confirmScanAll }, '全部重新分析');
  root.append(h('header', { class: 'ph' },
    h('div', { style: { marginRight: 'auto' } }, h('div', { class: 'crumb' }, '自選清單'), h('h1', {}, '自選股管理')),
    h('div', { style: { display: 'flex', gap: '10px', flexWrap: 'wrap' } },
      h('button', { class: 'btn', onclick: exportCsv }, '匯出 CSV'), R.scanBtn)));
  R.scanBox = h('section', { class: 'cy', style: { padding: '12px 20px' } }, scanStatus());
  root.append(R.scanBox);
  root.append(addPanel());
  R.groupList = h('div', { class: 'grouplist' });
  R.ignoreNum = h('span', { class: 'mono', style: { fontSize: '20px', color: '#DCEBFF' } }, '—');
  const side = h('div', { class: 'col', style: { flex: '0 0 260px', minWidth: '220px' } },
    h('section', { class: 'cy', style: { display: 'flex', flexDirection: 'column', gap: '12px' } },
      h('h3', { class: 'st' }, '族群 ', h('span', { class: 'tag' }, '// GROUPS')), R.groupList,
      h('button', { class: 'btn', onclick: newGroup }, '＋ 新增族群')),
    h('section', { class: 'cy', style: { display: 'flex', flexDirection: 'column', gap: '8px' } },
      h('div', { style: { display: 'flex', justifyContent: 'space-between', alignItems: 'center' } }, h('span', {}, '忽略清單'), R.ignoreNum),
      h('div', { class: 'note' }, '自動交易「存股黑名單」：只看不動，不會被自動交易（ignore_list.json）'),
      h('button', { class: 'btn', disabled: true, title: '忽略清單管理頁設計中，請在舊介面自動交易視窗管理' }, '管理忽略清單 · 設計中')));
  root.append(h('div', { class: 'row', style: { alignItems: 'flex-start' } }, side, listPanel()));
  on('watchlist', () => { if (R.visible) renderList(); });
  on('groups', renderGroups);
  on('scan', () => { R.scanBtn.disabled = isScanning(); if (R.visible) renderSelbar(); });
}

export async function show() {
  R.visible = true;
  await Promise.all([loadWatchlist(true), loadGroups(), refreshIgnore()]);
  renderGroups();
  renderList();
}

async function refreshIgnore() {
  try { ignoreCount = ((await call('ignore_list')).symbols || []).length; } catch (e) { ignoreCount = 0; }
  R.ignoreNum.textContent = String(ignoreCount);
}

// ── 新增／匯入 ─────────────────────────────────────────────────────────
function groupSelect(extra) {
  const s = h('select', { class: 'in', ...extra });
  s.append(h('option', { value: '' }, '未分組'));
  (state.groups || []).forEach(g => s.append(h('option', { value: String(g.id) }, g.name)));
  return s;
}

function addPanel() {
  R.addInput = h('input', { class: 'in', placeholder: '例：2308 或 台達電', style: { width: '100%' },
    onkeydown: e => { if (e.key === 'Enter') addOne(); } });
  R.addGroup = groupSelect({ style: { width: '100%' } });
  on('groups', () => { const v = R.addGroup.value; const n = groupSelect({ style: { width: '100%' } }); n.value = v; R.addGroup.replaceWith(n); R.addGroup = n; });
  R.addAnalyze = h('input', { type: 'checkbox', checked: store.get('wl.addAnalyze', true) });
  R.batchText = h('textarea', { class: 'in', rows: 3, placeholder: '2330, 2454, 3017\n或每行一檔；亦可貼上含代號欄位的 CSV',
    style: { width: '100%', height: '84px', padding: '10px 12px', resize: 'vertical', lineHeight: 1.5 } });
  R.batchInfo = h('span', { class: 'note' });
  R.batchText.addEventListener('input', debounce(async () => {
    const t = R.batchText.value.trim();
    if (!t) { R.batchInfo.textContent = ''; return; }
    try { const c = await call('parse_codes', t); R.batchInfo.textContent = `辨識到 ${c.length} 檔`; } catch (e) { /* ignore */ }
  }, 300));
  return h('section', { class: 'cy', style: { display: 'flex', flexDirection: 'column', gap: '14px' } },
    h('h3', { class: 'st' }, '新增股票 ', h('span', { class: 'tag' }, '// ADD')),
    h('div', { class: 'row', style: { alignItems: 'flex-end', gap: '14px' } },
      h('label', { class: 'lb', style: { flex: '1 1 220px' } }, '代號或名稱', R.addInput),
      h('label', { class: 'lb', style: { flex: '0 1 200px' } }, '加入族群', R.addGroup),
      h('label', { class: 'chk', style: { height: '40px' } }, R.addAnalyze, '加入後立即分析'),
      h('button', { class: 'btnp', onclick: addOne }, '＋ 加入自選')),
    h('div', { class: 'lb' }, '批次匯入（貼上多檔代號，或匯入 CSV）', R.batchText),
    h('div', { style: { display: 'flex', gap: '10px', alignItems: 'center', flexWrap: 'wrap' } },
      h('button', { class: 'btn', onclick: pickCsv }, '選擇 CSV 檔'),
      h('button', { class: 'btnp', onclick: importBatch }, '匯入'), R.batchInfo));
}

function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

async function addOne() {
  const q = R.addInput.value.trim();
  if (!q) { R.addInput.focus(); return; }
  try {
    const { symbol, name } = await call('resolve_symbol', q);
    await doAdd([symbol], `${name || ''} ${symbol}`.trim());
    R.addInput.value = '';
  } catch (e) { toast(e.message, 'error'); }
}

async function pickCsv() {
  try {
    const r = await call('pick_csv');
    if (!r) return;
    R.batchText.value = r.codes.join(', ');
    R.batchInfo.textContent = `從 ${r.path.split(/[\\/]/).pop()} 辨識到 ${r.codes.length} 檔，確認後按「匯入」`;
  } catch (e) { toast(e.message, 'error'); }
}

async function importBatch() {
  const t = R.batchText.value.trim();
  if (!t) { toast('請先貼上代號或選擇 CSV 檔', 'warn'); return; }
  try {
    const codes = await call('parse_codes', t);
    if (!codes.length) { toast('沒有辨識到任何股票代號', 'warn'); return; }
    const ok = await confirmBox('批次匯入', `將匯入 ${codes.length} 檔：${codes.slice(0, 20).join('、')}${codes.length > 20 ? '…' : ''}`, '匯入');
    if (!ok) return;
    await doAdd(codes, `${codes.length} 檔`);
    R.batchText.value = ''; R.batchInfo.textContent = '';
  } catch (e) { toast(e.message, 'error'); }
}

async function doAdd(codes, label) {
  store.set('wl.addAnalyze', R.addAnalyze.checked);
  const gid = R.addGroup.value ? Number(R.addGroup.value) : null;
  const r = await call('add_stocks', codes, gid, R.addAnalyze.checked);
  const parts = [];
  if (r.added.length) parts.push(`已加入 ${r.added.length} 檔`);
  if (r.duplicate.length) parts.push(`${r.duplicate.length} 檔已在清單`);
  if (r.invalid.length) parts.push(`${r.invalid.length} 檔無效：${r.invalid.join('、')}`);
  if (r.over_limit.length) parts.push(`超過上限 ${r.limit} 檔，${r.over_limit.length} 檔未加入`);
  toast(parts.join('；') || `未加入 ${label}`, r.added.length ? 'ok' : 'warn', 6000);
  await Promise.all([loadWatchlist(true), loadGroups()]);
  if (r.job_id) track(r.job_id, `分析新加入的 ${r.added.length} 檔`);
}

// ── 族群 ─────────────────────────────────────────────────────────────
function renderGroups() {
  if (!R.groupList) return;
  const rows = state.watchlist || [];
  const items = [['all', '全部', rows.length, null]];
  (state.groups || []).forEach(g => items.push([String(g.id), g.name, g.count, g]));
  items.push(['none', '未分組', rows.filter(r => !r.group_id).length, null]);
  if (!items.some(i => i[0] === F.group)) F.group = 'all';
  R.groupList.innerHTML = '';
  items.forEach(([key, name, count, g]) => {
    const b = h('button', { class: F.group === key ? 'on' : '', 'aria-pressed': String(F.group === key),
      onclick: () => { F.group = key; renderGroups(); renderList(); } },
      h('span', { style: { overflow: 'hidden', textOverflow: 'ellipsis' } }, name),
      h('span', { style: { display: 'flex', alignItems: 'center', gap: '8px' } },
        g ? h('span', { class: 'gact' },
          h('span', { role: 'button', title: '重新命名', style: { fontSize: '12px', color: '#5FE6FF' }, onclick: e => { e.stopPropagation(); renameGroup(g); } }, '改名'),
          h('span', { role: 'button', title: '刪除族群', style: { fontSize: '12px', color: '#FF8A8A' }, onclick: e => { e.stopPropagation(); deleteGroup(g); } }, '刪除')) : null,
        h('span', { class: 'mono', style: { color: '#7F9BC2' } }, String(count))));
    R.groupList.append(b);
  });
}

async function newGroup() {
  const name = await promptBox('新增族群', '族群名稱');
  if (!name || !name.trim()) return;
  try { await call('create_group', name.trim()); toast(`已新增族群「${name.trim()}」`, 'ok'); await loadGroups(); }
  catch (e) { toast(e.message, 'error'); }
}
async function renameGroup(g) {
  const name = await promptBox('重新命名族群', '族群名稱', g.name);
  if (!name || !name.trim() || name.trim() === g.name) return;
  try { await call('rename_group', g.id, name.trim()); await loadGroups(); await loadWatchlist(true); }
  catch (e) { toast(e.message, 'error'); }
}
async function deleteGroup(g) {
  const ok = await confirmBox('刪除族群', `刪除「${g.name}」？其中 ${g.count} 檔股票會移到「未分組」，不會從自選清單移除。`, '刪除', true);
  if (!ok) return;
  try { await call('delete_group', g.id); if (F.group === String(g.id)) F.group = 'all'; await loadGroups(); await loadWatchlist(true); }
  catch (e) { toast(e.message, 'error'); }
}

// ── 清單 ─────────────────────────────────────────────────────────────
function listPanel() {
  R.search = h('input', { class: 'in', type: 'search', placeholder: '搜尋代號、名稱、產業', style: { width: '220px' },
    oninput: debounce(() => { F.q = R.search.value.trim().toLowerCase(); renderList(); }, 150) });
  R.gradeBar = h('div', { style: { display: 'flex', gap: '6px', flexWrap: 'wrap' } });
  const sortSel = h('select', { class: 'in', style: { height: '32px', fontSize: '12px' },
    onchange: e => { F.sort = e.target.value; store.set('wl.sort', F.sort); renderList(); } },
    ...SORTS.map(([k, l]) => h('option', { value: k }, l)));
  sortSel.value = F.sort;
  R.selbar = h('div', { class: 'selbar hidden' });
  R.tbody = h('tbody');
  R.checkAll = h('input', { type: 'checkbox', 'aria-label': '全選', onchange: e => {
    R.view.forEach(r => (e.target.checked ? sel.add(r.symbol) : sel.delete(r.symbol))); renderList(); } });
  R.foot = h('div', { class: 'note', style: { padding: '10px 20px' } });
  return h('section', { class: 'cy', style: { flex: '1 1 640px', minWidth: 0, padding: 0, display: 'flex', flexDirection: 'column' } },
    h('div', { style: { display: 'flex', alignItems: 'center', gap: '12px', padding: '18px 20px 12px', flexWrap: 'wrap' } },
      h('h3', { class: 'st' }, '自選清單 ', h('span', { class: 'tag' }, '// WATCHLIST')), R.lastScan,
      h('span', { style: { marginLeft: 'auto' } }), R.search),
    h('div', { style: { display: 'flex', alignItems: 'center', gap: '12px', padding: '0 20px 12px', flexWrap: 'wrap' } },
      R.gradeBar, h('span', { style: { marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: '8px', fontSize: '12px', color: '#7F9BC2' } }, '排序', sortSel)),
    R.selbar,
    h('div', { class: 'tscroll', style: { maxHeight: 'calc(100vh - 330px)', minHeight: '240px', overflowY: 'auto' } },
      h('table', { class: 't' },
        h('thead', { style: { position: 'sticky', top: 0, zIndex: 1 } }, h('tr', {},
          h('th', { scope: 'col', style: { width: '36px' } }, R.checkAll),
          ...['股票', '族群', '分', '評級', 'R 軌', '建議', '上次分析', '操作'].map((t, i) =>
            h('th', { scope: 'col', style: { textAlign: [2].includes(i) ? 'right' : i === 7 ? 'right' : 'left' } }, t)))),
        R.tbody)),
    R.foot);
}

function filtered() {
  const rows = state.watchlist || [];
  const gf = GRADE_FILTERS.find(g => g[0] === F.grade)[2];
  const sorter = (SORTS.find(s => s[0] === F.sort) || SORTS[0])[2];
  return rows.filter(r => {
    if (F.group === 'none' ? r.group_id : F.group !== 'all' && String(r.group_id) !== F.group) return false;
    if (!gf(r)) return false;
    if (F.q && !`${r.symbol} ${r.name} ${r.industry} ${r.group_name}`.toLowerCase().includes(F.q)) return false;
    return true;
  }).sort(sorter);
}

const fmtTime = s => (s ? String(s).slice(5, 16).replace('-', '/').replace('T', ' ') : '—');

function renderList() {
  if (!R.tbody) return;
  const rows = state.watchlist || [];
  // 已不存在的選取移除
  [...sel].forEach(s => { if (!rows.some(r => r.symbol === s)) sel.delete(s); });
  // 評級篩選按鈕（計數依目前族群）
  const inGroup = rows.filter(r => (F.group === 'none' ? !r.group_id : F.group === 'all' || String(r.group_id) === F.group));
  R.gradeBar.innerHTML = '';
  GRADE_FILTERS.forEach(([k, l, fn]) => R.gradeBar.append(h('button', {
    class: `pill ${F.grade === k ? 'on' : ''}`, 'aria-pressed': String(F.grade === k),
    title: k === 'R' ? 'R 軌可交易（R-TRADE），同舊介面「◆R 可交易」' : null,
    onclick: () => { F.grade = k; renderList(); } }, `${l} ${inGroup.filter(fn).length}`)));
  const last = rows.map(r => r.last_analyzed).filter(Boolean).sort().pop();
  R.lastScan.textContent = last ? `最近分析 ${fmtTime(last)}` : '';

  R.view = filtered();
  R.tbody.innerHTML = '';
  if (!R.view.length) {
    R.tbody.append(h('tr', {}, h('td', { colspan: 9, class: 'empty' }, rows.length ? '沒有符合條件的股票' : '自選清單是空的，從上方新增股票')));
  }
  R.view.forEach(r => {
    const name = String(r.name || '').replace(new RegExp(`^${r.symbol}\\s*`), '');
    const cb = h('input', { type: 'checkbox', checked: sel.has(r.symbol), 'aria-label': `選取 ${r.symbol}`,
      onchange: e => { e.target.checked ? sel.add(r.symbol) : sel.delete(r.symbol); renderSelbar(); syncCheckAll(); } });
    const advice = r.short_act || r.signal || '—';
    R.tbody.append(h('tr', { class: sel.has(r.symbol) ? 'sel' : '' },
      h('td', {}, cb),
      h('th', { scope: 'row', style: { textAlign: 'left', fontWeight: 500 } },
        h('a', { href: '#', onclick: e => { e.preventDefault(); goto('overview', r.symbol); } }, name || r.symbol),
        h('span', { class: 'mono', style: { color: '#7F9BC2', marginLeft: '8px', fontSize: '12px' } }, r.symbol)),
      h('td', {}, r.group_id ? h('span', { class: 'grp' }, r.group_name) : h('span', { style: { color: '#4E6A92' } }, '—')),
      h('td', { class: 'mono', style: { textAlign: 'right' } }, r.analyzed ? num(r.quant_score, 0) : '—'),
      h('td', {}, r.analyzed ? badge(r.verdict, isSell(r)) : h('span', { class: 'note' }, '待分析')),
      h('td', { style: { fontSize: '12px', color: '#B9CCE8', maxWidth: '140px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }, title: r.r_signal || '' }, r.r_signal || '—'),
      h('td', { class: toneClass(advice), title: [r.signal, r.scen_name, r.timing].filter(Boolean).join(' · ') }, advice),
      h('td', { class: 'mono', style: { fontSize: '12px', color: '#7F9BC2' } }, fmtTime(r.last_analyzed)),
      h('td', { style: { textAlign: 'right', whiteSpace: 'nowrap' } },
        h('button', { class: 'btn', style: { height: '30px', padding: '0 10px', fontSize: '12px' }, onclick: () => { setSymbol(r.symbol); goto('report'); } }, '分析'),
        h('button', { class: 'btn', style: { height: '30px', padding: '0 10px', fontSize: '12px', marginLeft: '6px', color: '#FF8A8A' }, onclick: () => removeSyms([r.symbol]) }, '移除'))));
  });
  R.foot.textContent = `顯示 ${R.view.length} / ${rows.length} 檔 · 上限 100 檔（同舊介面）`;
  renderSelbar();
  syncCheckAll();
}

function syncCheckAll() {
  const n = (R.view || []).filter(r => sel.has(r.symbol)).length;
  R.checkAll.checked = n > 0 && n === R.view.length;
  R.checkAll.indeterminate = n > 0 && n < R.view.length;
}

function renderSelbar() {
  R.selbar.innerHTML = '';
  if (!sel.size) { R.selbar.classList.add('hidden'); return; }
  R.selbar.classList.remove('hidden');
  const syms = [...sel];
  const small = { height: '32px', fontSize: '13px' };
  R.selbar.append(
    h('b', { style: { color: '#5FE6FF' } }, `已選取 ${syms.length} 檔`),
    h('button', { class: 'btn', style: small, disabled: isScanning(), onclick: () => startScan(syms) }, '重新分析'),
    h('button', { class: 'btn', style: small, onclick: () => moveSyms(syms) }, '移到族群…'),
    h('button', { class: 'btn', style: small, onclick: () => ignoreSyms(syms) }, '加入忽略清單'),
    h('button', { class: 'btn danger', style: small, onclick: () => removeSyms(syms) }, '移除所選'),
    h('button', { class: 'btn', style: { ...small, marginLeft: 'auto' }, onclick: () => { sel.clear(); renderList(); } }, '取消選取'));
}

// ── 批次操作 ───────────────────────────────────────────────────────────
async function removeSyms(syms) {
  const names = syms.map(s => (state.watchlist.find(r => r.symbol === s)?.name || s)).slice(0, 12);
  const ok = await confirmBox('移除自選股', `確定從自選清單移除 ${syms.length} 檔？\n${names.join('、')}${syms.length > 12 ? '…' : ''}\n\n（同舊介面刪除：會一併移除該股的自選紀錄）`, '移除', true);
  if (!ok) return;
  try {
    const r = await call('remove_stocks', syms);
    toast(`已移除 ${r.removed.length} 檔`, r.removed.length === syms.length ? 'ok' : 'warn');
    syms.forEach(s => sel.delete(s));
    await Promise.all([loadWatchlist(true), loadGroups()]);
  } catch (e) { toast(e.message, 'error'); }
}

async function moveSyms(syms) {
  const s = groupSelect({ style: { width: '100%' } });
  const v = await modal({ title: `移到族群（${syms.length} 檔）`, content: h('label', { class: 'lb' }, '目標族群', s),
    actions: [{ label: '取消', value: null }, { label: '移動', primary: true, value: () => s.value || 'none' }] });
  if (v === null || v === undefined) return;
  try {
    await call('move_to_group', syms, v === 'none' ? null : Number(v));
    toast(`已移動 ${syms.length} 檔`, 'ok');
    await Promise.all([loadWatchlist(true), loadGroups()]);
  } catch (e) { toast(e.message, 'error'); }
}

async function ignoreSyms(syms) {
  const ok = await confirmBox('加入忽略清單', `將 ${syms.length} 檔加入忽略清單（自動交易存股黑名單：只看不動，不會被自動交易）。股票仍保留在自選清單。`, '加入');
  if (!ok) return;
  try {
    const r = await call('add_to_ignore', syms);
    toast(r.added.length ? `已加入 ${r.added.length} 檔（共 ${r.total} 檔）` : '這些股票都已在忽略清單', r.added.length ? 'ok' : 'warn');
    refreshIgnore();
  } catch (e) { toast(e.message, 'error'); }
}

async function exportCsv() {
  try { const p = await call('export_watchlist_csv'); if (p) toast(`已匯出：${p}`, 'ok', 6000); }
  catch (e) { toast(e.message, 'error'); }
}
