"""組合回測：逐日真實資金曲線。

  - 每天收盤收集進場候選（評級在進場規則內、目前未持有），排序同 portfolio_backtest：
    A 優先 → 同級方向分（dir_score）高者優先 → 代號。
  - 部位大小直接呼叫 portfolio_engine.evaluate_new_position（ATR 風險預算、regime 總曝險上限、
    題材集中度、相關性集中度，取最嚴者）；不超過現金、不融資、已持有不加碼、不放空。
  - 隔日開盤成交、漲跌停順延、成本、出場規則全部與單檔模擬相同（共用 engine.Position、exit_rules）。
  - 基準：0050 買入持有（同樣成本）或加權指數（指數無法交易，不計成本）。
"""

from __future__ import annotations

import json
import math
import os

from backtest_v2 import exit_rules as XR
from backtest_v2.costs import CostModel
from backtest_v2.data import date_key
from backtest_v2.engine import Position, limit_down, limit_up

GRADE_RANK = {'A': 0, 'B': 1, 'C': 2}
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _theme_map():
    try:
        with open(os.path.join(ROOT, 'theme_map.json'), encoding='utf-8') as f:
            return json.load(f)                       # 只讀
    except (OSError, ValueError):
        return {}


def run(data, entry_grades=('A',), rule='fixed', params=None, cost=None, start=None, end=None,
        capital=1_000_000.0, check=None):
    """data：{symbol: {'df', 'grades', 'ind'}}。回傳 {'trades','equity','markers','stats'}。"""
    import portfolio_engine as PE
    from config import QuantConfig as QC

    cost = cost or CostModel()
    params = {**XR.DEFAULT_PARAMS.get(rule, {}), **(params or {})}
    theme_map = _theme_map()
    book = {}
    for sym, d in data.items():
        dates = [date_key(x) for x in d['df'].index]
        book[sym] = {'dates': dates, 'idx': {x: k for k, x in enumerate(dates)}, **d}
    cal = sorted({x for b in book.values() for x in b['dates']
                  if (not start or x >= start) and (not end or x <= end)})
    if len(cal) < 2:
        raise ValueError('回測區間內沒有足夠的交易日')
    cash = float(capital)
    positions, pending_buys, trades, equity, markers = {}, [], [], [], []
    stats = {'candidates': 0, 'rejected': 0, 'skip_cash': 0, 'deferred_buy': 0, 'deferred_sell': 0}
    last_close = {}

    def mark():
        return cash + sum(p.units * last_close.get(s, p.entry_px) for s, p in positions.items())

    for day_no, d in enumerate(cal):
        if check:
            check()
        # 開盤：先賣後買
        for sym, p in list(positions.items()):
            b = book[sym]
            i = b['idx'].get(d)
            if i is None or not p.pending or i <= p.entry_idx:
                continue
            O, C = b['ind']['open'], b['ind']['close']
            if limit_down(O[i], C[i - 1]):
                stats['deferred_sell'] += 1
                continue
            cash += p.sell(i, d, O[i], p.pending['frac'], p.pending['reason'], p.pending['kind'], cost)
            markers.append({'symbol': sym, 'time': d, 'kind': 'sell' if p.closed else 'reduce',
                            'price': round(float(O[i]), 4)})
            p.pending = None
            if p.closed:
                trades.append(p.record())
                del positions[sym]
        still = []
        for c in pending_buys:
            sym = c['symbol']
            b = book[sym]
            i = b['idx'].get(d)
            if sym in positions:
                continue
            if i is None:
                still.append(c)
                continue
            O, C = b['ind']['open'], b['ind']['close']
            if limit_up(O[i], C[i - 1]):
                stats['deferred_buy'] += 1
                still.append(c)
                continue
            equity_now = mark()
            atr = b['ind']['atr'][i - 1]
            atr = None if atr is None or math.isnan(atr) else float(atr)
            cur = [{'symbol': s, 'position_pct': p.units * last_close.get(s, p.entry_px) / equity_now}
                   for s, p in positions.items()] if equity_now > 0 else []
            regime = c.get('regime')

            def _hist(s, _d=d):
                bb = book.get(s)
                if not bb:
                    return None
                k = bb['idx'].get(_d)
                if k is None:
                    return None
                return list(bb['ind']['close'][max(0, k - QC.CORR_WINDOW_DAYS):k])

            out = PE.evaluate_new_position({'symbol': sym, 'grade': c['grade'], 'entry_price': float(O[i]), 'atr': atr},
                                           current_positions=cur, capital=equity_now, regime=regime,
                                           market_available=(regime in QC.GROSS_EXPOSURE_BY_REGIME),
                                           theme_map=theme_map, price_history_getter=_hist)
            if out['rejected']:
                stats['rejected'] += 1
                continue
            notional = min(out['final_pct'] * equity_now, cash)
            shares = math.floor(notional / cost.buy_cash(O[i], 1.0))
            if shares <= 0:
                stats['skip_cash'] += 1
                continue
            p = Position(sym, c['date'], c['grade'], i, d, O[i], shares, cost, b['grades'].get(c['date']), b['ind'])
            cash -= p.buy_cash
            positions[sym] = p
            markers.append({'symbol': sym, 'time': d, 'kind': 'buy', 'price': round(float(O[i]), 4)})
        pending_buys = still
        # 收盤：更新、評估出場、收集候選
        last_day = day_no == len(cal) - 1
        cands = []
        for sym, b in book.items():
            i = b['idx'].get(d)
            if i is None:
                continue
            last_close[sym] = float(b['ind']['close'][i])
            row = b['grades'].get(d)
            p = positions.get(sym)
            if p:
                p.mark_close(b['ind'], i, row)
                if not p.pending and not last_day:
                    sig = XR.evaluate(rule, params, b['ind'], i, p.state, row)
                    if sig:
                        p.pending = sig
                p.after_eval(row)
            elif not last_day and row and row.get('grade') in entry_grades \
                    and not any(c['symbol'] == sym for c in pending_buys):
                cands.append({'symbol': sym, 'date': d, 'grade': row['grade'], 'dir': row.get('dir') or 0,
                              'regime': row.get('regime')})
        cands.sort(key=lambda r: (GRADE_RANK.get(r['grade'], 9), -r['dir'], r['symbol']))
        stats['candidates'] += len(cands)
        pending_buys.extend(cands)
        equity.append({'time': d, 'value': mark()})
    for sym, p in list(positions.items()):              # 期末平倉
        b = book[sym]
        k = max(x for x in range(len(b['dates'])) if b['dates'][x] <= cal[-1])
        cash += p.sell(k, b['dates'][k], b['ind']['close'][k], 1.0, '回測結束平倉', 'exit', cost)
        trades.append(p.record())
    equity[-1]['value'] = cash
    return {'trades': trades, 'equity': equity, 'markers': markers, 'stats': stats}
