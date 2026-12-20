// 共用：API 呼叫、背景工作輪詢、格式化、Toast/Modal、小圖
export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
    else if (k === 'html') el.innerHTML = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

export function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

// ── API ─────────────────────────────────────────────────────────────
let _ready;
export function apiReady() {
  if (!_ready) {
    _ready = new Promise(resolve => {
      if (window.pywebview && window.pywebview.api) return resolve();
      window.addEventListener('pywebviewready', () => resolve(), { once: true });
    });
  }
  return _ready;
}

export async function call(method, ...args) {
  await apiReady();
  const fn = window.pywebview.api[method];
  if (!fn) throw new Error(`API 不存在：${method}`);
  const r = await fn(...args);
  if (!r || !r.ok) {
    const err = new Error((r && r.error) || '未知錯誤');
    err.kind = r && r.kind;
    throw err;
  }
  return r.data;
}

const jobListeners = new Set();
export const runningJobs = new Map();
export function onJobs(fn) { jobListeners.add(fn); }
function emitJobs() { jobListeners.forEach(f => { try { f(runningJobs); } catch (e) { console.error(e); } }); }

/** 啟動背景工作並輪詢到結束。onProgress(snapshot) 每次輪詢呼叫。回傳 result；失敗 throw。 */
export async function runJob(startMethod, args = [], { onProgress, interval = 400 } = {}) {
  const jobId = await call(startMethod, ...args);
  return waitJob(jobId, { onProgress, interval });
}

export async function waitJob(jobId, { onProgress, interval = 400 } = {}) {
  for (;;) {
    let s;
    try { s = await call('job_status', jobId); }
    catch (e) { runningJobs.delete(jobId); emitJobs(); throw e; }
    if (s.status === 'running') { runningJobs.set(jobId, s); emitJobs(); }
    onProgress && onProgress(s);
    if (s.status !== 'running') {
      runningJobs.delete(jobId); emitJobs();
      if (s.status === 'done') return s.result;
      if (s.status === 'cancelled') { const e = new Error('已取消'); e.cancelled = true; throw e; }
      throw new Error(s.error || '工作失敗');
    }
    await new Promise(r => setTimeout(r, interval));
  }
}

// ── 格式化（台股：紅漲綠跌，一律帶 ▲▼ 或正負號）─────────────────────
export function num(v, dec = 0, { sign = false, dash = '—' } = {}) {
  if (v === null || v === undefined || v === '' || Number.isNaN(Number(v))) return dash;
  const n = Number(v);
  if (!Number.isFinite(n)) return dash;
  const s = n.toLocaleString('en-US', { minimumFractionDigits: dec, maximumFractionDigits: dec });
  return sign && n > 0 ? '+' + s : s;
}
export function price(v) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
  const n = Number(v);
  return num(n, n >= 1000 ? 0 : n >= 100 ? 1 : 2);
}
export const dirClass = v => (v === null || v === undefined || !Number.isFinite(Number(v)) ? 'flat' : v > 0 ? 'up' : v < 0 ? 'down' : 'flat');
export const arrow = v => (v > 0 ? '▲' : v < 0 ? '▼' : '—');
export function pctText(v, dec = 2) { return chgFmt(v, { dec, pct: true }).text; }
export function signed(v, dec = 0) { return num(v, dec, { sign: true }); }

/**
 * 全站唯一的「漲跌／買賣超」格式：正＝紅（▲ 或 +）、負＝綠（▼ 或 −）、0＝中性色，無值為「—」。
 *   style: 'arrow'（▲ 1.23%，漲跌幅）或 'sign'（+1,234 張，買賣超、損益）
 *   回傳 { text, cls }；chg() 直接回傳 <span>，可加在任何表格或卡片。
 */
