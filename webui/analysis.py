"""分析橋接：只呼叫既有模組，不重算任何分數／評級／訊號。

main.py 只在背景執行緒「延遲 import」（與 auto_trader.py、signal_recall.py 相同做法）：
已實測 import main 不建立 Tk 視窗、不開執行緒、不連線、不登入富邦。
取用的都是 main.py 的模組層級函式／類別：
  QuickAnalyzer.analyze_stock、_compose_recommendation、_scan_vs_report_note、
  persist_r_signal、YFinanceRateLimiter、StockAnalysisApp._verdict_from_text（staticmethod，不建視窗）。

三條路徑各自對應舊介面同名行為：
  quick_analyze  ↔ StockAnalysisApp._refresh_band_async（選股時，scan_mode，唯讀不寫 DB）
  full_report    ↔ StockAnalysisApp.show_analysis_report（完整分析 + 寫回 DB）
  scan_watchlist ↔ StockAnalysisApp.refresh_all_watchlist_analysis（批次 scan_mode + 寫回）
寫回 DB 的「呼叫序列」照抄舊介面（在 tkinter 類別內，無法直接呼叫），已列入
docs/webui_pending_pages.md 的「建議抽出」清單。
"""

import datetime
import threading

from webui import db_path, db_safe
from webui.serialize import to_jsonable

_cache = {}          # symbol -> {'result': dict, 'verdict': dict, 'kind': str, 'at': str}
_cache_lock = threading.Lock()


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


def cached(symbol):
    with _cache_lock:
        return _cache.get(str(symbol))


