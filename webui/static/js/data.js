// 跨頁共用資料：自選清單、清單報價、題材清單
import { call, runJob, state, emit, toast } from './core.js';

let wlPromise = null;
export async function loadWatchlist(force = false) {
  if (!force && wlPromise) return wlPromise;
  wlPromise = call('watchlist').then(rows => { state.watchlist = rows; emit('watchlist', rows); return rows; })
    .catch(e => { wlPromise = null; toast(`自選清單讀取失敗：${e.message}`, 'error'); return state.watchlist; });
  return wlPromise;
}

let qPromise = null;
export async function loadQuotes(force = false) {
  if (!force && qPromise) return qPromise;
  const syms = (state.watchlist || []).map(r => r.symbol);
  if (!syms.length) return {};
  qPromise = runJob('start_quotes', [syms], { interval: 700 })
    .then(q => { state.quotes = { ...state.quotes, ...q }; emit('quotes', state.quotes); return state.quotes; })
    .catch(e => { qPromise = null; console.warn('quotes', e); return state.quotes; });
  return qPromise;
}

// 建議文字的語氣顏色（純顯示：買/多 → 紅、賣/空 → 綠、其他 → 灰）
export function toneClass(text) {
  const s = String(text || '');
  if (/(賣|出場|減碼|避開|停損|空頭|偏空|不參與|跳過)/.test(s)) return 'down';
  if (/(買|進場|加碼|佈局|續抱|偏多|多頭|主攻)/.test(s)) return 'up';
  return 'flat';
}

export async function loadThemes() {
  try { state.themes = await call('theme_list'); } catch (e) { state.themes = state.themes || []; }
  emit('themes', state.themes);
  return state.themes;
}