export function chgFmt(v, { dec = 2, pct = false, unit = '', style = 'arrow' } = {}) {
  if (v === null || v === undefined || v === '' || !Number.isFinite(Number(v))) return { text: '—', cls: 'flat' };
  const n = Number(v);
  const abs = num(Math.abs(n), dec) + (pct ? '%' : '') + (unit ? ` ${unit}` : '');
  const zero = Math.abs(n) < 0.5 * Math.pow(10, -dec);
  const cls = zero ? 'flat' : n > 0 ? 'up' : 'down';
  if (style === 'sign') return { text: zero ? abs : `${n > 0 ? '+' : '−'}${abs}`, cls };
  return { text: zero ? abs : `${n > 0 ? '▲' : '▼'} ${abs}`, cls };
}
export function chg(v, opts = {}) {
  const f = chgFmt(v, opts);
  return h('span', { class: `mono ${f.cls}${opts.cls ? ' ' + opts.cls : ''}`, title: opts.title || null }, f.text);
}
export function netClass(v) { return v > 0 ? 'up' : v < 0 ? 'down' : 'flat'; }

// 評級顏色：A 紅、B 琥珀、R(C/X/SKIP/WAIT) 灰藍、SELL 綠
export function gradeClass(g, isExit) {
  if (isExit || g === 'SELL') return 'gS';
  if (g === 'A') return 'gA';
  if (g === 'B') return 'gB';
  return 'gR';
}
export const gradeColor = (g, isExit) =>
  ({ gA: '#FF5A5A', gB: '#FBBF24', gR: '#9FB6D6', gS: '#2FE0A0' }[gradeClass(g, isExit)]);
export const GRADE_TEXT = { SKIP: '跳過', WAIT: '等待', X: '無訊號', SELL: 'SELL' };
export function badge(g, isExit, extraClass = '') {
  const label = g || '—';
  return h('span', { class: `badge ${gradeClass(g, isExit)} ${extraClass}`, title: GRADE_TEXT[g] || '' }, label);
}

// ── Toast / Modal ─────────────────────────────────────────────────
export function toast(msg, type = 'info', ms = 4200) {
  let box = $('#toasts');
  const t = h('div', { class: `toast ${type === 'error' ? 'err' : type}` }, msg);
  box.append(t);
  setTimeout(() => t.remove(), type === 'error' ? Math.max(ms, 7000) : ms);
}

export function modal({ title, body, content, actions = [{ label: '確定', primary: true, value: true }], width }) {
  return new Promise(resolve => {
    const bg = h('div', { class: 'modal-bg' });
    const box = h('div', { class: 'modal cy accent', role: 'dialog', 'aria-modal': 'true', style: width ? { width } : null });
    const close = v => { bg.remove(); document.removeEventListener('keydown', onKey); resolve(v); };
    const onKey = e => { if (e.key === 'Escape') close(null); };
    document.addEventListener('keydown', onKey);
    box.append(h('h3', {}, title || ''));
    if (body) box.append(h('div', { class: 'body' }, body));
    if (content) box.append(content);
    const acts = h('div', { class: 'acts' });
    actions.forEach(a => acts.append(h('button', {
      class: a.primary ? 'btnp' : (a.danger ? 'btn danger' : 'btn'), style: a.style || null,
      onclick: () => close(typeof a.value === 'function' ? a.value() : a.value),
    }, a.label)));
    box.append(acts);
    bg.append(box);
    bg.addEventListener('mousedown', e => { if (e.target === bg) close(null); });
    document.body.append(bg);
    const first = box.querySelector('input, select, textarea') || acts.querySelector('.btnp');
    first && first.focus();
  });
}
export const confirmBox = (title, body, okLabel = '確定', danger = false) =>
  modal({ title, body, actions: [{ label: '取消', value: false }, { label: okLabel, primary: !danger, danger, value: true }] });

export async function promptBox(title, label, value = '') {
  const inp = h('input', { class: 'in', value });
  const r = await modal({
    title, content: h('label', { class: 'lb' }, label, inp),
    actions: [{ label: '取消', value: null }, { label: '確定', primary: true, value: () => inp.value }],
  });
  return r;
}