def _put_cache(symbol, result, verdict, kind):
    with _cache_lock:
        prev = _cache.get(symbol)
        # 完整報告的結果比 scan_mode 完整，不被選股時的快速分析覆蓋
        if prev and prev['kind'] == 'report' and kind == 'quick' and prev['at'][:10] == _today():
            return
        _cache[symbol] = {'result': result, 'verdict': verdict, 'kind': kind,
                          'at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}


def _today():
    return datetime.date.today().isoformat()


def _check_circuit(m):
    lim = m.YFinanceRateLimiter
    if lim.is_circuit_breaker_active():
        raise RuntimeError(f"Yahoo Finance API 目前被鎖定，請等待 {lim.get_circuit_breaker_remaining()} 秒後再試")


def _trading_days():
    try:
        from chip_data_manager import get_chip_manager
        return sorted(get_chip_manager(db_path()).get_trading_days_desc(limit=400))
    except Exception:
        return []


def _payload(result, verdict, kind, extra=None):
    from report_formatter import chip_strength_line
    try:
        chip_line = chip_strength_line(verdict)
    except Exception:
        chip_line = None
    tech = result.get('technical', {}) or {}
    out = {
        'kind': kind,
        'symbol': result.get('symbol'),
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
        'verdict': verdict,
        'chip_line': chip_line,
        'analyzed_at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
    }
    if extra:
        out.update(extra)
    return to_jsonable(out)


def _build_verdict(result):
    from report_formatter import build_verdict
    return build_verdict(result)


# ── 選股快速分析（唯讀）────────────────────────────────────────────────
def quick_analyze(job, symbol, market='台股'):
    symbol = str(symbol).strip()
    job.update(f"分析 {symbol}（快速模式）…")
    m = _main()
    _check_circuit(m)
    res = m.QuickAnalyzer.analyze_stock(symbol, market, scan_mode=True)
    job.check()
    if not res:
        raise ValueError(f"{symbol} 分析失敗，請確認代碼是否正確")
    res['symbol'] = symbol
    verdict = _build_verdict(res)
    r_track = None
    try:
        from r_track import evaluate_r_track
        r_track = evaluate_r_track(res, _today(), _trading_days())
    except Exception as e:
        print(f"[WebUI] {symbol} R 軌略過：{e}")
    _put_cache(symbol, res, verdict, 'quick')
    return _payload(res, verdict, 'quick', {'r_track': to_jsonable(r_track)})


# ── 完整報告（寫回 DB，同 show_analysis_report）──────────────────────────
def full_report(job, symbol, market='台股', db=None):
    symbol = str(symbol).strip()
    m = _main()
    _check_circuit(m)
    job.update(f"完整分析 {symbol}…（含基本面、風險、策略，約 10–40 秒）")
    result = m.QuickAnalyzer.analyze_stock(symbol, market, None)
    job.check()
    if not result:
        if m.YFinanceRateLimiter.is_circuit_breaker_active():
            raise RuntimeError(f"Yahoo Finance API 已被暫時鎖定，請等待 "
                               f"{m.YFinanceRateLimiter.get_circuit_breaker_remaining()} 秒後再試")
        raise ValueError(f"分析失敗，請確認股票代碼是否正確（{symbol}）")
    result['symbol'] = symbol
    job.update("寫回資料庫…")
    saved_error = None
    try:
        _write_back_report(m, symbol, result, db)
    except db_safe.DbBusyError as e:
        saved_error = str(e)
    except Exception as e:
        saved_error = f"儲存分析結果錯誤：{e}"
        print(f"[WebUI] {saved_error}")
    job.update("產生報告…")
    try:
        verdict = _build_verdict(result)
    except Exception as e:
        print(f"[WebUI] build_verdict 失敗：{e}")
        verdict = {'grade': 'X', 'grade_label': '無法產生', 'overall_text': '', 'score': None,
                   'scores': {}, 'score_notes': {}, 'term_advice': {}, 'adjustments': [], 'plan': {},
                   'volume_profile': {}, 'chip_detail': [], 'chip_summary': {}, 'evidence': {},
                   'warnings': ['分析資料不足']}
    _put_cache(symbol, result, verdict, 'report')
    return _payload(result, verdict, 'report', {'save_error': saved_error})


def _write_back_report(m, symbol, result, db):
    """與 StockAnalysisApp.show_analysis_report 相同的寫回步驟（同欄位、同口徑）。"""
    db = db or get_db()
    rec = result['recommendation']
    if isinstance(rec, dict):
        short_term = rec.get('short_term', {})
        recommendation_str = m._compose_recommendation(
            rec.get('overall', '待分析'), rec.get('scenario_name', ''),
            short_term.get('action', '') if isinstance(short_term, dict) else '',
            rec.get('action_timing', ''), result)
    else:
        recommendation_str = str(rec)
    try:
        row = db_safe.query("SELECT recommendation FROM watchlist WHERE symbol = ?", (symbol,))
        note = m._scan_vs_report_note(row[0][0] if row else '', result)
        if note:
            result['scan_compare_note'] = note
    except Exception as e:
        print(f"[一致性] Scan 快照比對略過: {e}")
    db_safe.with_retry(db.save_analysis, symbol, result['technical']['signal'],
                       result['fundamental']['signal'], recommendation_str, result)
    db_safe.with_retry(db.update_recommendation, symbol, recommendation_str)
    try:
        dm = result.get('decision_matrix') or {}
        tr = result.get('trend') if isinstance(result.get('trend'), dict) else {}
        bs = result.get('bias') if isinstance(result.get('bias'), dict) else {}
        db_safe.with_retry(db.update_quant_data, symbol, quant_score=dm.get('score', 50),
                           trend_status=tr.get('primary_trend', '盤整'), bias_20=bs.get('bias_20', 0))
    except db_safe.DbBusyError:
        raise
    except Exception as e:
        print(f"[一致性] quant_score 同步略過: {e}")


# ── 批次掃描（同 refresh_all_watchlist_analysis）──────────────────────────
def scan_watchlist(job, symbols=None, db=None):
    """symbols=None → 全清單（含橫斷面 RS 排名）；指定 symbols → 只重算這些（不更新 RS 排名，
    因為橫斷面排名需要全清單同批結果）。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    m = _main()
    _check_circuit(m)
    db = db or get_db()
    stocks = db_safe.with_retry(db.get_all_stocks)
    if symbols is not None:
        want = {str(s) for s in symbols}
        stocks = [s for s in stocks if s[0] in want]
    total = len(stocks)
    if not total:
        return {'total': 0, 'ok': 0, 'errors': []}
    full = symbols is None
    as_of = _today()
    trading_days = _trading_days()
    tw = [s[0] for s in stocks if (s[2] if len(s) > 2 else '台股') == '台股']

    job.update(f"刷新中：0/{total} 批次預抓價格…", 0.02)
    try:
        if tw:
            m.DataSourceManager.prefetch_histories(tw, '台股')
            m.DataSourceManager.prefetch_realtime(tw, '台股')
    except Exception as e:
        print(f'[B2] 批次預抓略過: {e}')
    job.check()
    job.update(f"刷新中：0/{total} 補齊籌碼資料…", 0.05)
    try:
        if tw:
            from chip_data_manager import get_chip_manager
            cm = get_chip_manager(db.db_name)
            if not cm.get_latest_trading_day():
                db_safe.with_retry(cm.sync_calendar)
            filled = db_safe.with_retry(cm.daily_update, tw, holes=5)
            print(f'[籌碼] 掃描前 daily_update 補齊 {filled} 筆')
    except db_safe.DbBusyError as e:
        print(f'[籌碼] 掃描前 daily_update 略過（資料庫忙碌）: {e}')
    except Exception as e:
        print(f'[籌碼] 掃描前 daily_update 略過: {e}')
    try:
        m.QuickAnalyzer._get_theme_strength()
    except Exception as e:
        print(f'[Theme] 掃描前預熱略過: {e}')

    def _one(sd):
        symbol, market = sd[0], sd[2]
        try:
            result = m.QuickAnalyzer.analyze_stock(symbol, market, scan_mode=True)
            if not result:
                return {'symbol': symbol, 'ok': False, 'error': '無分析結果'}
            quant_score, trend_status, bias_20 = 0, "待分析", 0
            try:
                quant_score = result.get('decision_matrix', {}).get('score', 50)
                trend_status = (result.get('trend', {}).get('primary_trend', '盤整')
                                if isinstance(result.get('trend'), dict) else '待分析')
                bias_20 = result.get('bias', {}).get('bias_20', 0) if isinstance(result.get('bias'), dict) else 0
            except Exception as e:
                print(f"[自選股刷新] {symbol} 評分計算錯誤: {e}")
            rec = result['recommendation']
            if isinstance(rec, dict):
                st = rec.get('short_term', {})
                recommendation = m._compose_recommendation(
                    rec.get('overall', '待分析'), rec.get('scenario_name', ''),
                    st.get('action', '') if isinstance(st, dict) else '', rec.get('action_timing', ''), result)
                overall = rec.get('overall', '待分析')
            else:
                overall = recommendation = str(rec)
            r_signal = None
            try:
                from r_track import evaluate_r_track
                r_signal = evaluate_r_track(result, as_of, trading_days).get('r_signal')
            except Exception as e:
                print(f"[R軌] {symbol} 評估略過: {e}")
            return {'symbol': symbol, 'ok': True, 'overall': overall, 'recommendation': recommendation,
                    'quant_score': quant_score, 'trend_status': trend_status, 'bias_20': bias_20,
                    'r_signal': r_signal, 'ret_60d': (result.get('technical', {}) or {}).get('ret_60d')}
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
            try:
                db_safe.with_retry(db.update_recommendation, r['symbol'], r['recommendation'])
                db_safe.with_retry(db.update_quant_data, r['symbol'], quant_score=r['quant_score'],
                                   trend_status=r['trend_status'], bias_20=r['bias_20'])
                try:
                    db_safe.with_retry(m.persist_r_signal, db.db_name, r['symbol'], r.get('r_signal'))
                except db_safe.DbBusyError:
                    raise
                except Exception as e:
                    print(f"[R軌] {r['symbol']} r_signal 寫入略過: {e}")
                ok += 1
                scan_results.append(r)
            except db_safe.DbBusyError as e:
                errors.append(f"{r['symbol']}: {e}")
    if full and not job.cancelled:
        job.update(f"刷新中：{done}/{total} 計算 RS 排名…", 0.97)
        try:
            from trend_scanner import compute_cross_sectional_rs_rank
            for sym, rk in compute_cross_sectional_rs_rank(scan_results).items():
                if rk is not None:
                    db_safe.with_retry(db.update_quant_data, sym, rs_rank_60d=rk)
        except Exception as e:
            print(f"[自選股刷新] 橫斷面RS排名略過: {e}")
    return {'total': total, 'ok': ok, 'errors': errors[:50], 'cancelled': job.cancelled,
            'rs_rank_updated': bool(full and not job.cancelled)}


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
