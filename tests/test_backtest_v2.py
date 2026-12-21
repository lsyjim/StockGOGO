"""backtest_v2 單元測試：防前視、成本只收一次、漲跌停順延、不放空、以交易計、手算小資料集。"""

import pandas as pd
import pytest

from backtest_v2 import engine as E, exit_rules as XR, metrics as M, grades as G
from backtest_v2.costs import CostModel

FEE, TAX = 0.001425, 0.003


def make_df(rows, start='2024-01-01'):
    idx = pd.bdate_range(start, periods=len(rows))
    return pd.DataFrame([{'Open': o, 'High': h, 'Low': l, 'Close': c, 'Volume': 1000} for o, h, l, c in rows],
                        index=idx)


def dk(df, k):
    return df.index[k].strftime('%Y-%m-%d')


NOCOST_SLIP = CostModel(slippage=0.0)

# 手算資料集：d0 收盤 A → d1 開盤買 100；固定 3 日 → d3 收盤出訊號 → d4 開盤賣 103
#            d5 收盤 A → d6 開盤買 101；d8 收盤出訊號 → d9 開盤賣 94
HAND = [(100, 101, 99, 100), (100, 106, 98, 105), (105, 110, 104, 108), (108, 109, 101, 102),
        (103, 104, 100, 101), (101, 102, 100, 101), (101, 102, 95, 96), (96, 97, 94, 95),
        (95, 96, 93, 94), (94, 95, 93, 94), (94, 95, 93, 94)]


def hand_run():
    df = make_df(HAND)
    grades = {dk(df, 0): {'grade': 'A'}, dk(df, 5): {'grade': 'A'}}
    return df, E.simulate('T', df, grades, ('A',), 'fixed', {'n': 3}, NOCOST_SLIP, dk(df, 0), dk(df, 10))


def test_hand_computed_trades():
    df, r = hand_run()
    t1, t2 = r['trades']
    r1 = (103 * (1 - FEE - TAX)) / (100 * (1 + FEE)) - 1
    r2 = (94 * (1 - FEE - TAX)) / (101 * (1 + FEE)) - 1
    assert (t1['entry_date'], t1['exit_date']) == (dk(df, 1), dk(df, 4))
    assert t1['ret'] == pytest.approx(r1 * 100, abs=1e-3)
    assert t2['ret'] == pytest.approx(r2 * 100, abs=1e-3)
    assert t1['held'] == 3 and t2['held'] == 3
    # MFE／MAE：持有期間（進場日到出場前一日收盤）的最高價／最低價 vs 進場價
    assert t1['mfe'] == pytest.approx(10.0) and t1['mae'] == pytest.approx(-2.0)
    assert t2['mfe'] == pytest.approx((102 / 101 - 1) * 100, abs=1e-3)
    assert t2['mae'] == pytest.approx((93 / 101 - 1) * 100, abs=1e-3)
    # 回吐：(持有期最高收盤 − 出場價) / 進場價
    assert t1['high_close'] == 108 and t1['giveback'] == pytest.approx(5.0)
    assert t2['giveback'] == pytest.approx((96 - 94) / 101 * 100, abs=1e-3)
    s = M.trade_stats(r['trades'])
    assert s['n'] == 2 and s['wins'] == 1 and s['win_rate'] == 50.0
    assert s['expectancy'] == pytest.approx((r1 + r2) / 2 * 100, abs=1e-3)
    assert s['profit_factor'] == pytest.approx(r1 / abs(r2), abs=0.01)
    assert s['avg_mfe'] == pytest.approx((10 + (102 / 101 - 1) * 100) / 2, abs=1e-3)


def test_counts_trades_not_days():
    """持有 20 天的一筆交易只算 1 筆，勝率也以交易計。"""
    rows = [(100, 101, 99, 100)] + [(100 + k, 101 + k, 99 + k, 100 + k) for k in range(1, 30)]
    df = make_df(rows)
    r = E.simulate('T', df, {dk(df, 0): {'grade': 'A'}}, ('A',), 'fixed', {'n': 20}, NOCOST_SLIP)
    s = M.trade_stats(r['trades'])
    assert s['n'] == 1 and s['wins'] == 1 and s['win_rate'] == 100.0 and r['trades'][0]['held'] == 20


def test_cost_charged_once_per_trade_even_with_reduce():
    cost = CostModel(discount=0.5, slippage=0.001)
    rt = cost.round_trip_pct()
    flat = make_df([(100, 100, 100, 100)] * 12)
    r = E.simulate('T', flat, {dk(flat, 0): {'grade': 'A'}}, ('A',), 'fixed', {'n': 5}, cost)
    assert len(r['trades']) == 1 and r['trades'][0]['ret'] == pytest.approx(-rt, abs=1e-4)
    # 分批：先賣一半再賣一半，總成本仍是一個來回
    p = E.Position('T', 'd', 'A', 1, 'd1', 100.0, 10, cost, {}, XR.indicators(flat))
    p.sell(2, 'd2', 100.0, 0.5, '預警', 'reduce', cost)
    p.sell(3, 'd3', 100.0, 1.0, '確認', 'exit', cost)
    rec = p.record()
    assert len(rec['legs']) == 2 and rec['ret'] == pytest.approx(-rt, abs=1e-4)
    # 持有期間不收費：淨值在持有中只隨收盤價變動
    eq = [x['value'] for x in r['equity']]
    assert eq[2] == eq[3] == eq[4]


