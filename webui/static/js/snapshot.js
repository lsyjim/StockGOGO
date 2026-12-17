// 共用分析報告快照（前端）：版本守門、snapshot_updated 事件、報告時間·來源標記
// 後端以 window.__sgEvent 推送；另每 4 秒用 snapshot_events(seq) 補漏（同 seq 不重複處理）。
import { h, call, state, emit, toast } from './core.js';

const known = new Map();       // symbol -> 已知最新 version
let lastSeq = 0;
let polling = false;

export const versionOf = sym => known.get(String(sym)) || 0;

/** 舊版本不覆蓋新版本：回傳這份 payload 是否可以顯示 */
export function accept(p) {
  const v = p && p.snapshot ? p.snapshot.version : 0;
  const sym = String(p && p.symbol);
  if (v < versionOf(sym)) return false;
  if (v) known.set(sym, v);
  const cur = state.analyses[sym];
  if (!cur || !cur.snapshot || (cur.snapshot.version || 0) <= v) state.analyses[sym] = p;
  return true;
}

function handle(evt) {
  if (!evt || evt.seq <= lastSeq) return;
  lastSeq = evt.seq;
  if (evt.type !== 'snapshot_updated') return;
  const sym = String(evt.symbol);
  if (evt.version < versionOf(sym)) return;
  known.set(sym, evt.version);
  const cur = state.analyses[sym];
  if (cur && cur.snapshot && cur.snapshot.version < evt.version) delete state.analyses[sym];   // 讓畫面重抓
  emit('snapshot', evt);
}

export function initSnapshots() {
  window.__sgEvent = handle;
  if (polling) return;
  polling = true;
  call('snapshot_events', 0).then(r => { lastSeq = r.seq; }).catch(() => {});
  setInterval(async () => {
    try { (await call('snapshot_events', lastSeq)).events.forEach(handle); } catch (e) { /* 下次再試 */ }
  }, 4000);
}

/** 重新抓某檔快照（完整 payload）；有新版本才回傳 */
export async function fetchSnapshot(sym) {
  const p = await call('snapshot', sym, true);
  if (p && accept(p)) return p;
  return null;
}

/** 任何頁面的「重新分析」：force=True 覆蓋今日快照 */
export async function reanalyze(sym, source, { mode, onProgress } = {}) {
  const { runJob } = await import('./core.js');
  const p = await runJob('start_reanalyze', [sym, source, mode || null], { onProgress });
  accept(p);
  return p;
}

const fmt = s => (s ? String(s).slice(5, 16).replace('-', '/') : '—');

/** 報告欄：「14:30 · 題材掃描」＋過期／舊介面提示 */
export function stampCell(sym, rep, fallback) {
  if (!rep || !rep.stamp) return h('span', { class: 'mono', style: { fontSize: '12px', color: '#7F9BC2' } }, fmt(fallback));
  const box = h('span', { style: { display: 'inline-flex', flexDirection: 'column', gap: '2px', fontSize: '12px' } });
  const today = rep.is_today && !rep.stale;
  box.append(h('span', { class: 'mono', style: { color: today ? '#B5F4FF' : '#7F9BC2', whiteSpace: 'nowrap' },
    title: rep.from === 'legacy' ? '目前顯示的是舊介面寫入的分析摘要' : `快照 v${rep.version}` }, rep.stamp));
  if (rep.stale) box.append(h('span', { style: { color: '#FBBF24' } }, '舊介面較新'));
  else if (!rep.is_today) box.append(h('span', { style: { color: '#4E6A92' } }, '非今日'));
  return box;
}

/** 報告頁／彈窗的過期橫幅 */
export function staleBanner(snap, onUpdate) {
  if (!snap || !snap.stale) return null;
  return h('div', { class: 'banner', role: 'status' }, h('b', {}, '注意'),
    `${snap.stale_reason || '舊介面有較新的分析'}，目前顯示的是 ${snap.stamp} 的報告。`,
    h('button', { class: 'btnp', style: { height: '32px', marginLeft: 'auto' }, onclick: onUpdate }, '舊介面有較新的分析，按此更新'));
}

export function reportNote(snap) {
  if (!snap) return '';
  const base = `報告 ${snap.stamp}${snap.is_today ? '' : '（非今日）'} · v${snap.version}`;
  return snap.mode === 'full' ? `${base} · 完整版` : `${base} · 快速版（不含基本面、風險、策略）`;
}
export { toast };
