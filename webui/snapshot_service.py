"""共用分析報告快照：同一檔股票全系統只有一份最新報告。

所有顯示報告內容的地方（自選清單、完整報告、AI 判讀、題材明細、排行與推薦、今日精選、
個股快速檢視、總覽評級卡）都只能透過本模組取資料；本模組以外不准保留報告快取。

資料表（啟動時冪等建立，與 main.migrate_watchlist_r_signal、webui.groups 相同的
「只新增、不改既有資料表」升級方式）：

  analysis_snapshot(symbol PK, trading_date, generated_at, source, grade, score,
                    verdict_json, result_json, version, mode, history_at, wl_at)
    - verdict_json：report_formatter.build_verdict 的輸出（單一真相源）
    - result_json：只存完整報告頁、AI 判讀、R 軌需要的欄位（RESULT_KEYS）
    - mode：scan／full（見 webui/analysis.py）
    - history_at／wl_at：寫入當下 analysis_history 最新時間、watchlist.last_analyzed，
      之後拿來判斷「舊介面有沒有做過更新的分析」
  ai_interp_snapshot(interp_id PK, symbol, snapshot_version, created_at)
    - AI 判讀當時使用的快照版本（不改既有 ai_interpretations 資料表）

一致性規則：
  - ensure_snapshot：今日有效快照且 force=False → 直接回傳；否則重跑分析、寫回舊介面資料表、
    寫入快照（version + 1），並推送 snapshot_updated 事件。
  - 單股鎖：同一檔同時觸發只跑一次，後到的等待並拿到同一份結果。
  - 舊介面不呼叫本模組。舊介面分析過（analysis_history 或 watchlist.last_analyzed 比快照新）
    → 標成過期（analysis_history 只存一層扁平化資料，無法完整重建 build_verdict，所以不重建）。
"""

import collections
import datetime
import json
import threading

from webui import db_safe
from webui.serialize import to_jsonable

SOURCES = {
    'watchlist': '自選清單',
    'theme_scan': '題材掃描',
    'stock_view': '個股檢視',
    'report_page': '完整報告',
    'manual': '手動',
    'legacy': '舊介面',
}
DEFAULT_MODE = {'watchlist': 'scan', 'theme_scan': 'scan', 'stock_view': 'scan',
                'report_page': 'full', 'manual': 'full'}
STALE_LEGACY = '舊介面有較新的分析'

# 完整報告頁（webui.analysis.payload）、AI 判讀（report_formatter.build_ai_report）、
# R 軌（r_track.evaluate_r_track）用到的 result 頂層欄位
RESULT_KEYS = (
    'symbol', 'name', 'mode', 'current_price', 'prev_close', 'price_change', 'price_change_pct',
    'price_source', 'data_time', 'analysis_basis', 'analysis_date', 'is_historical',
    'scan_compare_note', 'theme_info', 'technical', 'fundamental', 'recommendation',
    'decision_matrix', 'trend', 'bias', 'relative_strength', 'rs_rank_60d', 'volume_price',
    'volume_analysis', 'mean_reversion', 'chip_flow', 'chip_strength', 'market_regime',
    'price_anomaly', 'revenue_momentum', 'risk_manager', 'risk_metrics', 'support_resistance',
    'timeframe_profile', 'pattern_analysis', 'wave_analysis', 'avg_vol_20d_lots',
    'best_strategy', 'strategies',
)


def migrate(path=None):
    db_safe.run_write([
        ("""CREATE TABLE IF NOT EXISTS analysis_snapshot (
                symbol       TEXT PRIMARY KEY,
                trading_date TEXT,
                generated_at TEXT,
                source       TEXT,
                grade        TEXT,
                score        REAL,
                verdict_json TEXT,
                result_json  TEXT,
                version      INTEGER NOT NULL DEFAULT 0,
                mode         TEXT,
                history_at   TEXT,
                wl_at        TEXT
            )""", ()),
        ("""CREATE TABLE IF NOT EXISTS ai_interp_snapshot (
                interp_id        INTEGER PRIMARY KEY,
                symbol           TEXT NOT NULL,
                snapshot_version INTEGER,
                created_at       TEXT
            )""", ()),
    ], path)


