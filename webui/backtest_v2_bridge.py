"""回測 v2 的 WebUI 進入點（背景工作）：策略回測／訊號統計／組合回測。

計算全部在 backtest_v2 套件；這裡只負責：解析設定、找股票清單、載資料、回報進度與取消、整理成前端格式。
"""

from __future__ import annotations

import datetime
import statistics

from webui import db_safe
from webui.serialize import to_jsonable

ENTRY = {'A': ('A',), 'AB': ('A', 'B')}
DEFAULT_RULES = ['fixed', 'tiered', 'chandelier', 'time_stop']
MAX_SYMBOLS = 200


def options():
    from backtest_v2 import exit_rules as XR
    from backtest_v2.costs import CostModel
    from backtest_v2.metrics import MIN_TRADES
    from config import QuantConfig as QC
    from webui import themes
    today = datetime.date.today()
    return to_jsonable({
        'rules': [{'key': k, 'label': v, 'params': XR.DEFAULT_PARAMS.get(k, {})} for k, v in XR.RULES.items()],
        'default_rules': DEFAULT_RULES,
        'warnings': [{'key': k, 'label': v} for k, v in XR.WARNINGS.items()],
        'confirms': [{'key': k, 'label': v} for k, v in XR.CONFIRMS.items()],
        'cost': CostModel().to_dict(), 'risk_free_tw': QC.RISK_FREE_RATE_TW,
        'min_trades': MIN_TRADES, 'history_start': QC.HISTORY_START_DATE,
        'default_start': (today - datetime.timedelta(days=730)).isoformat(),
        'default_end': today.isoformat(),
        'themes': [{'id': t['id'], 'name': t['name'], 'count': t['count']} for t in themes.list_themes()],
        'watchlist_count': len(_watchlist()),
    })


# ── 設定解析 ────────────────────────────────────────────────────────────
def _date(s, name):
    s = str(s or '').strip().replace('/', '-')
    try:
        return datetime.date.fromisoformat(s).isoformat()
    except ValueError:
        raise ValueError(f'{name}格式錯誤（請用 YYYY/MM/DD）')


def _watchlist():
    return [r[0] for r in db_safe.query(
        "SELECT symbol FROM watchlist WHERE COALESCE(market,'台股') = '台股' ORDER BY sort_order, id")]


def _symbols(cfg):
    from webui import themes
    target = cfg.get('target') or 'single'
    if target == 'single':
        s = str(cfg.get('symbol') or '').strip().split(' ')[0]
        if not s:
            raise ValueError('請輸入股票代號')
        return [s], s
    if target == 'watchlist':
        syms = _watchlist()
        label = f'自選清單 {len(syms)} 檔'
    elif target == 'theme_all':
        syms = themes.all_symbols()
        label = f'題材雷達全部成分股 {len(syms)} 檔'
    elif target == 'theme':
        t = themes.get_theme(cfg.get('theme_id'))
        syms = t['symbols']
        label = f"題材「{t['name']}」{len(syms)} 檔"
    else:
        raise ValueError('未知的回測標的')
    if not syms:
        raise ValueError('清單裡沒有股票')
    if len(syms) > MAX_SYMBOLS:
        raise ValueError(f'股票太多（{len(syms)} 檔），單次最多 {MAX_SYMBOLS} 檔')
    return syms, label


def _cost(cfg):
    from backtest_v2.costs import CostModel
    disc = float(cfg.get('discount') if cfg.get('discount') not in (None, '') else 1.0)
    slip = float(cfg.get('slippage') if cfg.get('slippage') not in (None, '') else 0.1)
    if not 0 < disc <= 1:
        raise ValueError('手續費折扣應在 0～1 之間（如 0.28）')
    if not 0 <= slip <= 3:
        raise ValueError('滑價應在 0～3% 之間')
    return CostModel.from_ui(disc, slip)


