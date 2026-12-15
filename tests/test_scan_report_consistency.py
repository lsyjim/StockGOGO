"""
test_scan_report_consistency.py — Scan（批次掃描）與單檔完整報告的裁決一致性

根因（已修）：即時模式下 Scan 走 scan_mode=True 抓 1y（≈250 根），單檔報告
先抓 6mo（≈120 根）→ 單檔 ma240=None、pth_52w 只看半年高點（被高估）。
引擎的方向分（均線可用層數）與 A 級 PTH≥0.90 門檻因此不同，造成
「清單 B 級、打開報告 A 級」之類的不一致。

修正：兩模式共用 QuickAnalyzer.LIVE_HIST_PERIODS，並截成 LIVE_HIST_BARS 根。
本測試以合成資料（無網路）驗證：同一份行情下兩條路徑的技術輸入、
decision_matrix 與 build_verdict 完全相同。
"""
import os
import sys
import datetime
import warnings

import numpy as np
import pandas as pd
import pytest

warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _synthetic_hist(n=300):
    """前段大漲到高點 → 回落 → 反彈。6mo 窗看不到前高，1y 窗看得到。"""
    idx = pd.bdate_range(end=datetime.date.today(), periods=n)
    close = np.concatenate([np.linspace(100, 200, 120),
                            np.linspace(200, 120, 90),
                            np.linspace(120, 150, n - 210)])
    close = close * (1 + np.random.default_rng(1).normal(0, 0.005, n))
    return pd.DataFrame({'Open': close, 'High': close * 1.01, 'Low': close * 0.99,
                         'Close': close, 'Volume': 3_000_000}, index=idx)


@pytest.fixture
def offline_main(monkeypatch):
    M = pytest.importorskip("main")
    df = _synthetic_hist()
    # 模擬不同資料來源回傳不同長度（批次快取 1y 切片 vs 富邦 400 天）
    days_map = {'3mo': 95, '6mo': 190, '1y': 400, '2y': 740, '5y': 1900}

    def fake_hist(symbol, market='台股', start_date=None, end_date=None, period=None):
        cut = df.index[-1] - datetime.timedelta(days=days_map.get(period, 400))
        return df[df.index >= cut].copy()

    QA = M.QuickAnalyzer
    monkeypatch.setattr(M.DataSourceManager, 'get_history', staticmethod(fake_hist))
    monkeypatch.setattr(M.DataSourceManager, 'get_realtime_price',
                        staticmethod(lambda s, m='台股': None))
    monkeypatch.setattr(QA, '_analyze_chip_flow_cached',
                        staticmethod(lambda s, m='台股', scan_mode=False: {'available': False}))
    monkeypatch.setattr(QA, '_chip_strength_bundle', staticmethod(lambda *a, **k: {}))
    idx_df = df.assign(Close=np.linspace(100, 110, len(df)))
    monkeypatch.setattr(QA, '_get_index_history_cached', staticmethod(lambda *a, **k: idx_df))
    monkeypatch.setattr(QA, '_get_theme_info', staticmethod(lambda s: {}))
    monkeypatch.setattr(QA, '_fundamental_analysis_v4',
                        staticmethod(lambda *a, **k: QA._get_default_fundamental()))
    monkeypatch.setattr(QA, '_calculate_risk_metrics_v4',
                        staticmethod(lambda *a, **k: QA._get_default_risk_metrics()))
    monkeypatch.setattr(QA, 'analyze_strategies_v4', staticmethod(lambda *a, **k: ([], None)))
    monkeypatch.setattr(M.MarketRegimeAnalyzer, 'get_market_regime',
                        staticmethod(lambda m='台股': {'available': True,
                                                      'trend_direction': '多頭', 'adx': 25}))
    return M


def test_scan_and_report_use_same_inputs_and_verdict(offline_main):
    from report_formatter import build_verdict
    QA = offline_main.QuickAnalyzer
    # 美股代碼：避開台股營收/題材 DB 讀取，純看價格窗口徑
    scan = QA.analyze_stock('TEST', '美股', scan_mode=True)
    full = QA.analyze_stock('TEST', '美股', scan_mode=False)
    assert scan and full

    # 價格窗相同
    assert scan['analysis_basis']['hist_bars'] == full['analysis_basis']['hist_bars']
    assert scan['analysis_basis']['hist_start'] == full['analysis_basis']['hist_start']
    assert full['analysis_basis']['hist_bars'] >= 240, "單檔報告不得只用半年資料"

    # 會影響引擎的窗口敏感欄位逐一相同（舊 bug：ma240 None vs 有值、pth 0.92 vs 0.74）
    for k in ('ma60', 'ma120', 'ma240', 'pth_52w', 'high_52w', 'low_52w',
              'dist_from_low_52w', 'ma120_slope_20d', 'bb_squeeze'):
        assert scan['technical'].get(k) == full['technical'].get(k), \
            f"{k}: scan={scan['technical'].get(k)} full={full['technical'].get(k)}"
    assert full['technical']['ma240'] is not None

    # 裁決同源同值
    assert scan['decision_matrix']['scenario'] == full['decision_matrix']['scenario']
    assert scan['decision_matrix']['score'] == full['decision_matrix']['score']
    vs, vf = build_verdict(scan), build_verdict(full)
    assert vs['grade'] == vf['grade']
    assert vs['action_code'] == vf['action_code']
    assert vs['overall_text'] == vf['overall_text']

    # 清單字串的 verdict 段 == 報告 grade（兩條路徑寫回的值也相同）
    M = offline_main
    rec_scan = M._compose_recommendation('', '', '', '', scan)
    assert M._stored_verdict(rec_scan) == vf['grade']


def test_short_window_would_flip_a_grade():
    """說明舊 bug 的後果：同一檔股票，pth 以半年窗算出 0.92 → A；以一年窗 0.74 → B。"""
    from decision_engine import ThreeLayerEngine
    from tests.test_verdict_consistency import _base_result
    six_month = _base_result("多頭")
    six_month['technical']['pth_52w'] = 0.92
    one_year = _base_result("多頭")
    one_year['technical']['pth_52w'] = 0.74
    g6 = ThreeLayerEngine.analyze(six_month)['scenario']
    g1 = ThreeLayerEngine.analyze(one_year)['scenario']
    assert g6 == 'A' and g1 == 'B', (g6, g1)


def test_scan_vs_report_note():
    M = pytest.importorskip("main")
    res = {'decision_matrix': {'scenario': 'A'}}
    assert M._scan_vs_report_note('', res) == ''                       # 無舊資料
    assert M._scan_vs_report_note('買進|x|y|z', res) == ''               # 舊 4 段格式
    assert M._scan_vs_report_note('a|b|c|d|A', res) == ''               # 一致不提示
    note = M._scan_vs_report_note('a|b|c|d|B', res)
    assert 'B' in note and 'A' in note and '時點' in note
