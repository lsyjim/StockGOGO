"""分析橋接：只呼叫既有模組，不重算任何分數／評級／訊號。

main.py 只在背景執行緒「延遲 import」（與 auto_trader.py、signal_recall.py 相同做法）：
已實測 import main 不建立 Tk 視窗、不開執行緒、不連線、不登入富邦。
取用的都是 main.py 的模組層級函式／類別：
  QuickAnalyzer.analyze_stock、_compose_recommendation、_scan_vs_report_note、
  persist_r_signal、YFinanceRateLimiter、StockAnalysisApp._verdict_from_text（staticmethod，不建視窗）。

兩種分析模式，各自對應舊介面同名行為（寫回 DB 的呼叫序列照抄舊介面）：
  mode='scan' ↔ StockAnalysisApp.refresh_all_watchlist_analysis（scan_mode=True，批次熱路徑）
  mode='full' ↔ StockAnalysisApp.show_analysis_report（完整版：含基本面、風險、策略）
兩者的評級／分數／訊號口徑相同（同價格窗、同引擎、同 build_verdict），差別只在 scan 模式
跳過「不進評級」的基本面、風險指標與策略回測（用中性預設）。

**報告資料一律存進共用快照**（webui/snapshot_service.py），本模組不保留任何報告快取。
"""

import datetime
import threading

from webui import db_path, db_safe
from webui.serialize import to_jsonable

MODES = ('scan', 'full')


def _main():
    import main          # 延遲 import：只在背景執行緒第一次需要分析時載入
    return main


def warmup():
    """啟動後在背景預先載入 main.py 與分析模組，第一次分析不必多等。"""
    try:
        m = _main()
        db = get_db()
        # 與舊介面啟動時相同的冪等遷移（只 ADD COLUMN r_signal，已存在則略過）
        db_safe.with_retry(m.migrate_watchlist_r_signal, db.db_name)
    except Exception as e:
        print(f"[WebUI] 預先載入分析模組失敗：{e}")


def _today():
    return datetime.date.today().isoformat()


def check_circuit(m=None):
    m = m or _main()
    lim = m.YFinanceRateLimiter
    if lim.is_circuit_breaker_active():
        raise RuntimeError(f"Yahoo Finance API 目前被鎖定，請等待 {lim.get_circuit_breaker_remaining()} 秒後再試")


def _trading_days():
    try:
        from chip_data_manager import get_chip_manager
        return sorted(get_chip_manager(db_path()).get_trading_days_desc(limit=400))
    except Exception:
        return []


def build_verdict(result):
    from report_formatter import build_verdict as _bv
    try:
        return _bv(result)
    except Exception as e:
        print(f"[WebUI] build_verdict 失敗：{e}")
        return {'grade': 'X', 'grade_label': '無法產生', 'overall_text': '', 'score': None,
                'scores': {}, 'score_notes': {}, 'term_advice': {}, 'adjustments': [], 'plan': {},
                'volume_profile': {}, 'chip_detail': [], 'chip_summary': {}, 'evidence': {},
                'warnings': ['分析資料不足']}


def chip_line(verdict):
    from report_formatter import chip_strength_line
    try:
        return chip_strength_line(verdict)
    except Exception:
        return None


# ── 批次前置（與舊介面 refresh_all_watchlist_analysis 相同的三個步驟）──────────
def prefetch(symbols, job=None, db=None):
    """批次預抓價格 → 補齊籌碼（chip daily_update，受 finmind_budget 管制）→ 題材強度預熱。

    之後各檔 scan 模式分析只讀快取與 DB，不再逐檔打籌碼 API。回傳 {'chip_note': 說明或 None}。
    """
    m = _main()
    db = db or get_db()
    tw = [str(s) for s in symbols]
    note = None
    if job:
        job.update(f"批次預抓價格…（{len(tw)} 檔）")
    try:
        if tw:
            m.DataSourceManager.prefetch_histories(tw, '台股')
            m.DataSourceManager.prefetch_realtime(tw, '台股')
    except Exception as e:
        print(f'[B2] 批次預抓略過: {e}')
    if job:
        job.check()
        job.update("補齊籌碼資料…")
    try:
        import finmind_budget
        if tw:
            from chip_data_manager import get_chip_manager
            cm = get_chip_manager(db.db_name)
            if not cm.get_latest_trading_day():
                db_safe.with_retry(cm.sync_calendar)
            if finmind_budget.is_cooling():
                note = (f"FinMind 額度冷卻中（剩 {finmind_budget.cooldown_remaining()} 秒），"
                        "籌碼改走官方備援，可能有缺日")
            filled = db_safe.with_retry(cm.daily_update, tw, holes=5)
            print(f'[籌碼] 掃描前 daily_update 補齊 {filled} 筆')
    except db_safe.DbBusyError as e:
        note = f'籌碼補齊略過（資料庫忙碌）：{e}'
        print(f'[籌碼] {note}')
    except Exception as e:
        note = f'籌碼補齊略過：{e}'
        print(f'[籌碼] {note}')
    try:
        m.QuickAnalyzer._get_theme_strength()
    except Exception as e:
        print(f'[Theme] 掃描前預熱略過: {e}')
    return {'chip_note': note}