def _rules(cfg):
    from backtest_v2 import exit_rules as XR
    out = []
    for r in cfg.get('rules') or [{'key': k} for k in DEFAULT_RULES]:
        k = r.get('key') if isinstance(r, dict) else r
        if k not in XR.RULES:
            raise ValueError(f'未知的出場規則：{k}')
        p = {**XR.DEFAULT_PARAMS.get(k, {}), **((r.get('params') or {}) if isinstance(r, dict) else {})}
        if k == 'tiered':
            p['warnings'] = cfg.get('warnings') or None
            p['confirms'] = cfg.get('confirms') or None
        out.append((k, p))
    if not out:
        raise ValueError('請至少勾選一個出場規則')
    return out


# ── 資料準備（價格→籌碼→評級；評級有快取）─────────────────────────────
def _prepare(job, symbols, start, end, force=False, p0=0.0, p1=0.85):
    from backtest_v2 import data as D, grades as G, exit_rules as XR
    job.update('載入大盤指數…', p0)
    idx = D.load_index()
    cm = D.chip_manager()
    out, warns, skipped = {}, [], []
    span = (p1 - p0) / max(1, len(symbols))
    for k, sym in enumerate(symbols):
        job.check()
        base = p0 + span * k
        job.update(f'{sym} 價格資料（{k + 1}/{len(symbols)}）', base)
        try:
            df = D.load_history(sym)
        except Exception as e:
            df = None
            warns.append(f'{sym} 價格抓取失敗：{e}')
        if df is None or len(df) < 80:
            skipped.append(sym)
            continue
        days = sum(1 for x in df.index if D.date_key(x) >= start) + 30
        warns += D.ensure_chips([sym], days, log=print)
        def prog(done, total, _sym=sym, _b=base):
            job.update(f'{_sym} 逐日評級 {done}/{total}（已算過的日子讀快取）', _b + span * 0.9 * done / max(total, 1))
        g = G.grade_series(sym, df, idx, cm, start=start, end=end, force=force, progress=prog, check=job.check)
        out[sym] = {'df': df, 'grades': g, 'ind': XR.indicators(df)}
    if not out:
        raise ValueError('沒有任何股票有足夠的價格資料（至少 80 個交易日）')
    if len(symbols) > 1:
        warns.insert(0, '選股偏誤：用「現在」的清單回測過去，清單裡多半是已經漲過、後來才被加入的股票，報酬會偏高，不能當成未來的預期')
    miss = sum(1 for v in out.values() for r in v['grades'].values() if not r.get('chip_ok'))
    total = sum(len(v['grades']) for v in out.values())
    if total and miss / total > 0.02:
        warns.append(f'籌碼缺漏：{miss / total * 100:.0f}% 的評級日沒有當時的法人資料，那些日子的評級只看價量')
    cool = [w for w in warns if '冷卻中' in w]              # 冷卻訊息每檔都會重複（只差分鐘數）→ 留一則
    warns = [w for w in warns if w not in cool[1:]]
    return out, list(dict.fromkeys(warns)), skipped


def _candles(df, start, end):
    from backtest_v2.data import date_key
    out = []
    for ts, r in df.iterrows():
        d = date_key(ts)
        if start <= d <= end:
            out.append({'time': d, 'open': round(float(r['Open']), 4), 'high': round(float(r['High']), 4),
                        'low': round(float(r['Low']), 4), 'close': round(float(r['Close']), 4)})
    return out


def _avg_curves(curves):
    """多檔等權（每檔一個等額子帳戶）→ 平均淨值。子帳戶不同步開始時，未開始前以 1 計。"""
    times = sorted({p['time'] for c in curves for p in c})
    idx = [{p['time']: p['value'] for p in c} for c in curves]
    last = [1.0] * len(curves)
    out = []
    for t in times:
        for k, m in enumerate(idx):
            if t in m:
                last[k] = m[t]
        out.append({'time': t, 'value': statistics.mean(last)})
    return out


def _pack_curve(points, scale=1.0):
    return [{'time': p['time'], 'value': round(p['value'] * scale, 6)} for p in points]


