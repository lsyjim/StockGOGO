"""資料層：價格（一次抓全期）、大盤指數、籌碼（只讀 DB；補資料一律經 finmind_budget）。

不逐日打 API；回測期間所有 as_of 切片都從這裡一次抓回的資料切出來。
"""

from __future__ import annotations

import pandas as pd

from config import QuantConfig as _QC


def clean_ohlc(df):
    """去重、排序、剔除收盤 ≤0／缺值的列；開高低缺值或 ≤0 以收盤補，並校正高低點。

    Yahoo 日線最後一天常回傳全空（None）的佔位列，畫圖或回測都會壞掉 → 一律剔除。
    """
    if df is None or len(df) == 0:
        return df
    df = df[~df.index.duplicated(keep='last')].sort_index()
    df = df[pd.to_numeric(df['Close'], errors='coerce') > 0].copy()
    for c in ('Open', 'High', 'Low'):
        v = pd.to_numeric(df[c], errors='coerce')
        df[c] = v.where(v > 0, df['Close'])
    df['High'] = df[['Open', 'High', 'Low', 'Close']].max(axis=1)
    df['Low'] = df[['Open', 'High', 'Low', 'Close']].min(axis=1)
    df['Volume'] = pd.to_numeric(df['Volume'], errors='coerce').fillna(0).clip(lower=0)
    return df


def date_key(ts):
    return ts.strftime('%Y-%m-%d')


def load_history(symbol):
    """全期日線（QuantConfig.HISTORY_START_DATE 起），同 signal_backtest 的抓法。"""
    from signal_backtest import _lazy_main
    _, DSM = _lazy_main()
    h = DSM.get_history(str(symbol), '台股', start_date=_QC.HISTORY_START_DATE)
    if h is None or h.empty:
        return None
    return clean_ohlc(h.dropna(subset=['Close']))


def load_index():
    from signal_backtest import _lazy_main
    QA, _ = _lazy_main()
    try:
        idx = QA._get_index_history_cached(_QC.MARKET_INDEX_TW, period='max')
    except Exception:
        return None
    return clean_ohlc(idx) if idx is not None else None


def chip_manager():
    from chip_data_manager import get_chip_manager
    return get_chip_manager()


def budget_state():
    """FinMind 額度狀態（只讀）。"""
    import finmind_budget as fb
    return {'cooling': fb.is_cooling(), 'cooldown_sec': fb.cooldown_remaining()}


def ensure_chips(symbols, trading_days, log=print):
    """回測窗口的籌碼回補。冷卻中／額度不足 → 不發請求，回傳警告（只用 DB 既有資料）。

    chip_data_manager.backfill 內部每個請求都先過 finmind_budget.before_request()，
    額度用完會自動改走官方備援或跳過，不會硬打 API。
    """
    warnings = []
    st = budget_state()
    if st['cooling']:
        warnings.append(f"FinMind 額度冷卻中（約 {st['cooldown_sec'] // 60} 分鐘），本次不補籌碼，只用資料庫既有資料")
        return warnings
    cm = chip_manager()
    for s in symbols:
        try:
            cm.backfill(str(s), trading_days=int(trading_days))
        except Exception as e:
            log(f"[backtest_v2] {s} 籌碼回補略過：{e}")
        if budget_state()['cooling']:
            warnings.append('FinMind 額度用完，已停止回補；之後的股票只用資料庫既有籌碼資料')
            break
    return warnings
