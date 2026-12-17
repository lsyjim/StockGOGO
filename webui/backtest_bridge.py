"""回測橋接：策略與指標以 backtesting.BacktestEngine 實際提供的為準（同舊介面 run_backtest）。

- 策略清單、滑價預設值與舊介面相同（趨勢／動能／通道／均值回歸，滑價 0.3%）。
- 8 項指標直接取 BacktestEngine 回傳值，不重算。
- 初始資金：引擎只回傳淨值倍數（從 1 起算），這裡乘上初始資金純為顯示。
- 買入持有曲線與回撤曲線：由同一份價格／引擎淨值曲線換算的顯示序列，
  終點分別等於引擎的 buy_hold_return、最低點等於引擎的 max_drawdown。
- 交易明細：現有引擎的四個策略只回傳彙總指標與淨值，不回傳逐筆交易 → 回傳 None，
  前端顯示說明，並列入待處理清單。
"""

import datetime

from webui.serialize import to_jsonable

STRATEGIES = ["趨勢策略", "動能策略", "通道策略", "均值回歸策略"]
DEFAULT_SLIPPAGE = 0.3


def _engine():
    from backtesting import BacktestEngine
    return {
        "趨勢策略": BacktestEngine.backtest_trend_strategy,
        "動能策略": BacktestEngine.backtest_momentum_strategy,
        "通道策略": BacktestEngine.backtest_channel_strategy,
        "均值回歸策略": BacktestEngine.backtest_mean_reversion_strategy,
    }


def options():
    return {'strategies': STRATEGIES, 'slippage': DEFAULT_SLIPPAGE,
            'trades_available': False, 'export_csv_available': False, 'portfolio_available': False}


def _history(symbol, start, end):
    import yfinance as yf
    end_excl = (datetime.date.fromisoformat(end) + datetime.timedelta(days=1)).isoformat()
    df = yf.Ticker(f"{symbol}.TW").history(start=start, end=end_excl)
    if df is None or df.empty:
        df = yf.Ticker(f"{symbol}.TWO").history(start=start, end=end_excl)
    return df


def _parse_date(s, name):
    s = (s or '').strip().replace('/', '-')
    try:
        return datetime.date.fromisoformat(s).isoformat()
    except ValueError:
        raise ValueError(f"{name}格式錯誤（請用 YYYY/MM/DD）")


def run(job, symbol, strategy, start, end, capital=1_000_000, slippage=DEFAULT_SLIPPAGE, history_fn=None):
    symbol = str(symbol or '').strip().split(' ')[0]
    if not symbol:
        raise ValueError("請輸入股票代號")
    fn = _engine().get(strategy)
    if fn is None:
        raise ValueError("該策略尚未實作")
    start, end = _parse_date(start, '開始日期'), _parse_date(end, '結束日期')
    if start >= end:
        raise ValueError("開始日期必須早於結束日期")
    try:
        slippage = float(slippage)
    except (TypeError, ValueError):
        slippage = DEFAULT_SLIPPAGE
    if slippage < 0 or slippage > 5:
        raise ValueError("滑價應在 0–5% 之間")
    try:
        capital = float(str(capital).replace(',', ''))
    except ValueError:
        raise ValueError("初始資金格式錯誤")
    if capital <= 0:
        raise ValueError("初始資金必須大於 0")

    job.update(f"下載 {symbol} 價格 {start} ~ {end}…", 0.1)
    df = (history_fn or _history)(symbol, start, end)
    if df is None or df.empty:
        raise ValueError(f"無法取得 {symbol} 的價格資料")
    job.check()
    job.update(f"執行{strategy}…", 0.5)
    res = fn(df, slippage_pct=slippage)
    if res is None:
        raise ValueError("回測失敗或資料不足")

    dates = res.get('equity_dates') or []
    eq = res.get('equity_curve') or []
    close = df['Close'].copy()
    if getattr(close.index, 'tz', None) is not None:
        close.index = close.index.tz_localize(None)
    close.index = [d.strftime('%Y-%m-%d') for d in close.index]
    base = close.get(dates[0]) if dates else None
    strat, bh, dd = [], [], []
    peak = None
    for d, v in zip(dates, eq):
        strat.append({'time': d, 'value': round(v * capital, 2)})
        peak = v if peak is None else max(peak, v)
        dd.append({'time': d, 'value': round((v / peak - 1) * 100, 3)})
        c = close.get(d)
        if base and c is not None:
            bh.append({'time': d, 'value': round(float(c) / float(base) * capital, 2)})
    metrics = {k: res.get(k) for k in ('total_return', 'annual_return', 'buy_hold_return', 'max_drawdown',
                                       'sharpe_ratio', 'sortino_ratio', 'win_rate', 'risk_free_rate',
                                       'calmar_ratio', 'total_trades')}
    return to_jsonable({
        'symbol': symbol, 'strategy': strategy, 'start': start, 'end': end, 'capital': capital,
        'slippage': slippage, 'metrics': metrics, 'equity': strat, 'buy_hold': bh, 'drawdown': dd,
        'final_equity': strat[-1]['value'] if strat else None,
        'trades': None,
        'trades_note': "現有回測引擎（BacktestEngine）的四個策略只回傳績效指標與淨值曲線，不提供逐筆交易紀錄。",
    })
