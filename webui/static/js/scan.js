// 全部重新分析（Scan）共用狀態：自選清單頁與總覽共用同一個背景工作與進度顯示。
// 進度文字沿用舊介面 _update_progress：「刷新中：12/86 (2330)」，結束後顯示「上次掃描 HH:MM」。
import { h, call, waitJob, state, on, emit, toast, confirmBox, store } from './core.js';
import { loadWatchlist } from './data.js';

export const scan = { jobId: null, label: '', snap: null, counts: null, lastAt: store.get('scan.lastAt', '') };

const emitScan = () => emit('scan', scan);
export const isScanning = () => !!scan.jobId;

/** 從進度訊息取出「12/86」計數（後端訊息格式：刷新中：done/total (symbol)）。 */
export function scanCounts(s = scan.snap) {
  const m = /(\d+)\s*\/\s*(\d+)/.exec((s && s.message) || '');
  return m ? { done: Number(m[1]), total: Number(m[2]) } : null;
}

/** symbols：null＝全部（含 RS 排名）；陣列＝只重算這些。 */
export async function startScan(symbols, label) {
  if (isScanning()) { toast('已有分析在進行中', 'warn'); return; }
  try {
    const jobId = await call('start_scan', symbols);
    const n = Array.isArray(symbols) ? symbols.length : (state.watchlist || []).length;
    track(jobId, label || (Array.isArray(symbols) ? `重新分析 ${n} 檔` : '全部重新分析'));
  } catch (e) { toast(e.message, 'error'); }
}

export async function confirmScanAll() {
  const n = (state.watchlist || []).length;
  if (!n) { toast('自選清單是空的', 'warn'); return; }
  if (isScanning()) { toast('已有分析在進行中', 'warn'); return; }
  const ok = await confirmBox('全部重新分析',
    `將以掃描模式重新分析全部 ${n} 檔（同舊介面「Scan」，含籌碼更新與 RS 排名），約需數分鐘。`, '開始');
  if (ok) startScan(null);
}

export const cancelScan = () => { if (scan.jobId) call('job_cancel', scan.jobId).catch(() => {}); };

export async function track(jobId, label) {
  if (scan.jobId === jobId) return;
  scan.jobId = jobId; scan.label = label; scan.snap = null; scan.counts = null;
  emitScan();
  let res = null, err = null;
  try {
    res = await waitJob(jobId, { interval: 800, onProgress: s => { scan.snap = s; scan.counts = scanCounts(s) || scan.counts; emitScan(); } });
  } catch (e) { err = e; }
  const failed = (res && res.errors) || [];
  if (err) {
    toast(err.cancelled ? `${label}已取消（已完成的部分已寫入）` : `${label}失敗：${err.message}`, err.cancelled ? 'warn' : 'error', 8000);
  } else {
    const head = res && res.cancelled ? `${label}已取消（已完成的部分已寫入）` : `${label}完成`;
    toast(`${head}${res && res.ok != null ? `：成功 ${res.ok}/${res.total} 檔` : ''}` +
      `${failed.length ? `，失敗 ${failed.length} 檔（${failed.slice(0, 3).join('；')}）` : ''}`,
      failed.length || (res && res.cancelled) ? 'warn' : 'ok', 8000);
  }
  const t = new Date();
  scan.lastAt = `${String(t.getMonth() + 1).padStart(2, '0')}/${String(t.getDate()).padStart(2, '0')} ${String(t.getHours()).padStart(2, '0')}:${String(t.getMinutes()).padStart(2, '0')}`;
  store.set('scan.lastAt', scan.lastAt);
  scan.jobId = null; scan.snap = null;
  emitScan();
  await loadWatchlist(true);
}

/** 重新整理頁面後，接回仍在背景執行的掃描。 */
export async function resumeScan() {
  try {
    const jobs = await call('jobs_running');
    const j = (jobs || []).find(x => x.kind === 'scan');
    if (j) track(j.id, j.label || '重新分析');
  } catch { /* ignore */ }
}

/** 進度條元件：掃描中顯示「刷新中：x/y (代號)」、百分比、已用時間、取消；閒置時顯示上次掃描時間。 */
export function scanStatus({ compact = false } = {}) {
  const el = h('div', { class: 'scanstat', role: 'status', 'aria-live': 'polite' });
  const render = () => {
    el.innerHTML = '';
    if (!scan.jobId) {
      el.className = 'scanstat idle';
      el.append(h('span', { class: 'note' }, `上次掃描 ${scan.lastAt || '—'}`));
      return;
    }
    const s = scan.snap || {};
    const c = scan.counts;
    const pct = Math.round(100 * (s.progress || 0));
    el.className = 'scanstat run';
    el.append(
      h('div', { class: 'busy' }, h('span', { class: 'spinner' }),
        h('b', { style: { color: '#5FE6FF', whiteSpace: 'nowrap' } }, c ? `${c.done}/${c.total}` : '準備中'),
        h('span', { style: { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0 } },
          s.message || `${scan.label}…`),
        h('span', { class: 'mono', style: { marginLeft: 'auto', whiteSpace: 'nowrap' } },
          `${pct}% · ${Math.round(s.elapsed || 0)} 秒`),
        h('button', { class: 'btn', style: { height: compact ? '26px' : '30px', fontSize: '12px', padding: '0 10px' }, onclick: cancelScan }, '取消')),
      h('div', { class: 'progress', style: { marginTop: compact ? '6px' : '10px' } }, h('i', { style: { width: `${pct}%` } })));
  };
  on('scan', render);
  render();
  return el;
}
