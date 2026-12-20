"""訊號統計：各評級在 5/10/20 日後的勝率、期望值、樣本數（同 signal_backtest 口徑）。

口徑（與 signal_backtest.run_symbol 相同）：
  訊號日 i 收盤出評級 → 進場價＝第 i+1 天開盤，出場價＝第 i+1+N 天收盤，
  淨報酬＝毛報酬 − get_cost_rate(折扣)（round-trip 成本，同 signal_backtest），
  只取「最長持有期也有資料」的訊號日（i+1+max(N) 在資料內）。
  統計函式直接用 signal_backtest._stats。
分組：A／B／C 為評級（scenario）；R＝R 軌 r_signal 為 R-TRADE 的日子（與評級獨立，同一天可同時是 C 與 R）；
SELL＝評級 SELL（報酬一樣以「買進」計算，期望值為負代表賣訊有效）。
"""

from __future__ import annotations

import statistics

GROUPS = ['A', 'B', 'C', 'R', 'SELL']
# 與 signal_backtest.write_reports「觸發原因分解」的標籤相同，取第一個出現的當主要觸發原因
TAG_KEYS = ['三盤突破', 'D55突破', 'D20突破', 'VP05', '法人連買', '超跌反彈', '形成中', '頭肩底', 'W底']


def _groups(row):
    out = []
    g = row.get('grade')
    if g in ('A', 'B', 'C', 'SELL'):
        out.append(g)
    if row.get('r_signal') == 'R-TRADE':
        out.append('R')
    return out


def main_trigger(triggers):
    t = triggers or ''
    for tag in TAG_KEYS:
        if tag in t:
            return tag
    return '其他'


def samples(symbol, df, grades, holds, cost_rate_pct, start=None, end=None):
    """逐訊號樣本：[{symbol, date, groups, trigger, ret_N...}]"""
    from backtest_v2.data import date_key
    dates = [date_key(d) for d in df.index]
    O = df['Open'].astype(float).values
    C = df['Close'].astype(float).values
    n, mh = len(df), max(holds)
    out = []
    for i, d in enumerate(dates):
        if (start and d < start) or (end and d > end) or i + 1 + mh >= n:
            continue
        row = grades.get(d)
        if not row:
            continue
        gs = _groups(row)
        if not gs:
            continue
        s = {'symbol': symbol, 'date': d, 'groups': gs, 'trigger': main_trigger(row.get('triggers'))}
        for N in holds:
            s[f'ret_{N}'] = round((C[i + 1 + N] / O[i + 1] - 1) * 100 - cost_rate_pct, 3)
        out.append(s)
    return out


def summarize(all_samples, holds):
    from signal_backtest import _stats
    table = []
    for g in GROUPS:
        rows = [s for s in all_samples if g in s['groups']]
        cells = {}
        for N in holds:
            st = _stats([s[f'ret_{N}'] for s in rows])
            if st and st['profit_factor'] == float('inf'):
                st['profit_factor'] = None
            cells[N] = st
        table.append({'group': g, 'n': len(rows), 'stats': cells, 'low_sample': len(rows) < 30})
    a = [s for s in all_samples if 'A' in s['groups']]
    Nref = 20 if 20 in holds else max(holds)
    by = {}
    for s in a:
        by.setdefault(s['trigger'], []).append(s[f'ret_{Nref}'])
    triggers = sorted(({'trigger': k, 'n': len(v), 'expectancy': round(statistics.mean(v), 3),
                        'win_rate': round(sum(1 for x in v if x > 0) / len(v) * 100, 1)}
                       for k, v in by.items()), key=lambda r: -r['n'])
    return {'table': table, 'triggers': triggers, 'trigger_hold': Nref, 'total': len(all_samples)}
