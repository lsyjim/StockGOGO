"""逐日評級時間序列（as_of 當日只用當日以前的資料），並快取到磁碟。

防前視：直接 import signal_backtest.build_asof_result（hist 逐日切片、籌碼 as_of、
大盤 regime 切片、assert hist_asof.index.max() <= as_of），不另寫一套。
評級 = ThreeLayerEngine.analyze(result)['scenario']（與正式系統同一個函式）。

快取：backtest_results/v2_grade_cache/<symbol>.json，以「評分相關程式檔的指紋」作版本；
改出場規則不需要重算評級。指紋變了（改了評分程式或 config）才會整檔失效。
"""

from __future__ import annotations

import hashlib
import json
import os
import threading

from backtest_v2.data import date_key

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(ROOT, 'backtest_results', 'v2_grade_cache')
WARMUP = 60                     # 同 signal_backtest.run_symbol：前 60 根不出評級
_FP_FILES = ('decision_engine.py', 'analyzers.py', 'advanced_analyzers.py', 'signal_backtest.py',
             'main.py', 'r_track.py', 'config.py', 'chip_data_manager.py')
_locks = {}
_locks_guard = threading.Lock()


def fingerprint():
    h = hashlib.sha1(b'v2-grades-1')
    for f in _FP_FILES:
        p = os.path.join(ROOT, f)
        try:
            st = os.stat(p)
            h.update(f'{f}:{st.st_size}:{int(st.st_mtime)}'.encode())
        except OSError:
            h.update(f'{f}:missing'.encode())
    for k in ('BP11_THEME', 'R_TRACK'):
        h.update(f'{k}={os.environ.get(k, "")}'.encode())
    return h.hexdigest()[:16]


def _lock(symbol):
    with _locks_guard:
        return _locks.setdefault(symbol, threading.Lock())


def _cache_path(symbol):
    return os.path.join(CACHE_DIR, f'{symbol}.json')


def _load(symbol, fp):
    try:
        with open(_cache_path(symbol), encoding='utf-8') as f:
            d = json.load(f)
        return d['rows'] if d.get('fp') == fp else {}
    except (OSError, ValueError, KeyError):
        return {}


def _save(symbol, fp, rows):
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = _cache_path(symbol) + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({'fp': fp, 'symbol': symbol, 'rows': rows}, f, ensure_ascii=False)
    os.replace(tmp, _cache_path(symbol))


def _f(x, nd=3):
    try:
        v = float(x)
        return None if v != v else round(v, nd)
    except (TypeError, ValueError):
        return None


def grade_row(symbol, fh, i, idx, chip_mgr, QA, trading_days):
    """第 i 根（as_of＝該日收盤）的評級紀錄。只讀 fh.iloc[:i+1] 與 as_of 以前的大盤／籌碼。"""
    import signal_backtest as sb
    from decision_engine import ThreeLayerEngine
    from r_track import evaluate_r_track

    as_of_ts = fh.index[i]
    as_of_date = as_of_ts.date()
    as_of_str = as_of_date.isoformat()
    hist_asof = fh.iloc[:i + 1]
    idx_asof = idx[idx.index.date <= as_of_date] if idx is not None else None
    result = sb.build_asof_result(symbol, hist_asof, idx_asof, chip_mgr, None,
                                  as_of_str, as_of_date, QA)
    decision = ThreeLayerEngine.analyze(result)
    if not decision.get('available'):
        return None
    tl = decision.get('three_layer') or {}
    tim = tl.get('timing') or {}
    triggers = tim.get('triggers', []) if isinstance(tim, dict) else []
    sell = ThreeLayerEngine.check_sell_signal(result)
    actionable = [s for s in (sell.get('all') or []) if s.get('severity') in ('urgent', 'warning')]
    chip = result.get('chip_flow') or {}
    tech = result.get('technical') or {}
    wave = result.get('wave_analysis') or {}
    pat = result.get('pattern_analysis') or {}
    try:
        r = evaluate_r_track(result, as_of_str, trading_days)
    except Exception:
        r = {}
    return {
        'grade': decision.get('scenario', ''),
        'action': decision.get('action_code', ''),
        'score': _f(decision.get('score'), 1),
        'dir': _f((tl.get('direction') or {}).get('score'), 1),
        'pos': _f((tl.get('position') or {}).get('score'), 1),
        'timing': tim.get('grade') if isinstance(tim, dict) else None,
        'triggers': '｜'.join(triggers),
        'gate': sb._gate_attribution(decision),
        'sell': bool(sell.get('triggered')),
        'sell_urgent': any(s.get('severity') == 'urgent' for s in actionable),
        'sell_reasons': [s.get('reason', '') for s in actionable],
        'rs': _f((result.get('relative_strength') or {}).get('rs_score'), 1),
        'trust_net': _f(chip.get('trust_net'), 0) if chip.get('available') else None,
        'chip_ok': bool(chip.get('available')) and chip.get('data_reliable') is not False,
        'r_signal': r.get('r_signal'),
        'breakdown': bool((wave.get('breakdown_signal') or {}).get('detected')) if wave.get('available') else False,
        'head_top': bool(pat.get('detected') and pat.get('pattern_type') == 'top'
                         and 'CONFIRMED' in str(pat.get('status', ''))),
        'head_name': pat.get('pattern_name') if pat.get('pattern_type') == 'top' else None,
        'macd_div': tech.get('macd_divergence'),
        'atr': _f(tech.get('atr14') or tech.get('atr')),
        'regime': (result.get('market_regime') or {}).get('trend_direction'),
    }


def grade_series(symbol, fh, idx, chip_mgr, start=None, end=None, force=False,
                 progress=None, check=None):
    """回傳 {date_str: row}，涵蓋 [start, end] 內所有可評級的交易日（快取命中的不重算）。

    progress(done, total)、check()（取消時丟例外）給背景工作用。
    """
    from signal_backtest import _lazy_main
    QA, _ = _lazy_main()
    fp = fingerprint()
    n = len(fh)
    trading_days = [date_key(d) for d in fh.index]
    want = [i for i in range(WARMUP, n)
            if (start is None or trading_days[i] >= start) and (end is None or trading_days[i] <= end)]
    with _lock(symbol):
        rows = {} if force else _load(symbol, fp)
        todo = [i for i in want if trading_days[i] not in rows]
        try:
            _compute(symbol, fh, idx, chip_mgr, QA, trading_days, todo, rows, fp, progress, check)
        finally:
            if todo:
                _save(symbol, fp, rows)            # 取消時也保留已算好的部分
    return {d: rows[d] for d in (trading_days[i] for i in want) if d in rows}


def _compute(symbol, fh, idx, chip_mgr, QA, trading_days, todo, rows, fp, progress, check):
        for k, i in enumerate(todo):
            if check:
                check()
            try:
                row = grade_row(symbol, fh, i, idx, chip_mgr, QA, trading_days)
            except AssertionError:
                raise                                   # 前視自查失敗：一定要讓它爆出來
            except Exception as e:                      # 同 run_symbol：單日失敗就跳過
                row = {'grade': '', 'error': str(e)[:200]}
            if row is not None:
                rows[trading_days[i]] = row
            if progress and (k % 10 == 0 or k == len(todo) - 1):
                progress(k + 1, len(todo))
            if k and k % 200 == 0:
                _save(symbol, fp, rows)