// ── 小圖 ───────────────────────────────────────────────────────────
export function sparkline(values, { w = 96, hgt = 24, color } = {}) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('width', w); svg.setAttribute('height', hgt); svg.setAttribute('viewBox', `0 0 ${w} ${hgt}`);
  svg.setAttribute('aria-hidden', 'true');
  if (!values || values.length < 2) return svg;
  const mn = Math.min(...values), mx = Math.max(...values), span = mx - mn || 1;
  const pts = values.map((v, i) => `${(i * (w - 1) / (values.length - 1)).toFixed(1)},${(2 + (hgt - 4) * (1 - (v - mn) / span)).toFixed(1)}`).join(' ');
  const pl = document.createElementNS(ns, 'polyline');
  const up = values[values.length - 1] >= values[0];
  pl.setAttribute('points', pts); pl.setAttribute('fill', 'none');
  pl.setAttribute('stroke', color || (up ? '#FF5A5A' : '#2FE0A0')); pl.setAttribute('stroke-width', '1.6');
  svg.append(pl);
  return svg;
}

export function ring(score, grade, isExit, size = 104) {
  const r = 44, c = 2 * Math.PI * r;
  const p = Math.max(0, Math.min(100, Number(score) || 0)) / 100;
  const col = gradeColor(grade, isExit);
  const label = esc(grade || '—');
  const fs = label.length > 2 ? 18 : 30;
  return h('div', {
    html: `<svg width="${size}" height="${size}" viewBox="0 0 104 104" role="img" aria-label="方向位置分 ${esc(score ?? '—')}，評級 ${label}">
      <circle cx="52" cy="52" r="${r}" fill="none" stroke="#0E2A52" stroke-width="10"/>
      <circle cx="52" cy="52" r="${r}" fill="none" stroke="${col}" stroke-width="10" stroke-linecap="round"
        stroke-dasharray="${(c * p).toFixed(0)} ${c.toFixed(0)}" transform="rotate(-90 52 52)"/>
      <text x="52" y="${52 + fs / 3}" text-anchor="middle" font-family="Orbitron" font-size="${fs}" font-weight="700" fill="#DCEBFF">${label}</text></svg>`,
    style: { flex: 'none', lineHeight: 0 },
  });
}

export function barsSvg(values, { w = 220, hgt = 44 } = {}) {
  // 法人買賣超小長條：紅買綠賣，基線置中
  const vals = values.map(v => (v === null || v === undefined ? null : Number(v)));
  const mx = Math.max(1, ...vals.filter(v => v !== null).map(Math.abs));
  const n = vals.length || 1, bw = Math.max(4, Math.floor(w / n) - 8), mid = hgt / 2;
  let s = '';
  vals.forEach((v, i) => {
    const x = i * (w / n) + 2;
    if (v === null) { s += `<rect x="${x}" y="${mid - 1}" width="${bw}" height="2" fill="#1B4C8A"><title>資料缺漏</title></rect>`; return; }
    const hh = Math.max(1, Math.abs(v) / mx * (mid - 2));
    s += `<rect x="${x}" y="${v >= 0 ? mid - hh : mid}" width="${bw}" height="${hh}" fill="${v >= 0 ? '#FF5A5A' : '#2FE0A0'}"><title>${signed(v)} 張</title></rect>`;
  });
  s += `<line x1="0" x2="${w}" y1="${mid}" y2="${mid}" stroke="#1B4C8A"/>`;
  return h('div', { html: `<svg width="${w}" height="${hgt}" viewBox="0 0 ${w} ${hgt}">${s}</svg>`, style: { lineHeight: 0 } });
}

