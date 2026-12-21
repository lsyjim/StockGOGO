"""單檔日線模擬。

規則：
  - 第 i 天收盤看評級／出場規則 → 第 i+1 天開盤成交（不用當天收盤價成交，避免偷看）。
  - 開盤即漲停（開盤價 ≥ 前收 × (1+LIMIT)）買不到、開盤即跌停賣不掉 → 順延到下一個交易日開盤。
    價格為還原權值後的日線，漲跌幅用「開盤 / 前收」比例判斷，門檻 9.5%（台股漲跌幅 10%，留 tick 誤差）。
  - 一檔同時只有一個部位，不加碼、不放空。
  - 成本：買進一次（手續費×折扣＋滑價），每次賣出只對賣掉的股數收（手續費×折扣＋證交稅＋滑價）。
  - 回測區間最後一天若仍持有：以最後一天收盤價（含賣出成本）平倉，出場原因「回測結束平倉」。
  - 買入持有對照：同一份價格資料、同樣成本，區間第一天開盤買、最後一天收盤賣。
"""

from __future__ import annotations

from backtest_v2 import exit_rules as XR
from backtest_v2.costs import CostModel
from backtest_v2.data import date_key

LIMIT = 0.095


def limit_up(open_px, prev_close):
    return prev_close > 0 and open_px / prev_close - 1 >= LIMIT


def limit_down(open_px, prev_close):
    return prev_close > 0 and open_px / prev_close - 1 <= -LIMIT


class Position:
    """一筆交易（一個部位，可分批賣出）。units 以「股」計（單檔模式可為小數，代表全額投入）。"""

    def __init__(self, symbol, signal_date, grade, i, date, open_px, units, cost, row, ind):
        self.symbol, self.signal_date, self.grade = symbol, signal_date, grade
        self.entry_idx, self.entry_date, self.entry_px = i, date, float(open_px)
        self.units0 = self.units = float(units)
        self.buy_cash = cost.buy_cash(open_px, units)
        self.sell_cash = 0.0
        self.legs = []
        self.high_close = 0.0                  # 持有期最高收盤（進場當天收盤起算）
        self.max_high, self.min_low = float(open_px), float(open_px)
        atr = ind['atr'][i - 1] if i > 0 else None       # 進場時已知的 ATR（前一日收盤）
        self.state = {'entry_idx': i, 'entry_px': float(open_px), 'entry_grade': grade,
                      'entry_atr': None if atr is None or atr != atr else float(atr),
                      'high_close': 0.0, 'rs_max': (row or {}).get('rs') or 0,
                      'reduced': False, 'prev_trust': (row or {}).get('trust_net')}
        self.pending = None

    def mark_close(self, ind, i, row):
        """第 i 天收盤後更新持有期統計（含當天）。"""
        self.high_close = max(self.high_close, float(ind['close'][i]))
        self.max_high = max(self.max_high, float(ind['high'][i]))
        self.min_low = min(self.min_low, float(ind['low'][i]))
        self.state['high_close'] = self.high_close
        rs = (row or {}).get('rs')
        if rs is not None:
            self.state['rs_max'] = max(self.state['rs_max'] or 0, rs)

    def after_eval(self, row):
        t = (row or {}).get('trust_net')
        if t is not None:
            self.state['prev_trust'] = t

    def sell(self, i, date, px, frac, reason, kind, cost):
        n = self.units if frac >= 0.999 or self.units * (1 - frac) < 1e-9 else self.units * frac
        n = min(n, self.units)
        self.units -= n
        cash = cost.sell_cash(px, n)
        self.sell_cash += cash
        self.max_high = max(self.max_high, float(px))       # 跳空出場時，成交價也算持有期的高低點
        self.min_low = min(self.min_low, float(px))
        self.legs.append({'date': date, 'idx': i, 'px': float(px), 'units': n, 'frac': n / self.units0,
                          'reason': reason, 'kind': 'exit' if self.units <= 1e-12 else kind})
        if kind == 'reduce':
            self.state['reduced'] = True
        return cash

    @property
    def closed(self):
        return self.units <= 1e-12

    def record(self):
        exit_units = sum(l['units'] for l in self.legs) or 1
        exit_px = sum(l['px'] * l['units'] for l in self.legs) / exit_units
        last = self.legs[-1]
        held = last['idx'] - self.entry_idx
        ret = (self.sell_cash / self.buy_cash - 1) * 100
        gross = (exit_px / self.entry_px - 1) * 100
        give = max(0.0, (self.high_close - exit_px) / self.entry_px * 100)
        return {
            'symbol': self.symbol, 'grade': self.grade, 'signal_date': self.signal_date,
            'entry_date': self.entry_date, 'entry_px': round(self.entry_px, 4),
            'exit_date': last['date'], 'exit_px': round(exit_px, 4),
            'reason': last['reason'], 'reduce_reason': next((l['reason'] for l in self.legs if l['kind'] == 'reduce'), None),
            'legs': [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in l.items() if k != 'idx'} for l in self.legs],
            'ret': round(ret, 4), 'gross': round(gross, 4), 'held': held,
            'mfe': round((self.max_high / self.entry_px - 1) * 100, 4),
            'mae': round((self.min_low / self.entry_px - 1) * 100, 4),
            'high_close': round(self.high_close, 4), 'giveback': round(give, 4),
            'pnl': self.sell_cash - self.buy_cash, 'buy_cash': self.buy_cash,
        }