# ── 1. 策略回測 ─────────────────────────────────────────────────────────
def run_strategy(job, cfg):
    from backtest_v2 import engine as E, metrics as M, exit_rules as XR
    start, end = _date(cfg.get('start'), '開始日期'), _date(cfg.get('end'), '結束日期')
    if start >= end:
        raise ValueError('開始日期必須早於結束日期')
    entry = ENTRY.get(cfg.get('entry') or 'A')
    if not entry:
        raise ValueError('未知的進場規則')
    cost, rules = _cost(cfg), _rules(cfg)
    symbols, label = _symbols(cfg)
    split = float(cfg.get('split') or 0.7)
    data, warns, skipped = _prepare(job, symbols, start, end, bool(cfg.get('force')))
    job.update('模擬交易…', 0.88)
    all_dates = sorted({d for v in data.values() for d in v['grades']})
    cut = M.split_date(all_dates, split) if 0 < split < 1 else None
    results = []
    for key, params in rules:
        job.check()
        trades, curves, bh_curves, markers, deferred = [], [], [], {}, {'buy': 0, 'sell': 0}
        for sym, d in data.items():
            try:
                r = E.simulate(sym, d['df'], d['grades'], entry, key, params, cost, start, end, ind=d['ind'])
            except ValueError:
                continue
            trades += r['trades']
            curves.append(r['equity'])
            bh_curves.append(r['buy_hold'])
            markers[sym] = r['markers']
            for k2 in deferred:
                deferred[k2] += r['deferred'][k2]
        eq = curves[0] if len(curves) == 1 else _avg_curves(curves)
        bh = bh_curves[0] if len(bh_curves) == 1 else _avg_curves(bh_curves)
        ins, oos = M.split_trades(trades, cut) if cut else (trades, [])
        trades.sort(key=lambda t: (t['entry_date'], t['symbol']))
        results.append({
            'key': key, 'label': XR.rule_label(key, params), 'params': params,
            'stats': M.trade_stats(trades), 'stats_is': M.trade_stats(ins), 'stats_oos': M.trade_stats(oos),
            'equity_stats': M.equity_stats(eq), 'bh_stats': M.equity_stats(bh, base=1.0),
            'equity': _pack_curve(eq), 'drawdown': M.drawdown(eq), 'buy_hold': _pack_curve(bh),
            'trades': [{k3: v for k3, v in t.items() if k3 not in ('buy_cash', 'pnl')} for t in trades],
            'markers': markers, 'deferred': deferred,
        })
    best = _best(results)
    grade_dist = {}
    for d in data.values():
        for row in d['grades'].values():
            grade_dist[row.get('grade') or '—'] = grade_dist.get(row.get('grade') or '—', 0) + 1
    show = list(data)[:60]
    job.update('完成', 1.0)
    return to_jsonable({
        'mode': 'strategy', 'label': label, 'symbols': list(data), 'skipped': skipped, 'start': start, 'end': end,
        'entry': cfg.get('entry') or 'A', 'cost': cost.to_dict(), 'split': split, 'cut': cut,
        'results': results, 'best': best, 'warnings': warns, 'grade_dist': grade_dist,
        'candles': {s: _candles(data[s]['df'], start, end) for s in show},
    })


def _best(results):
    """「最佳」＝樣本足夠（≥ MIN_TRADES 筆）的規則裡每筆期望值最高者；全部不足時不標。"""
    ok = [r for r in results if r['stats']['n'] and not r['stats']['low_sample']]
    return max(ok, key=lambda r: r['stats']['expectancy'])['key'] if ok else None


def _concentration(results):
    """獲利是否集中在少數幾筆：前 3 大獲利佔總損益超過一半就提醒。"""
    out = []
    for r in results:
        pnl = sorted((t.get('pnl') or 0 for t in r['trades']), reverse=True)
        tot, top = sum(pnl), sum(pnl[:3])
        if tot > 0 and len(pnl) > 3 and top / tot > 0.5:
            out.append(f"{r['label']}：前 3 大獲利佔總損益 {top / tot * 100:.0f}%")
        still = sum(1 for t in r['trades'] if t.get('reason') == '回測結束平倉')
        if pnl and still / len(pnl) > 0.2:
            out.append(f"{r['label']}：{len(pnl)} 筆中有 {still} 筆到期末仍未出場，報酬是以期末收盤估算")
    return out


