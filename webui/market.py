"""行情與圖表資料（K 線、指標、清單報價、大盤指數、法人明細）。

- K 線抓取方式與舊介面 StockAnalysisApp.plot_chart 相同（yfinance .TW → .TWO）。
- MA／KD／RSI／MACD 直接呼叫 analyzers 既有函式（calculate_sma / calculate_kd /
  calculate_rsi / calculate_macd），僅供圖表顯示，不參與任何評分。
- 清單報價用 DataSourceManager.prefetch_histories（與舊介面掃描前預抓同一個函式、
  同一個 2y 期間，避免批次快取被較短期間覆蓋而影響後續分析）。
"""

import datetime

from webui.serialize import to_jsonable

FETCH_PERIOD = {
    # (interval, range) -> yfinance period
    'D': {'3M': '2y', '6M': '2y', '1Y': '2y', '3Y': '5y'},
    'W': {'3M': '5y', '6M': '5y', '1Y': '5y', '3Y': '5y'},
    'M': {'3M': '10y', '6M': '10y', '1Y': '10y', '3Y': '10y'},
}
RANGE_DAYS = {'3M': 92, '6M': 183, '1Y': 366, '3Y': 1096}


def _yf_history(symbol, period):
    import yfinance as yf
    df = yf.Ticker(f"{symbol}.TW").history(period=period)
    if df is None or df.empty:
        df = yf.Ticker(f"{symbol}.TWO").history(period=period)
    return df


def stock_name(symbol):
    try:
        import twstock
        c = twstock.codes.get(str(symbol))
        return c.name if c else ''
    except Exception:
        return ''


def stock_industry(symbol):
    try:
        import twstock
        c = twstock.codes.get(str(symbol))
        return (c.group or c.type or '') if c else ''
    except Exception:
        return ''


def search_stocks(q, limit=12):
    """代號或名稱搜尋（twstock 代碼表，離線）。"""
    q = (q or '').strip()
    if not q:
        return []
    try:
        import twstock
    except ImportError:
        return []
    out = []
    ql = q.lower()
    for code, info in twstock.codes.items():
        if getattr(info, 'type', '') not in ('股票', 'ETF', 'ETN', '臺灣存託憑證(TDR)', '特別股'):
            continue
        name = getattr(info, 'name', '') or ''
        if code.startswith(q) or ql in name.lower():
            out.append({'symbol': code, 'name': name, 'market': getattr(info, 'market', ''),
                        'industry': getattr(info, 'group', '') or ''})
            if len(out) >= limit * 4:
                break
    out.sort(key=lambda r: (0 if r['symbol'] == q else 1 if r['symbol'].startswith(q) else 2, r['symbol']))
    return out[:limit]


def _resample(df, interval):
    if interval == 'D':
        return df
    rule = 'W-FRI' if interval == 'W' else 'ME'
    agg = {'Open': 'first', 'High': 'max', 'Low': 'min', 'Close': 'last', 'Volume': 'sum'}
    try:
        out = df.resample(rule).agg(agg)
    except ValueError:      # 舊版 pandas 不認得 'ME'
        out = df.resample('M').agg(agg)
    return out.dropna(subset=['Close'])


def clean_ohlc(df):
    """送進圖表前一律清洗：排序、去除重複日期（保留最後一筆）、去掉收盤無效（NaN／≤0）的列
    （例如 Yahoo 在當日尚無成交時附上的空白列），開高低無效時以收盤補，並修正高低價。"""
    import pandas as pd
    df = df[~df.index.duplicated(keep='last')].sort_index()
    df = df[pd.to_numeric(df['Close'], errors='coerce') > 0].copy()
    for c in ('Open', 'High', 'Low'):
        v = pd.to_numeric(df[c], errors='coerce')
        df[c] = v.where(v > 0, df['Close'])
    df['High'] = df[['Open', 'High', 'Low', 'Close']].max(axis=1)
    df['Low'] = df[['Open', 'High', 'Low', 'Close']].min(axis=1)
    df['Volume'] = pd.to_numeric(df['Volume'], errors='coerce').fillna(0).clip(lower=0)
    return df


def _series(idx, values, digits=4):
    pts = []
    for t, v in zip(idx, values):
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if fv != fv:
            continue
        pts.append({'time': t, 'value': round(fv, digits)})
    return pts


