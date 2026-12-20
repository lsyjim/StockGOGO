// 啟動、導覽、全域提醒
import { $, h, call, state, toast, navIcon, ICONS, onJobs, setSymbol } from './core.js';
import * as overview from './overview.js';
import * as watchlist from './watchlist.js';
import * as theme from './theme.js';
import { initSnapshots } from './snapshot.js';
import * as report from './report.js';
import * as backtest from './backtest.js';
import * as order from './order.js';
import * as about from './about.js';
import { resumeScan } from './scan.js';
import { closeStock } from './stockview.js';

const PAGES = { overview, theme, watchlist, report, backtest, order, about };
const inited = new Set();
let current = null;

function buildNav(nav) {
  const el = $('#nav');
  el.innerHTML = '';
  el.append(h('div', { class: 'logo', html: ICONS.logo, title: 'StockGOGO' }));
  const enabled = nav.filter(n => n.enabled);
  const pending = nav.filter(n => !n.enabled && n.key !== 'settings');
  for (const n of enabled) {
    el.append(h('a', { href: `#/${n.key}`, 'aria-label': n.label, 'data-tip': n.label, 'data-key': n.key, html: navIcon(n.key) }));
  }
  el.append(h('div', { class: 'sep' }));
  for (const n of pending) {
    el.append(h('div', { class: 'navi disabled', role: 'link', 'aria-disabled': 'true', 'aria-label': `${n.label}（設計中）`,
      'data-tip': `${n.label} · 設計中（請暫用舊介面）`, html: navIcon(n.key),
      onclick: () => toast(`「${n.label}」尚未設計，請暫時在舊介面（python main.py）使用。`, 'warn') }));
  }
  const s = nav.find(n => n.key === 'settings');
  if (s) {
    el.append(h('div', { class: 'navi disabled bottom', role: 'link', 'aria-disabled': 'true', 'aria-label': '系統設定（設計中）',
      'data-tip': '系統設定 · 設計中', html: navIcon('settings'),
      onclick: () => toast('「系統設定」尚未設計，請暫時在舊介面使用。', 'warn') }));
  }
}

function route() {
  const m = location.hash.match(/^#\/(\w+)(?:\?(.*))?$/);
  closeStock();
  let key = m ? m[1] : 'overview';
  if (!PAGES[key]) key = 'overview';
  const params = new URLSearchParams(m && m[2] ? m[2] : '');
  if (params.get('symbol')) setSymbol(params.get('symbol'));
  document.querySelectorAll('.page').forEach(p => p.classList.toggle('active', p.dataset.page === key));
  document.querySelectorAll('#nav a').forEach(a => a.classList.toggle('active', a.dataset.key === key));
  const page = PAGES[key];
  const root = $(`#page-${key}`);
  if (!inited.has(key)) { inited.add(key); page.init(root); }
  current = key;
  page.show && page.show(params);
  window.scrollTo(0, 0);
}

const dismissed = new Set();
function showBanner(text, key) {
  const box = $('#banners');
  if (dismissed.has(key) || box.querySelector(`[data-key="${key}"]`)) return;
  box.append(h('div', { class: 'banner', role: 'alert', 'data-key': key },
    h('b', {}, '注意'), text,
    h('button', { class: 'btn sm x', onclick: e => { dismissed.add(key); e.target.closest('.banner').remove(); } }, '知道了')));
}

async function main() {
  onJobs(map => $('#jobbar').classList.toggle('hidden', map.size === 0));
  try {
    state.boot = await call('boot');
  } catch (e) {
    document.body.append(h('div', { class: 'banner' }, `無法連線後端：${e.message}`));
    return;
  }
  buildNav(state.boot.nav);
  for (const w of state.boot.warnings || []) showBanner(w, w);
  window.addEventListener('hashchange', route);
  route();
  resumeScan();   // 重新整理後接回背景中的掃描
  initSnapshots(); // 共用報告快照：snapshot_updated 事件
  // 舊介面偵測：載入時立即檢查一次，之後每 30 秒檢查（涵蓋之後才啟動的舊介面）
  const checkOld = async () => {
    try {
      const ws = await call('instance_warnings');
      [...dismissed].forEach(k => { if (!ws.includes(k)) dismissed.delete(k); });   // 舊介面關閉後再開 → 再提醒
      ws.forEach(w => showBanner(w, w));
    } catch { /* ignore */ }
  };
  checkOld();
  setInterval(checkOld, 30000);
}

main();