def _now():
    return datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')


# ── 交易日 ────────────────────────────────────────────────────────────
def current_trading_date(today=None, path=None):
    """「今日」的交易日：trading_calendar 中 ≤ 今天的最新一日。

    交易日曆由籌碼排程在收盤後才補上當天，所以盤中（平日、日曆最新日 < 今天）
    暫以今天為交易日；週末與日曆已知的休市日不會被當成新交易日。
    """
    today = today or datetime.date.today()
    t = today.isoformat()
    try:
        rows = db_safe.query("SELECT MAX(date) FROM trading_calendar WHERE date <= ?", (t,), path)
        last = rows[0][0] if rows else None
    except Exception:
        last = None
    if last == t:
        return t
    if today.weekday() < 5 and (last is None or last < t):
        return t
    return last or t


# ── 事件（後端 → 前端）────────────────────────────────────────────────
_events = collections.deque(maxlen=500)
_event_seq = 0
_event_lock = threading.Lock()
_listeners = []


def subscribe(fn):
    _listeners.append(fn)


def _emit(evt):
    global _event_seq
    with _event_lock:
        _event_seq += 1
        evt = dict(evt, seq=_event_seq)
        _events.append(evt)
    for fn in list(_listeners):
        try:
            fn(evt)
        except Exception as e:
            print(f"[Snapshot] 事件推送失敗：{e}")
    return evt


def events_since(seq):
    with _event_lock:
        return {'seq': _event_seq, 'events': [e for e in _events if e['seq'] > int(seq or 0)]}


# ── 讀取 ──────────────────────────────────────────────────────────────
_COLS = ('symbol', 'trading_date', 'generated_at', 'source', 'grade', 'score', 'verdict_json',
         'result_json', 'version', 'mode', 'history_at', 'wl_at')


def _row(symbol, path=None):
    rows = db_safe.query(f"SELECT {', '.join(_COLS)} FROM analysis_snapshot WHERE symbol = ?",
                         (str(symbol),), path)
    return dict(zip(_COLS, rows[0])) if rows else None


def _legacy_refs(symbol, path=None):
    """(analysis_history 最新時間, watchlist.last_analyzed 或 None＝不在自選)"""
    h = db_safe.query("SELECT MAX(analysis_date) FROM analysis_history WHERE symbol = ?", (symbol,), path)
    w = db_safe.query("SELECT last_analyzed FROM watchlist WHERE symbol = ?", (symbol,), path)
    return (h[0][0] if h else None) or '', ((w[0][0] or '') if w else None)


def _stale_reason(row, refs):
    hist, wl = refs
    if hist and hist > (row.get('history_at') or ''):
        return STALE_LEGACY
    if wl and wl > (row.get('wl_at') or row.get('generated_at') or ''):
        return STALE_LEGACY
    return None


def stamp(generated_at, source, today=None):
    """畫面上一律顯示產生時間與來源：今日顯示「14:30 · 題材掃描」，其他日期「12/16 14:30 · …」。"""
    if not generated_at:
        return ''
    today = today or datetime.date.today().isoformat()
    t = generated_at[11:16]
    when = t if generated_at[:10] == today else f"{generated_at[5:7]}/{generated_at[8:10]} {t}"
    return f"{when} · {SOURCES.get(source, source or '')}"


def _decorate(row, path=None, with_result=False, trading_date=None):
    trading_date = trading_date or current_trading_date(path=path)
    refs = _legacy_refs(row['symbol'], path)
    reason = _stale_reason(row, refs)
    verdict = json.loads(row['verdict_json'] or '{}')
    out = {
        'symbol': row['symbol'], 'version': row['version'], 'generated_at': row['generated_at'],
        'source': row['source'], 'source_label': SOURCES.get(row['source'], row['source']),
        'trading_date': row['trading_date'], 'is_today': row['trading_date'] == trading_date,
        'stale': bool(reason), 'stale_reason': reason, 'mode': row['mode'],
        'grade': row['grade'], 'score': row['score'], 'verdict': verdict,
        'stamp': stamp(row['generated_at'], row['source']),
    }
    extra = verdict.pop('_snapshot', None) or {}
    out['summary'] = extra.get('summary') or {}
    out['r_track'] = extra.get('r_track')
    out['chip_line'] = extra.get('chip_line')
    out['valid_today'] = out['is_today'] and not out['stale']
    if with_result:
        out['result'] = json.loads(row['result_json'] or '{}')
    return out


