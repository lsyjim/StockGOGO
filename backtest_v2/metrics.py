"""績效指標：勝率、期望值等一律「以交易計」（一筆交易＝一次進場到出清），不以天數計。"""

from __future__ import annotations

import datetime
import math
import statistics
from collections import Counter

from config import QuantConfig as _QC

MIN_TRADES = 30          # 少於這個筆數就提醒樣本不足


def trade_stats(trades):
    rets = [t['ret'] for t in trades]
    n = len(rets)
    if not n:
        return {'n': 0, 'wins': 0, 'win_rate': None, 'expectancy': None, 'profit_factor': None,
                'avg_win': None, 'avg_loss': None, 'avg_hold': None, 'avg_mfe': None, 'avg_mae': None,
                'avg_giveback': None, 'best': None, 'worst': None, 'reasons': [],
                'low_sample': True}
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    gl = abs(sum(losses))
    mean = lambda k: round(statistics.mean(t[k] for t in trades), 3)
    reasons = Counter(_reason_group(t['reason']) for t in trades)
    return {
        'n': n, 'wins': len(wins),
        'win_rate': round(len(wins) / n * 100, 1),
        'expectancy': round(statistics.mean(rets), 3),
        'median': round(statistics.median(rets), 3),
        'profit_factor': (round(sum(wins) / gl, 2) if gl > 0 else None),
        'pf_inf': gl == 0 and bool(wins),
        'avg_win': round(statistics.mean(wins), 3) if wins else None,
        'avg_loss': round(statistics.mean(losses), 3) if losses else None,
        'avg_hold': mean('held'), 'avg_mfe': mean('mfe'), 'avg_mae': mean('mae'),
        'avg_giveback': mean('giveback'),
        'best': round(max(rets), 3), 'worst': round(min(rets), 3),
        'reasons': [{'reason': k, 'n': v} for k, v in reasons.most_common()],
        'low_sample': n < MIN_TRADES,
    }


def _reason_group(r):
    r = r or ''
    for key in ('預警', '確認', '賣訊', 'ATR 吊燈', '評級降至', '持有滿', '未脫離成本區', '回測結束'):
        if r.startswith(key) or key in r[:12]:
            return {'評級降至': '評級下降', '持有滿': '固定天數', '未脫離成本區': '時間停損'}.get(key, key)
    return r[:12]


def equity_stats(points, rf=None, base=None):
    """points：[{'time','value'}] 每日淨值。回傳總報酬、年化（CAGR）、最大回撤、夏普（台灣無風險利率）。
    base＝期初投入資金；第一天開盤就進場的曲線（買入持有）要給，才會算到第一天的成本與漲跌。"""
    rf = _QC.RISK_FREE_RATE_TW if rf is None else rf
    if not points or len(points) < 2 or points[0]['value'] <= 0:
        return {'total_return': None, 'annual_return': None, 'max_drawdown': None, 'sharpe': None}
    v = ([float(base)] if base else []) + [p['value'] for p in points]
    total = v[-1] / v[0] - 1
    d0 = datetime.date.fromisoformat(points[0]['time'])
    d1 = datetime.date.fromisoformat(points[-1]['time'])
    years = max((d1 - d0).days / 365.25, 1 / 365.25)
    annual = (v[-1] / v[0]) ** (1 / years) - 1 if v[-1] > 0 else -1.0
    peak, mdd = v[0], 0.0
    for x in v:
        peak = max(peak, x)
        mdd = min(mdd, x / peak - 1)
    rets = [v[k] / v[k - 1] - 1 for k in range(1, len(v)) if v[k - 1] > 0]
    sharpe = None
    if len(rets) > 20:
        ex = [r - rf / 252 for r in rets]
        sd = statistics.pstdev(ex)
        sharpe = round(statistics.mean(ex) / sd * math.sqrt(252), 2) if sd > 0 else None
    return {'total_return': round(total * 100, 2), 'annual_return': round(annual * 100, 2),
            'max_drawdown': round(mdd * 100, 2), 'sharpe': sharpe, 'risk_free': rf}


def drawdown(points):
    out, peak = [], None
    for p in points:
        peak = p['value'] if peak is None else max(peak, p['value'])
        out.append({'time': p['time'], 'value': round((p['value'] / peak - 1) * 100, 3) if peak > 0 else 0})
    return out


def split_date(dates, ratio=0.7):
    """樣本內／樣本外切點（以交易日數 ratio 切）：回傳樣本外第一天。"""
    if not dates:
        return None
    k = min(len(dates) - 1, max(1, int(len(dates) * ratio)))
    return dates[k]


def split_trades(trades, cut):
    ins = [t for t in trades if t['signal_date'] < cut]
    oos = [t for t in trades if t['signal_date'] >= cut]
    return ins, oos
