// 說明系統：ⓘ 按鈕 + 說明卡（內容來自 webui/help/help.json，依程式實際邏輯撰寫）
// 互動：點一下開、再點一下／點外面／按 Esc 關；可用鍵盤（Tab 到按鈕、Enter／Space 開關）；有 aria-label。
import { h, call } from './core.js';

let REG = null;
let loading = null;
let open = null;          // { btn, pop }
let seq = 0;              // 等待說明載入期間又被點／關掉時，讓舊的開啟動作作廢

export function loadHelp() {
  if (REG) return Promise.resolve(REG);
  return (loading ||= call('help_registry').then(d => { REG = d || {}; return REG; })
    .catch(e => { loading = null; console.error('[help] 說明載入失敗', e); return {}; }));
}
loadHelp();

function close(focusBack = false) {
  seq += 1;
  if (!open) return;
  const { btn, pop } = open;
  open = null;
  pop.remove();
  btn.setAttribute('aria-expanded', 'false');
  if (focusBack) btn.focus();
}

document.addEventListener('mousedown', e => {
  if (open && !open.pop.contains(e.target) && !open.btn.contains(e.target)) close();
}, true);
document.addEventListener('keydown', e => { if (e.key === 'Escape' && open) { e.stopPropagation(); close(true); } }, true);
window.addEventListener('resize', () => close());
document.addEventListener('scroll', e => { if (open && !open.pop.contains(e.target)) close(); }, true);

function place(btn, pop) {
  const r = btn.getBoundingClientRect();
  const W = Math.min(340, window.innerWidth - 24);
  pop.style.width = `${W}px`;
  let left = Math.min(Math.max(12, r.left - 20), window.innerWidth - W - 12);
  pop.style.left = `${left}px`;
  const ph = pop.offsetHeight;
  const below = r.bottom + 8;
  pop.style.top = `${below + ph > window.innerHeight - 12 && r.top - ph - 8 > 12 ? r.top - ph - 8 : Math.min(below, window.innerHeight - ph - 12)}px`;
}

function card(key, item) {
  const id = `help-${key.replace(/[^a-z0-9]/gi, '-')}`;
  const sec = (t, v) => (v ? h('div', { class: 'hsec' }, h('div', { class: 'hk' }, t), h('div', { class: 'hv' }, v)) : null);
  const pop = h('div', { class: 'helppop', role: 'dialog', 'aria-modal': 'false', 'aria-labelledby': `${id}-t`, tabindex: '-1' },
    h('div', { class: 'hhead' },
      h('b', { id: `${id}-t` }, item ? item.title : key),
      item && item.pending ? h('span', { class: 'hpend', title: '程式行為尚待確認' }, '待確認') : null,
      h('button', { class: 'hx', 'aria-label': '關閉說明', onclick: () => close(true) }, '✕')),
    item ? [sec('這是什麼', item.what), sec('怎麼算', item.how), sec('怎麼看', item.read)]
      : h('div', { class: 'hv' }, '這個項目還沒有說明。'),
    item && item.code ? h('div', { class: 'hcode' }, '程式：', h('span', { class: 'mono' }, item.code)) : null);
  return pop;
}

/** ⓘ 按鈕。key 對應 help.json 的鍵；label 是按鈕的無障礙名稱（預設用說明標題）。 */
export function info(key, label) {
  const btn = h('button', { type: 'button', class: 'helpi', 'aria-haspopup': 'dialog', 'aria-expanded': 'false',
    'aria-label': `說明：${label || key}` }, 'i');
  loadHelp().then(r => { if (r[key] && !label) btn.setAttribute('aria-label', `說明：${r[key].title}`); });
  btn.addEventListener('click', async e => {
    e.preventDefault(); e.stopPropagation();
    if (open && open.btn === btn) { close(); return; }
    close();
    const my = seq;
    const reg = await loadHelp();
    if (my !== seq || !btn.isConnected) return;
    const pop = card(key, reg[key]);
    document.body.append(pop);
    place(btn, pop);
    open = { btn, pop };
    btn.setAttribute('aria-expanded', 'true');
    pop.focus({ preventScroll: true });
  });
  return btn;
}

/** 文字＋ⓘ（表頭、卡片標題用） */
export function withInfo(text, key, attrs = {}) {
  return h('span', { class: 'withinfo', ...attrs }, text, info(key, text));
}