# ── 單檔分析（只算，不寫）────────────────────────────────────────────────
def run(symbol, mode='scan', market='台股'):
    """回傳 QuickAnalyzer.analyze_stock 的 result（失敗 raise）。"""
    symbol = str(symbol).strip()
    mode = mode if mode in MODES else 'scan'
    m = _main()
    check_circuit(m)
    if mode == 'full':
        result = m.QuickAnalyzer.analyze_stock(symbol, market, None)
    else:
        result = m.QuickAnalyzer.analyze_stock(symbol, market, scan_mode=True)
    if not result:
        if m.YFinanceRateLimiter.is_circuit_breaker_active():
            raise RuntimeError(f"Yahoo Finance API 已被暫時鎖定，請等待 "
                               f"{m.YFinanceRateLimiter.get_circuit_breaker_remaining()} 秒後再試")
        raise ValueError(f"{symbol} 分析失敗，請確認股票代碼是否正確")
    result['symbol'] = symbol
    return result


def recommendation_str(result):
    """watchlist recommendation 欄位字串（main._compose_recommendation，與舊介面同口徑）。"""
    m = _main()
    rec = result.get('recommendation')
    if isinstance(rec, dict):
        st = rec.get('short_term', {})
        return m._compose_recommendation(
            rec.get('overall', '待分析'), rec.get('scenario_name', ''),
            st.get('action', '') if isinstance(st, dict) else '', rec.get('action_timing', ''), result)
    return str(rec)


def r_signal(result):
    try:
        from r_track import evaluate_r_track
        return evaluate_r_track(result, _today(), _trading_days())
    except Exception as e:
        print(f"[R軌] {result.get('symbol')} 評估略過: {e}")
        return None


def write_back(symbol, result, mode, r_track=None, db=None):
    """把分析結果寫回舊介面的資料表（舊介面看到的也是最新結果）。

    - full：同 show_analysis_report（analysis_history + recommendation + quant 摘要）。
    - scan：同 refresh_all_watchlist_analysis（recommendation + quant 摘要 + r_signal），
            另依題材雷達規格加寫一筆 analysis_history。
    watchlist 的 UPDATE 對不在自選清單的股票不會有任何作用（只限自選股）。
    回傳 {'recommendation': str, 'errors': [str]}。
    """
    m = _main()
    db = db or get_db()
    errors = []
    rec_str = recommendation_str(result)
    try:
        row = db_safe.query("SELECT recommendation FROM watchlist WHERE symbol = ?", (symbol,))
        note = m._scan_vs_report_note(row[0][0] if row else '', result) if mode == 'full' else ''
        if note:
            result['scan_compare_note'] = note
    except Exception as e:
        print(f"[一致性] Scan 快照比對略過: {e}")
    tech = result.get('technical') or {}
    fund = result.get('fundamental') or {}
    db_safe.with_retry(db.save_analysis, symbol, tech.get('signal', ''), fund.get('signal', ''), rec_str, result)
    db_safe.with_retry(db.update_recommendation, symbol, rec_str)
    try:
        dm = result.get('decision_matrix') or {}
        tr = result.get('trend') if isinstance(result.get('trend'), dict) else {}
        bs = result.get('bias') if isinstance(result.get('bias'), dict) else {}
        db_safe.with_retry(db.update_quant_data, symbol, quant_score=dm.get('score', 50),
                           trend_status=tr.get('primary_trend', '盤整'), bias_20=bs.get('bias_20', 0))
    except db_safe.DbBusyError:
        raise
    except Exception as e:
        errors.append(f"quant 摘要同步略過：{e}")
    if mode == 'scan':
        try:
            db_safe.with_retry(m.persist_r_signal, db.db_name, symbol, (r_track or {}).get('r_signal'))
        except db_safe.DbBusyError:
            raise
        except Exception as e:
            errors.append(f"r_signal 寫入略過：{e}")
    return {'recommendation': rec_str, 'errors': errors}