def test_limit_up_defers_buy_and_limit_down_defers_sell():
    rows = [(100, 100, 100, 100), (110, 110, 110, 110), (108, 109, 107, 108), (108, 109, 107, 108),
            (108, 109, 107, 108), (108, 109, 107, 108)]
    df = make_df(rows)
    r = E.simulate('T', df, {dk(df, 0): {'grade': 'A'}}, ('A',), 'fixed', {'n': 2}, NOCOST_SLIP)
    t = r['trades'][0]
    assert t['entry_date'] == dk(df, 2) and r['deferred']['buy'] == 1          # d1 開盤漲停 → 順延到 d2
    rows = [(100, 100, 100, 100), (100, 101, 99, 100), (90, 90, 90, 90), (91, 92, 90, 91), (91, 92, 90, 91)]
    df = make_df(rows)
    r = E.simulate('T', df, {dk(df, 0): {'grade': 'A'}}, ('A',), 'fixed', {'n': 1}, NOCOST_SLIP)
    t = r['trades'][0]
    assert t['exit_date'] == dk(df, 3) and t['exit_px'] == 91 and r['deferred']['sell'] == 1


def test_no_short_selling():
    df = make_df([(100 - k, 101 - k, 99 - k, 100 - k) for k in range(15)])
    grades = {dk(df, k): {'grade': 'SELL', 'sell': True, 'sell_urgent': True} for k in range(15)}
    r = E.simulate('T', df, grades, ('A', 'B'), 'sell_signal', {}, NOCOST_SLIP)
    assert r['trades'] == [] and all(p['value'] == pytest.approx(1.0) for p in r['equity'])


def test_one_position_per_stock():
    df = make_df([(100, 101, 99, 100)] * 15)
    grades = {dk(df, k): {'grade': 'A'} for k in range(15)}
    r = E.simulate('T', df, grades, ('A',), 'fixed', {'n': 5}, NOCOST_SLIP)
    buys = [m for m in r['markers'] if m['kind'] == 'buy']
    sells = [m for m in r['markers'] if m['kind'] in ('sell',)]
    assert len(buys) == len(r['trades']) and len(buys) - len(sells) <= 0
    for a, b in zip(r['trades'], r['trades'][1:]):
        assert b['signal_date'] >= a['exit_date']                               # 出清後才會有下一個訊號


def test_future_prices_do_not_change_past_decisions():
    """把第 k 天之後的價格全部改掉，k 之前已結束的交易與指標完全不變（防前視）。"""
    import random
    random.seed(1)
    base = 100.0
    rows = []
    for _ in range(120):
        o = base * (1 + random.uniform(-0.02, 0.02))
        c = o * (1 + random.uniform(-0.03, 0.03))
        rows.append((o, max(o, c) * 1.01, min(o, c) * 0.99, c))
        base = c
    df = make_df(rows)
    grades = {dk(df, k): {'grade': 'A' if k % 7 == 0 else 'C'} for k in range(120)}
    cut = 80
    alt = df.copy()
    alt.iloc[cut:, :4] = alt.iloc[cut:, :4] * 1.5
    ia, ib = XR.indicators(df), XR.indicators(alt)
    for key in ('ma10', 'ma20', 'atr', 'rsi', 'swing_low', 'max_close20_prev', 'vol_ma20'):
        a, b = ia[key][:cut], ib[key][:cut]
        assert all((x == y) or (x != x and y != y) for x, y in zip(a, b)), key
    for rule in ('chandelier', 'tiered', 'grade_drop', 'fixed', 'time_stop'):
        ra = E.simulate('T', df, grades, ('A',), rule, None, NOCOST_SLIP)
        rb = E.simulate('T', alt, grades, ('A',), rule, None, NOCOST_SLIP)
        done_a = [t for t in ra['trades'] if t['exit_date'] < dk(df, cut)]
        done_b = [t for t in rb['trades'] if t['exit_date'] < dk(df, cut)]
        assert done_a == done_b, rule