# ── 2. 訊號統計 ─────────────────────────────────────────────────────────
def run_signals(job, cfg):
    from backtest_v2 import signal_stats as S
    from signal_backtest import get_cost_rate
    start, end = _date(cfg.get('start'), '開始日期'), _date(cfg.get('end'), '結束日期')
    holds = sorted({int(x) for x in (cfg.get('holds') or [5, 10, 20])})
    if not holds or min(holds) < 1 or max(holds) > 120:
        raise ValueError('持有天數應在 1～120 日')
    disc = float(cfg.get('discount') or 1.0)
    cost_pct = get_cost_rate(disc) * 100
    symbols, label = _symbols(cfg)
    data, warns, skipped = _prepare(job, symbols, start, end, bool(cfg.get('force')), 0.0, 0.95)
    smp = []
    for sym, d in data.items():
        smp += S.samples(sym, d['df'], d['grades'], holds, cost_pct, start, end)
    out = S.summarize(smp, holds)
    job.update('完成', 1.0)
    return to_jsonable({'mode': 'signals', 'label': label, 'symbols': list(data), 'skipped': skipped,
                        'start': start, 'end': end, 'holds': holds, 'cost_pct': round(cost_pct, 4),
                        'discount': disc, 'warnings': warns, **out})


# ── 3. 組合回測 ─────────────────────────────────────────────────────────
def run_portfolio(job, cfg):
    from backtest_v2 import portfolio as P, metrics as M, exit_rules as XR, data as D, engine as E
    start, end = _date(cfg.get('start'), '開始日期'), _date(cfg.get('end'), '結束日期')
    if start >= end:
        raise ValueError('開始日期必須早於結束日期')
    entry = ENTRY.get(cfg.get('entry') or 'A')
    cost, rules = _cost(cfg), _rules(cfg)
    capital = float(str(cfg.get('capital') or 1_000_000).replace(',', ''))
    if capital <= 0:
        raise ValueError('初始資金必須大於 0')
    cfg = {**cfg, 'target': cfg.get('target') if cfg.get('target') != 'single' else 'watchlist'}
    symbols, label = _symbols(cfg)
    data, warns, skipped = _prepare(job, symbols, start, end, bool(cfg.get('force')), 0.0, 0.8)
    results = []
    for k, (key, params) in enumerate(rules):
        job.update(f'組合模擬：{XR.rule_label(key, params)}', 0.82 + 0.15 * k / len(rules))
        r = P.run(data, entry, key, params, cost, start, end, capital, check=job.check)
        results.append({'key': key, 'label': XR.rule_label(key, params), 'stats': M.trade_stats(r['trades']),
                        'equity_stats': M.equity_stats(r['equity']), 'equity': _pack_curve(r['equity']),
                        'drawdown': M.drawdown(r['equity']), 'engine_stats': r['stats'],
                        'trades': [{k3: v for k3, v in t.items() if k3 != 'buy_cash'} for t in r['trades']]})
    bench_key = cfg.get('benchmark') or '0050'
    bench = []
    try:
        if bench_key == 'TAIEX':
            idx = D.load_index()
            pts = [(D.date_key(t), float(c)) for t, c in idx['Close'].items() if start <= D.date_key(t) <= end]
            bench = [{'time': t, 'value': capital * c / pts[0][1]} for t, c in pts] if pts else []
        else:
            df = D.load_history('0050')
            r = E.simulate('0050', df, {}, (), 'fixed', {'n': 10 ** 6}, cost, start, end)
            bench = _pack_curve(r['buy_hold'], capital)
    except Exception as e:
        warns.append(f'基準 {bench_key} 載入失敗：{e}')
    warns += _concentration(results)
    job.update('完成', 1.0)
    return to_jsonable({'mode': 'portfolio', 'label': label, 'symbols': list(data), 'skipped': skipped,
                        'start': start, 'end': end, 'capital': capital, 'cost': cost.to_dict(),
                        'benchmark': bench_key, 'bench': bench, 'bench_stats': M.equity_stats(bench, base=capital),
                        'results': results, 'warnings': warns,
                        'best': _best(results)})