def get_chart(symbol, interval='D', rng='6M', history_fn=None):
    from analyzers import calculate_sma, calculate_kd, calculate_rsi, calculate_macd
    interval = interval if interval in FETCH_PERIOD else 'D'
    rng = rng if rng in RANGE_DAYS else '6M'
    df = (history_fn or _yf_history)(symbol, FETCH_PERIOD[interval][rng])
    if df is None or df.empty:
        raise ValueError(f"無法取得 {symbol} 的價格資料，請確認代碼是否正確")
    df = df[['Open', 'High', 'Low', 'Close', 'Volume']].copy()
    if getattr(df.index, 'tz', None) is not None:
        df.index = df.index.tz_localize(None)
    df = clean_ohlc(df)
    if df.empty:
        raise ValueError(f"{symbol} 的價格資料沒有有效的 K 線")
    day_prev = float(df['Close'].iloc[-2]) if len(df) > 1 else float(df['Close'].iloc[-1])   # 日線昨收（週／月線也用它算當日漲跌）
    df = _resample(df, interval)

    # 指標用完整抓取區間計算（暖機），最後才裁切顯示範圍
    ma5 = calculate_sma(df['Close'], 5)
    ma20 = calculate_sma(df['Close'], 20)
    k, d = calculate_kd(df, n=9)
    rsi = calculate_rsi(df['Close'], 14)
    dif, macd_sig, osc = calculate_macd(df['Close'])

    cutoff = df.index[-1] - datetime.timedelta(days=RANGE_DAYS[rng])
    mask = df.index >= cutoff
    if interval != 'D' and mask.sum() < 12:      # 週/月線短區間 → 至少留 12 根
        mask[-12:] = True
    view = df[mask]
    times = [t.strftime('%Y-%m-%d') for t in view.index]

    candles, volume = [], []
    for t, (_, r) in zip(times, view.iterrows()):
        up = r['Close'] >= r['Open']
        candles.append({'time': t, 'open': round(float(r['Open']), 4), 'high': round(float(r['High']), 4),
                        'low': round(float(r['Low']), 4), 'close': round(float(r['Close']), 4)})
        volume.append({'time': t, 'value': int(r['Volume'] // 1000) if r['Volume'] == r['Volume'] else 0,
                       'color': 'rgba(255,90,90,.45)' if up else 'rgba(47,224,160,.45)'})
    osc_v = osc[mask]
    hist = [{'time': t, 'value': round(float(v), 4),
             'color': 'rgba(255,90,90,.75)' if v >= 0 else 'rgba(47,224,160,.75)'}
            for t, v in zip(times, osc_v) if v == v]

    last = df.iloc[-1]
    return to_jsonable({
        'symbol': symbol, 'interval': interval, 'range': rng,
        'candles': candles, 'volume': volume,
        'ma5': _series(times, ma5[mask]), 'ma20': _series(times, ma20[mask]),
        'k': _series(times, k[mask], 2), 'd': _series(times, d[mask], 2),
        'rsi': _series(times, rsi[mask], 2),
        'dif': _series(times, dif[mask]), 'macd': _series(times, macd_sig[mask]), 'osc': hist,
        'last': {'close': float(last['Close']), 'prev_close': day_prev,
                 'date': df.index[-1].strftime('%Y-%m-%d'),
                 'k': _last(k), 'd': _last(d), 'rsi': _last(rsi),
                 'dif': _last(dif), 'macd': _last(macd_sig), 'osc': _last(osc)},
    })


def _last(s):
    try:
        v = float(s.dropna().iloc[-1])
        return round(v, 2)
    except Exception:
        return None


def get_index_quotes():
    """頂欄指數：同舊介面 _refresh_top_indices（yfinance 5d，收盤對前一日）。

    櫃買指數、全市場外資買賣超：現有模組沒有資料來源（yfinance 無 ^TWOII），
    前端顯示「—」並列入待處理清單。"""
    import yfinance as yf
    out = {}
    for key, sym in (('taiex', '^TWII'),):
        try:
            h = yf.Ticker(sym).history(period="5d")
            c = h['Close'].dropna()
            if len(c) >= 2:
                out[key] = {'price': float(c.iloc[-1]), 'pct': float((c.iloc[-1] / c.iloc[-2] - 1) * 100),
                            'change': float(c.iloc[-1] - c.iloc[-2]), 'date': c.index[-1].strftime('%Y-%m-%d')}
        except Exception as e:
            print(f"[WebUI] 指數 {sym} 讀取略過：{e}")
    return out


def get_watchlist_quotes(symbols, job=None):
    """清單報價（收盤、漲跌幅、20 日收盤序列）。"""
    from data_fetcher import DataSourceManager
    symbols = [str(s) for s in symbols or []]
    if job:
        job.update(f"預抓 {len(symbols)} 檔價格…", 0.05)
    try:
        DataSourceManager.prefetch_histories(symbols, '台股')     # 預設 2y，與舊介面掃描相同
    except Exception as e:
        print(f"[WebUI] 批次預抓略過：{e}")
    out = {}
    for i, s in enumerate(symbols):
        if job:
            job.check()
            job.update(f"讀取 {s}", 0.1 + 0.9 * i / max(1, len(symbols)))
        try:
            df = DataSourceManager.get_history(s, '台股', period='3mo')
            c = df['Close'].dropna() if df is not None and not df.empty else None
            if c is None or len(c) < 2:
                continue
            out[s] = {'close': float(c.iloc[-1]), 'pct': float((c.iloc[-1] / c.iloc[-2] - 1) * 100),
                      'spark': [round(float(x), 4) for x in c.iloc[-20:]],
                      'date': c.index[-1].strftime('%Y-%m-%d')}
        except Exception as e:
            print(f"[WebUI] {s} 報價略過：{e}")
    return out


def get_chip10(symbol, days=10):
    """近 N 日法人（與完整報告 06 區同源：chip_data_manager.get_daily_detail，只讀 DB）。"""
    from chip_data_manager import get_chip_manager
    from webui import db_path
    rows = get_chip_manager(db_path()).get_daily_detail(str(symbol), days=days)
    return to_jsonable(list(reversed(rows)))       # 舊 → 新，方便畫圖