def test_grade_series_slices_asof_and_caches(monkeypatch, tmp_path):
    import signal_backtest as sb
    import decision_engine
    import r_track
    df = make_df([(100 + k, 101 + k, 99 + k, 100 + k) for k in range(80)])
    idx = make_df([(1000 + k, 1001 + k, 999 + k, 1000 + k) for k in range(80)])
    seen = []

    def fake_asof(symbol, hist_asof, idx_asof, chip_mgr, rev_mgr, as_of_str, as_of_date, QA):
        assert hist_asof.index.max().date() <= as_of_date
        assert idx_asof.index.max().date() <= as_of_date
        seen.append(as_of_str)
        return {'last': float(hist_asof['Close'].iloc[-1])}

    monkeypatch.setattr(sb, '_lazy_main', lambda: (None, None))
    monkeypatch.setattr(sb, 'build_asof_result', fake_asof)
    monkeypatch.setattr(decision_engine.ThreeLayerEngine, 'analyze',
                        staticmethod(lambda r: {'available': True, 'scenario': 'A' if r['last'] % 2 else 'B'}))
    monkeypatch.setattr(decision_engine.ThreeLayerEngine, 'check_sell_signal',
                        staticmethod(lambda r: {'triggered': False, 'all': []}))
    monkeypatch.setattr(r_track, 'evaluate_r_track', lambda *a, **k: {})
    monkeypatch.setattr(G, 'CACHE_DIR', str(tmp_path))
    g = G.grade_series('T', df, idx, None)
    assert len(g) == 80 - G.WARMUP and len(seen) == len(g)
    assert g[dk(df, 61)]['grade'] == 'A' and g[dk(df, 62)]['grade'] == 'B'   # 收盤 161 → A、162 → B
    g2 = G.grade_series('T', df, idx, None)
    assert g2 == g and len(seen) == 80 - G.WARMUP                               # 第二次全讀快取


def test_signal_stats_matches_signal_backtest_formula():
    from backtest_v2 import signal_stats as S
    df = make_df([(100 + k, 101 + k, 99 + k, 100 + k + 0.5) for k in range(40)])
    grades = {dk(df, 5): {'grade': 'A', 'triggers': '🟢 法人連買5天｜三盤突破'},
              dk(df, 6): {'grade': 'C', 'r_signal': 'R-TRADE'}}
    smp = S.samples('T', df, grades, [5, 10], 0.585)
    a = smp[0]
    assert a['groups'] == ['A'] and a['trigger'] == '三盤突破'
    assert a['ret_5'] == pytest.approx((df['Close'].iloc[11] / df['Open'].iloc[6] - 1) * 100 - 0.585, abs=1e-3)
    assert smp[1]['groups'] == ['C', 'R']
    out = S.summarize(smp, [5, 10])
    assert {r['group']: r['n'] for r in out['table']} == {'A': 1, 'B': 0, 'C': 1, 'R': 1, 'SELL': 0}


def test_gap_down_exit_price_counts_in_mae():
    """跳空跌破持有期低點出場：最大逆勢要含出場價（不會出現報酬比最大逆勢還差）。"""
    rows = [(100, 101, 99, 100), (100, 102, 99, 100), (100, 101, 98, 99), (94, 95, 93, 94), (94, 95, 93, 94)]
    df = make_df(rows)
    r = E.simulate('T', df, {dk(df, 0): {'grade': 'A'}}, ('A',), 'fixed', {'n': 1}, NOCOST_SLIP)
    t = r['trades'][0]
    assert t['exit_px'] == 100 and t['mae'] == pytest.approx(-1.0)
    r = E.simulate('T', df, {dk(df, 0): {'grade': 'A'}}, ('A',), 'fixed', {'n': 2}, NOCOST_SLIP)
    t = r['trades'][0]
    assert t['exit_px'] == 94 and t['mae'] == pytest.approx(-6.0) and t['gross'] >= t['mae']


def test_buy_hold_stats_measured_from_capital():
    df = make_df([(100, 111, 99, 110), (110, 111, 109, 110), (110, 122, 109, 121)])
    bh = E.simulate('T', df, {}, (), 'fixed', None, NOCOST_SLIP)['buy_hold']
    want = (121 * (1 - FEE - TAX)) / (100 * (1 + FEE)) - 1
    assert M.equity_stats(bh, base=1.0)['total_return'] == pytest.approx(want * 100, abs=0.01)


def test_best_rule_needs_enough_trades():
    from webui.backtest_v2_bridge import _best
    r = lambda k, n, e: {'key': k, 'stats': {'n': n, 'expectancy': e, 'low_sample': n < M.MIN_TRADES}}
    assert _best([r('few', 4, 16.0), r('many', 60, 3.0)]) == 'many'
    assert _best([r('few', 4, 16.0)]) is None


def test_payload_hides_zero_change_when_not_trading_day():
    from webui import analysis
    mk = lambda day: {'symbol': '2330', 'generated_at': '2026-12-20 21:20:00', 'verdict': {'data_date': day},
                      'result': {'current_price': 2125.0, 'prev_close': 2125.0, 'price_change': 0.0, 'price_change_pct': 0.0}}
    assert analysis.payload(mk('2026-12-18'))['price_change'] is None
    assert analysis.payload(mk('2026-12-20'))['price_change'] == 0