def window(dates, start, end):
    s = next((k for k, d in enumerate(dates) if d >= start), None) if start else 0
    e = next((k for k in range(len(dates) - 1, -1, -1) if dates[k] <= end), None) if end else len(dates) - 1
    if s is None or e is None or e <= s:
        raise ValueError('回測區間內沒有足夠的交易日')
    return s, e


def simulate(symbol, df, grades, entry_grades=('A',), rule='fixed', params=None, cost=None,
             start=None, end=None, ind=None, capital=1.0):
    """回傳 {'trades', 'equity', 'markers', 'deferred', 'buy_hold'}。

    df：clean_ohlc 後的全期日線（含 warm-up）；grades：{date: row}（grades.grade_series）。
    """
    cost = cost or CostModel()
    params = {**XR.DEFAULT_PARAMS.get(rule, {}), **(params or {})}
    ind = ind or XR.indicators(df)
    dates = [date_key(d) for d in df.index]
    s, e = window(dates, start, end)
    O, C = ind['open'], ind['close']
    cash, pos, pending_buy = float(capital), None, None
    trades, equity, markers = [], [], []
    deferred = {'buy': 0, 'sell': 0}
    for i in range(s, e + 1):
        d = dates[i]
        row = grades.get(d)
        # ── 開盤：執行前一天收盤決定的委託 ──
        if pending_buy and i > 0:
            if limit_up(O[i], C[i - 1]):
                deferred['buy'] += 1
            else:
                units = cash / cost.buy_cash(O[i], 1.0)
                pos = Position(symbol, pending_buy['date'], pending_buy['grade'], i, d, O[i], units, cost,
                               grades.get(pending_buy['date']), ind)
                cash = 0.0
                markers.append({'time': d, 'kind': 'buy', 'price': round(float(O[i]), 4),
                                'text': f"買 {pending_buy['grade']}"})
                pending_buy = None
        if pos and pos.pending and i > pos.entry_idx:
            p = pos.pending
            if limit_down(O[i], C[i - 1]):
                deferred['sell'] += 1
            else:
                cash += pos.sell(i, d, O[i], p['frac'], p['reason'], p['kind'], cost)
                markers.append({'time': d, 'kind': 'reduce' if not pos.closed else 'sell',
                                'price': round(float(O[i]), 4), 'text': '減' if not pos.closed else '賣'})
                pos.pending = None
                if pos.closed:
                    trades.append(pos.record())
                    pos = None
        # ── 收盤：更新持有統計、評估出場；空手時看進場訊號 ──
        if pos:
            pos.mark_close(ind, i, row)
            if not pos.pending and i < e:
                sig = XR.evaluate(rule, params, ind, i, pos.state, row)
                if sig:
                    pos.pending = sig
            pos.after_eval(row)
        elif not pending_buy and i < e and row and row.get('grade') in entry_grades:
            pending_buy = {'date': d, 'grade': row['grade']}
        equity.append({'time': d, 'value': cash + (pos.units * C[i] if pos else 0.0)})
    if pos:                                             # 期末仍持有 → 最後收盤平倉
        cash += pos.sell(e, dates[e], C[e], 1.0, '回測結束平倉', 'exit', cost)
        markers.append({'time': dates[e], 'kind': 'sell', 'price': round(float(C[e]), 4), 'text': '平'})
        trades.append(pos.record())
        equity[-1]['value'] = cash
    bh_units = capital / cost.buy_cash(O[s], 1.0)
    buy_hold = [{'time': dates[k], 'value': bh_units * C[k]} for k in range(s, e + 1)]
    buy_hold[-1]['value'] = cost.sell_cash(C[e], bh_units)
    return {'trades': trades, 'equity': equity, 'markers': markers, 'deferred': deferred,
            'buy_hold': buy_hold, 'window': (dates[s], dates[e])}