def get_snapshot(symbol, with_result=False, path=None):
    """最新快照（無則 None），附 is_today／stale／valid_today 判斷。"""
    row = _row(str(symbol), path)
    return _decorate(row, path, with_result) if row else None


def versions(symbols=None, path=None):
    """{symbol: version}（前端比對用，輕量）。"""
    if symbols:
        q = ','.join('?' * len(symbols))
        rows = db_safe.query(f"SELECT symbol, version FROM analysis_snapshot WHERE symbol IN ({q})",
                             tuple(str(s) for s in symbols), path)
    else:
        rows = db_safe.query("SELECT symbol, version FROM analysis_snapshot", (), path)
    return {r[0]: r[1] for r in rows}


def get_many(symbols, path=None):
    """{symbol: 快照（不含 result）}；沒有快照的不在結果裡。"""
    symbols = [str(s) for s in symbols or []]
    if not symbols:
        return {}
    td = current_trading_date(path=path)
    out = {}
    for i in range(0, len(symbols), 400):
        chunk = symbols[i:i + 400]
        q = ','.join('?' * len(chunk))
        rows = db_safe.query(f"SELECT {', '.join(_COLS[:6])}, verdict_json, '' AS r, version, mode, "
                             f"history_at, wl_at FROM analysis_snapshot WHERE symbol IN ({q})",
                             tuple(chunk), path)
        hist = dict(db_safe.query(f"SELECT symbol, MAX(analysis_date) FROM analysis_history "
                                  f"WHERE symbol IN ({q}) GROUP BY symbol", tuple(chunk), path))
        wl = dict(db_safe.query(f"SELECT symbol, last_analyzed FROM watchlist WHERE symbol IN ({q})",
                                tuple(chunk), path))
        for r in rows:
            row = dict(zip(_COLS, r))
            refs = (hist.get(row['symbol']) or '', (wl.get(row['symbol']) or '') if row['symbol'] in wl else None)
            reason = _stale_reason(row, refs)
            verdict = json.loads(row['verdict_json'] or '{}')
            extra = verdict.pop('_snapshot', None) or {}
            snap = {
                'symbol': row['symbol'], 'version': row['version'], 'generated_at': row['generated_at'],
                'source': row['source'], 'source_label': SOURCES.get(row['source'], row['source']),
                'trading_date': row['trading_date'], 'is_today': row['trading_date'] == td,
                'stale': bool(reason), 'stale_reason': reason, 'mode': row['mode'],
                'grade': row['grade'], 'score': row['score'],
                'stamp': stamp(row['generated_at'], row['source']),
                'summary': extra.get('summary') or {}, 'r_track_signal': (extra.get('r_track') or {}).get('r_signal'),
                'verdict_brief': {k: verdict.get(k) for k in ('grade', 'grade_label', 'overall_text', 'score')},
            }
            snap['valid_today'] = snap['is_today'] and not snap['stale']
            out[row['symbol']] = snap
    return out


# ── 寫入 ──────────────────────────────────────────────────────────────
class _Flight:
    def __init__(self):
        self.event = threading.Event()
        self.result = None
        self.error = None


_flights = {}
_flights_lock = threading.Lock()
_runs = collections.Counter()          # 測試用：每檔實際執行分析的次數