// 極簡 Markdown（AI 回覆用）：先跳脫再轉換，只支援標題、粗體、清單、連結、程式碼、段落
export function mdToHtml(src) {
  const lines = esc(src || '').split('\n');
  let out = '', inList = null;
  const inline = s => s
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
    .replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" target="_blank" rel="noopener">$2</a>');
  const closeList = () => { if (inList) { out += `</${inList}>`; inList = null; } };
  for (const raw of lines) {
    const l = raw.trimEnd();
    let m;
    if ((m = l.match(/^(#{1,4})\s+(.*)$/))) { closeList(); out += `<h${m[1].length + 1}>${inline(m[2])}</h${m[1].length + 1}>`; }
    else if ((m = l.match(/^\s*[-*•]\s+(.*)$/))) { if (inList !== 'ul') { closeList(); out += '<ul>'; inList = 'ul'; } out += `<li>${inline(m[1])}</li>`; }
    else if ((m = l.match(/^\s*\d+[.)]\s+(.*)$/))) { if (inList !== 'ol') { closeList(); out += '<ol>'; inList = 'ol'; } out += `<li>${inline(m[1])}</li>`; }
    else if (!l.trim()) { closeList(); }
    else { closeList(); out += `<p>${inline(l)}</p>`; }
  }
  closeList();
  return out;
}

// 簡單的 localStorage 狀態
export const store = {
  get(k, d) { try { const v = localStorage.getItem('sg.' + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem('sg.' + k, JSON.stringify(v)); } catch { /* ignore */ } },
};

export const ICONS = {
  logo: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#04111F" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 17l6-6 4 4 8-8"/></svg>',
  overview: '<rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/>',
  theme: '<rect x="3" y="3" width="8" height="8"/><rect x="13" y="3" width="8" height="5"/><rect x="13" y="10" width="8" height="11"/><rect x="3" y="13" width="8" height="8"/>',
  about: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/>',
  watchlist: '<path d="M12 3l2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3 6.5 20.2l1-6.2L3 9.6l6.2-.9z"/>',
  report: '<path d="M6 3h9l4 4v14H6z"/><path d="M15 3v4h4M9 12h7M9 16h7"/>',
  backtest: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l3 2"/>',
  signal_recall: '<path d="M9 12l2 2 4-4"/><circle cx="12" cy="12" r="9"/>',
  order: '<path d="M7 7h10v10H7z"/><path d="M12 3v4M12 17v4M3 12h4M17 12h4"/>',
  correlation: '<rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/>',
  historical: '<rect x="3" y="5" width="18" height="16" rx="1"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  auto_trader: '<rect x="5" y="7" width="14" height="12" rx="2"/><path d="M12 3v4M9 12h.01M15 12h.01M9 16h6"/>',
  r_positions: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4"/><path d="M12 3v3M12 18v3M3 12h3M18 12h3"/>',
  ai_settings: '<path d="M12 3l1.8 4.7L18.5 9.5 13.8 11.3 12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/><path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  search: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#8C9AB3" stroke-width="2" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>',
  spark: '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#38E1FF" stroke-width="2" aria-hidden="true"><path d="M12 3l1.8 4.7L18.5 9.5 13.8 11.3 12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/><path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/></svg>',
  send: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>',
  ok: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#2FE0A0" stroke-width="2.4" style="margin-top:3px;flex:none" aria-label="符合" role="img"><path d="M5 12l5 5 9-10"/></svg>',
  no: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#FF5A5A" stroke-width="2.4" style="margin-top:3px;flex:none" aria-label="不符合" role="img"><path d="M6 6l12 12M18 6L6 18"/></svg>',
  info: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#7F9BC2" stroke-width="2.4" style="margin-top:3px;flex:none" aria-label="資訊" role="img"><circle cx="12" cy="12" r="2"/></svg>',
};
export const navIcon = key => `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">${ICONS[key] || ''}</svg>`;

// 跨頁共用狀態
export const state = {
  symbol: store.get('symbol', '2330'),
  boot: null,
  watchlist: [],
  quotes: {},
  analyses: {},       // symbol -> payload（quick/report）
};
const listeners = {};
export function on(evt, fn) { (listeners[evt] ||= new Set()).add(fn); }
export function emit(evt, data) { (listeners[evt] || []).forEach(f => { try { f(data); } catch (e) { console.error(e); } }); }

export function setSymbol(sym) {
  sym = String(sym || '').trim().toUpperCase();
  if (!sym || sym === state.symbol) return;
  state.symbol = sym;
  store.set('symbol', sym);
  emit('symbol', sym);
}
export const goto = (page, symbol) => { if (symbol) setSymbol(symbol); location.hash = `#/${page}`; };

// 外部連結：一律交給系統瀏覽器（pywebview 主視窗不跳離程式）
document.addEventListener('click', e => {
  const a = e.target.closest && e.target.closest('a[href]');
  if (!a) return;
  const href = a.getAttribute('href') || '';
  if (!/^https?:\/\//i.test(href)) return;
  e.preventDefault();
  call('open_external', href).catch(err => toast(`無法開啟連結：${err.message}`, 'error'));
}, true);