def payload(snapshot):
    """快照 → 前端報告資料（完整報告頁、總覽評級卡、個股彈窗共用）。"""
    result = snapshot.get('result') or {}
    verdict = snapshot.get('verdict') or {}
    tech = result.get('technical', {}) or {}
    out = {
        'symbol': snapshot.get('symbol'),
        'name': result.get('name'),
        'current_price': result.get('current_price'),
        'prev_close': result.get('prev_close'),
        'price_change': result.get('price_change'),
        'price_change_pct': result.get('price_change_pct'),
        'price_source': result.get('price_source'),
        'data_time': result.get('data_time'),
        'analysis_basis': result.get('analysis_basis'),
        'scan_compare_note': result.get('scan_compare_note'),
        'theme_info': result.get('theme_info'),
        'atr14': tech.get('atr14') or tech.get('atr'),
        # 相容舊前端欄位：full＝完整報告；scan＝快速分析（不含基本面、風險、策略）
        'kind': 'report' if snapshot.get('mode') == 'full' else 'quick',
        'analyzed_at': snapshot.get('generated_at'),
        'verdict': verdict,
        'chip_line': snapshot.get('chip_line'),
        'r_track': snapshot.get('r_track'),
        'snapshot': {k: snapshot.get(k) for k in (
            'version', 'generated_at', 'source', 'source_label', 'trading_date', 'is_today',
            'stale', 'stale_reason', 'mode', 'grade', 'score', 'stamp')},
    }
    # 非交易日或開盤前分析時，分析端的「昨收」會等於最後一根收盤（漲跌恆為 0）。
    # 這不是真的平盤：只在顯示層清成空值（畫面顯示 — 或改用 K 線的前一日收盤），分析結果不動。
    if out['price_change'] == 0 and out['current_price'] == out['prev_close']:
        day, made = str(verdict.get('data_date') or '')[:10], str(out['analyzed_at'] or '')[:10]
        if day and made and day < made:
            out['prev_close'] = out['price_change'] = out['price_change_pct'] = None
    return to_jsonable(out)


# ── 批次掃描（同 refresh_all_watchlist_analysis，結果寫進共用快照）──────────────
def scan_watchlist(job, symbols=None, db=None):
    """symbols=None → 全清單（含橫斷面 RS 排名）；指定 symbols → 只重算這些（不更新 RS 排名，
    因為橫斷面排名需要全清單同批結果）。每檔都經 snapshot_service.ensure_snapshot(force=True)。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    from webui import snapshot_service as S
    check_circuit()
    db = db or get_db()
    stocks = db_safe.with_retry(db.get_all_stocks)
    if symbols is not None:
        want = {str(s) for s in symbols}
        stocks = [s for s in stocks if s[0] in want]
    total = len(stocks)
    if not total:
        return {'total': 0, 'ok': 0, 'errors': []}
    full = symbols is None
    tw = [s[0] for s in stocks if (s[2] if len(s) > 2 else '台股') == '台股']

    job.update(f"刷新中：0/{total} 批次預抓價格…", 0.02)
    pre = prefetch(tw, job=None, db=db)
    job.check()
    job.update(f"刷新中：0/{total} 補齊籌碼資料…", 0.05)

    def _one(sd):
        symbol = sd[0]
        try:
            snap = S.ensure_snapshot(symbol, force=True, source='watchlist', mode='scan', notify=True)
            return {'symbol': symbol, 'ok': True, 'ret_60d': (snap.get('summary') or {}).get('ret_60d')}
        except Exception as e:
            return {'symbol': symbol, 'ok': False, 'error': str(e)}

    done, ok, errors, scan_results = 0, 0, [], []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(_one, sd) for sd in stocks]
        for fut in as_completed(futs):
            if job.cancelled:
                for f in futs:
                    f.cancel()
                break
            r = fut.result()
            done += 1
            job.update(f"刷新中：{done}/{total} ({r['symbol']})", 0.08 + 0.88 * done / total)
            if not r['ok']:
                errors.append(f"{r['symbol']}: {r['error']}")
                continue
            ok += 1
            scan_results.append(r)
    if full and not job.cancelled:
        job.update(f"刷新中：{done}/{total} 計算 RS 排名…", 0.97)
        try:
            from trend_scanner import compute_cross_sectional_rs_rank
            for sym, rk in compute_cross_sectional_rs_rank(scan_results).items():
                if rk is not None:
                    db_safe.with_retry(db.update_quant_data, sym, rs_rank_60d=rk)
            # RS 排名寫回會更新 last_analyzed：同步快照的舊介面比對基準，避免誤判「舊介面較新」
            S.touch_legacy_refs([r['symbol'] for r in scan_results])
        except Exception as e:
            print(f"[自選股刷新] 橫斷面RS排名略過: {e}")
    return {'total': total, 'ok': ok, 'errors': errors[:50], 'cancelled': job.cancelled,
            'rs_rank_updated': bool(full and not job.cancelled), 'chip_note': pre.get('chip_note')}


# ── 共用 DB 物件 ──────────────────────────────────────────────────────
_db = None
_db_lock = threading.Lock()


def get_db():
    """舊介面同一個 WatchlistDatabase 類別（相同資料庫檔）。初始化時的 CREATE IF NOT EXISTS 帶重試。"""
    global _db
    with _db_lock:
        if _db is None:
            from database import WatchlistDatabase
            _db = db_safe.with_retry(WatchlistDatabase)
        return _db