def _summary(result, rec_str, r_track):
    dm = result.get('decision_matrix') or {}
    tr = result.get('trend') if isinstance(result.get('trend'), dict) else {}
    bs = result.get('bias') if isinstance(result.get('bias'), dict) else {}
    rs = result.get('relative_strength') or {}
    vp = result.get('volume_price') or {}
    tech = result.get('technical') or {}
    return {
        'recommendation': rec_str,
        'quant_score': dm.get('score', 50), 'trend_status': tr.get('primary_trend', '盤整'),
        'bias_20': bs.get('bias_20', 0), 'r_signal': (r_track or {}).get('r_signal'),
        'ret_60d': tech.get('ret_60d'), 'rs_score': rs.get('rs_score'), 'rs_5d': rs.get('rs_5d'),
        'vol_ratio': vp.get('vol_ratio'), 'current_price': result.get('current_price'),
        'price_change_pct': result.get('price_change_pct'), 'name': result.get('name'),
        # 題材雷達顯示用：均值回歸模組的 20 日乖離（舊介面寫回 watchlist 的 bias_20 取自不存在的
        # result['bias']，恆為 0；為維持舊介面寫回行為一致，上面的 bias_20 保持原樣，另存這個欄位）
        'bias_20_mr': mr_bias(result),
    }


def mr_bias(result):
    mr = (result or {}).get('mean_reversion') or {}
    if not isinstance(mr, dict) or not mr.get('available'):
        return None
    return (mr.get('bias_analysis') or {}).get('bias_20')


def _store(symbol, result, verdict, source, mode, rec_str, r_track, chip_line, path=None):
    td = current_trading_date(path=path)
    hist, wl = _legacy_refs(symbol, path)
    keep = {k: result.get(k) for k in RESULT_KEYS if k in result}
    keep['mode'] = mode
    v = dict(verdict)
    v['_snapshot'] = {'summary': _summary(result, rec_str, r_track), 'r_track': r_track, 'chip_line': chip_line}
    now = _now()
    db_safe.run_write([(
        """INSERT INTO analysis_snapshot (symbol, trading_date, generated_at, source, grade, score,
                verdict_json, result_json, version, mode, history_at, wl_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
           ON CONFLICT(symbol) DO UPDATE SET trading_date=excluded.trading_date,
                generated_at=excluded.generated_at, source=excluded.source, grade=excluded.grade,
                score=excluded.score, verdict_json=excluded.verdict_json, result_json=excluded.result_json,
                version=analysis_snapshot.version + 1, mode=excluded.mode,
                history_at=excluded.history_at, wl_at=excluded.wl_at""",
        (symbol, td, now, source, verdict.get('grade'), verdict.get('score'),
         json.dumps(to_jsonable(v), ensure_ascii=False), json.dumps(to_jsonable(keep), ensure_ascii=False),
         mode, hist, wl))], path)


def touch_legacy_refs(symbols, path=None):
    """新介面自己批次寫回 watchlist（例如 RS 排名）後，更新比對基準，避免把自己的寫入當成舊介面。"""
    steps = []
    for s in symbols or []:
        hist, wl = _legacy_refs(str(s), path)
        steps.append(("UPDATE analysis_snapshot SET history_at = ?, wl_at = ? WHERE symbol = ?", (hist, wl, str(s))))
    if steps:
        db_safe.run_write(steps, path)


def ensure_snapshot(symbol, force=False, source='manual', mode=None, notify=True, path=None,
                    _analyze=None, require_full=False):
    """有今日有效快照且 force=False → 直接回傳；否則用與自選清單相同的分析流程重跑並寫入。

    mode：'scan' 或 'full'（預設依 source：題材掃描／自選／個股檢視＝scan，完整報告／手動＝full）。
    force=False 時，既有的今日快照若是 scan 模式、而呼叫端要 full，也視為有效（評級口徑相同）。
    require_full=True：今日快照必須是完整版才算有效（完整報告頁自動把快速版升級成完整版）。
    _analyze：測試注入用，簽名同 _default_analyze。
    """
    symbol = str(symbol).strip()
    if source not in SOURCES or source == 'legacy':
        raise ValueError(f"未知的快照來源：{source}")
    mode = 'full' if require_full else (mode or DEFAULT_MODE.get(source, 'scan'))

    def usable(cur):
        return bool(cur and cur['valid_today'] and (not require_full or cur.get('mode') == 'full'))
    if not force:
        cur = get_snapshot(symbol, path=path)
        if usable(cur):
            return cur
    with _flights_lock:
        fl = _flights.get(symbol)
        owner = fl is None
        if owner:
            fl = _flights[symbol] = _Flight()
    if not owner:
        fl.event.wait()
        if fl.error:
            raise fl.error
        if not usable(fl.result) and require_full and not force:
            # 等到的是別人跑的快速版 → 再升級一次（此時已無進行中的工作）
            return ensure_snapshot(symbol, False, source, mode, notify, path, _analyze, require_full)
        return fl.result
    try:
        if not force:      # 取得鎖之後再檢查一次（前一個執行剛寫完）
            cur = get_snapshot(symbol, path=path)
            if usable(cur):
                fl.result = cur
                return cur
        _runs[symbol] += 1
        (_analyze or _default_analyze)(symbol, source, mode, path)
        snap = get_snapshot(symbol, path=path)
        fl.result = snap
        if notify:
            _emit({'type': 'snapshot_updated', 'symbol': symbol, 'version': snap['version'],
                   'generated_at': snap['generated_at'], 'source': source, 'stamp': snap['stamp']})
        return snap
    except BaseException as e:
        fl.error = e
        raise
    finally:
        fl.event.set()
        with _flights_lock:
            _flights.pop(symbol, None)


def _default_analyze(symbol, source, mode, path=None):
    from webui import analysis as A
    result = A.run(symbol, mode)
    r_track = A.r_signal(result)
    verdict = A.build_verdict(result)
    wb = A.write_back(symbol, result, mode, r_track)
    for e in wb['errors']:
        print(f"[Snapshot] {symbol} {e}")
    _store(symbol, result, verdict, source, mode, wb['recommendation'], to_jsonable(r_track),
           A.chip_line(verdict), path)


# ── AI 判讀對應的快照版本 ───────────────────────────────────────────────
def record_ai_version(interp_id, symbol, version, path=None):
    db_safe.run_write([("INSERT OR REPLACE INTO ai_interp_snapshot (interp_id, symbol, snapshot_version, created_at) "
                        "VALUES (?, ?, ?, ?)", (int(interp_id), str(symbol), version, _now()))], path)


def ai_versions(symbol, path=None):
    rows = db_safe.query("SELECT interp_id, snapshot_version FROM ai_interp_snapshot WHERE symbol = ?",
                         (str(symbol),), path)
    return {r[0]: r[1] for r in rows}


# ── 自選清單列的摘要（分數、評級、R、建議）──────────────────────────────
def watchlist_summaries(rows_by_symbol, path=None):
    """自選清單每列的報告摘要一律從這裡取。

    rows_by_symbol：{symbol: 舊介面 watchlist 欄位分類後的 dict（webui.watchlist._classify）}。
    有有效快照（不比舊介面舊）→ 用快照；沒有快照或舊介面較新 → 用 watchlist 表（舊介面寫的），
    並標示來源「舊介面」與過期旗標。回傳 {symbol: {'recommendation', 'quant_score', 'r_signal',
    'snapshot': {...}|None, 'stale': bool, 'stamp': str}}。
    """
    snaps = get_many(list(rows_by_symbol), path)
    td = current_trading_date(path=path)
    out = {}
    for sym, legacy in rows_by_symbol.items():
        s = snaps.get(sym)
        if s and not s['stale']:
            sm = s['summary']
            out[sym] = {'from': 'snapshot', 'recommendation': sm.get('recommendation'),
                        'quant_score': sm.get('quant_score'), 'r_signal': sm.get('r_signal') or '',
                        'stale': False, 'stamp': s['stamp'], 'version': s['version'],
                        'generated_at': s['generated_at'], 'is_today': s['is_today'], 'source': s['source']}
        else:
            la = legacy.get('last_analyzed') or ''
            out[sym] = {'from': 'legacy', 'recommendation': None, 'quant_score': None, 'r_signal': None,
                        'stale': bool(s and s['stale']),
                        'stamp': stamp(la, 'legacy') if la else '',
                        'version': s['version'] if s else None, 'generated_at': la,
                        'is_today': bool(la) and la[:10] >= td, 'source': 'legacy'}
    return out
