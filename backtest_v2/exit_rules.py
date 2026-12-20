"""出場規則（只在回測裡跑，不改正式賣訊）。

所有判斷都在「第 i 天收盤」做，只用 i（含）以前的資料；觸發後隔日開盤成交（engine 負責）。

規則 key：
  fixed        固定持有 N 日
  sell_signal  現行賣訊（decision_engine.check_sell_signal，severity='urgent' 才出場）
  tiered       分級出場：預警 → 減碼（預設 50%），確認 → 出清；每個預警／確認訊號可單獨開關
  chandelier   ATR 吊燈：收盤 < 持有期最高收盤 − k × ATR
  grade_drop   評級降到 C 以下（C／WAIT／SKIP／X／SELL）
  time_stop    時間停損：持有 N 日時，最高收盤仍未高於「進場價 + 1×進場時 ATR」

預警訊號（WARNINGS）與確認訊號（CONFIRMS）的定義見下方各函式 docstring；說明文字同步在 webui/help/help.json。
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from config import QuantConfig as _QC

RULES = {
    'fixed': '固定持有 N 日',
    'sell_signal': '現行賣訊（urgent）',
    'tiered': '分級出場',
    'chandelier': 'ATR 吊燈停利',
    'grade_drop': '評級降到 C 以下',
    'time_stop': '時間停損',
}
DEFAULT_PARAMS = {
    'fixed': {'n': 20},
    'sell_signal': {},
    'tiered': {'reduce': 0.5, 'warnings': None, 'confirms': None},   # None = 全開
    'chandelier': {'k': 3.0},
    'grade_drop': {},
    'time_stop': {'n': 10, 'band_atr': 1.0},
}

WARNINGS = {
    'atr2': '自高點回落 ≥ 2×ATR',
    'ma10': '收盤跌破 MA10',
    'swing_low': '跌破前波低點',
    'black_candle': '高檔爆量長黑／長上影',
    'new_high_low_vol': '創高但量縮',
    'divergence': 'RSI／MACD 頂背離',
    'trust_flip': '投信由買轉賣',
    'rs_drop': 'RS 由 ≥80 掉到 <60',
    'grade_ab': '評級由 A 降到 B 以下',
}
CONFIRMS = {
    'ma20_2d': '收盤跌破 MA20 且 2 日未收回',
    'breakdown': '三盤跌破',
    'head': '頭部形態確立',
    'atr_stop': 'ATR 停損跌破',
}


# ── 指標（全部是因果序列：第 i 個值只用到 i 以前） ──────────────────────────
def indicators(df):
    c, h, l, o, v = (df[k].astype(float) for k in ('Close', 'High', 'Low', 'Open', 'Volume'))
    prev_c = c.shift(1)
    tr = pd.concat([h - l, (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    delta = c.diff()
    up = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    dn = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rsi = 100 - 100 / (1 + up / dn.replace(0, np.nan))
    lows = l.values
    swing = np.full(len(df), np.nan)       # 第 i 天「已確認」的最近一個波段低點
    last = np.nan
    for i in range(len(df)):
        j = i - 2                          # 低點 j 需要左右各 2 根才能確認 → 第 j+2 天才知道
        if j >= 2 and lows[j] < min(lows[j - 2:j]) and lows[j] <= min(lows[j + 1:j + 3]):
            last = lows[j]
        swing[i] = last
    return {
        'close': c.values, 'open': o.values, 'high': h.values, 'low': l.values, 'vol': v.values,
        'ma10': c.rolling(10).mean().values, 'ma20': c.rolling(20).mean().values,
        'atr': tr.rolling(14).mean().values, 'rsi': rsi.values,
        'vol_ma20': v.rolling(20).mean().shift(1).values,          # 前 20 日均量（不含當日）
        'max_close20_prev': c.rolling(20).max().shift(1).values,
        'max_close60': c.rolling(60, min_periods=20).max().values,
        'max_rsi20_prev': rsi.rolling(20).max().shift(1).values,
        'swing_low': swing,
    }


def _ok(x):
    return x is not None and not (isinstance(x, float) and math.isnan(x))


# ── 預警 ──────────────────────────────────────────────────────────────────
def w_atr2(ind, i, pos, row):
    atr = ind['atr'][i]
    return _ok(atr) and ind['close'][i] <= pos['high_close'] - 2 * atr


def w_ma10(ind, i, pos, row):
    return _ok(ind['ma10'][i]) and ind['close'][i] < ind['ma10'][i]


def w_swing_low(ind, i, pos, row):
    s = ind['swing_low'][i]
    return _ok(s) and ind['close'][i] < s


def w_black_candle(ind, i, pos, row):
    """高檔（收盤 ≥ 60 日最高收盤 × 95%）＋ 爆量（≥ 前 20 日均量 × 1.5）＋
    長黑（實體 ≥ 全日振幅 60%）或長上影（上影 ≥ 實體 × 2 且 ≥ 振幅 50%）。"""
    o, h, l, c, v = (ind[k][i] for k in ('open', 'high', 'low', 'close', 'vol'))
    rng = h - l
    vm, mx = ind['vol_ma20'][i], ind['max_close60'][i]
    if rng <= 0 or not _ok(vm) or not _ok(mx) or vm <= 0:
        return False
    if c < mx * 0.95 or v < vm * 1.5:
        return False
    body = abs(c - o)
    upper = h - max(o, c)
    long_black = c < o and body >= 0.6 * rng
    long_upper = upper >= 2 * body and upper >= 0.5 * rng
    return long_black or long_upper


def w_new_high_low_vol(ind, i, pos, row):
    """收盤創 20 日新高，但量 < 前 20 日均量 × 0.8。"""
    mx, vm = ind['max_close20_prev'][i], ind['vol_ma20'][i]
    return _ok(mx) and _ok(vm) and vm > 0 and ind['close'][i] > mx and ind['vol'][i] < 0.8 * vm


def w_divergence(ind, i, pos, row):
    """MACD 頂背離（引擎 technical.macd_divergence.bearish_divergence）或
    RSI 頂背離（收盤創 20 日新高，RSI 卻比前 20 日最高 RSI 低 5 以上）。"""
    md = (row or {}).get('macd_div') or {}
    if isinstance(md, dict) and md.get('bearish_divergence'):
        return True
    mx, r, rmx = ind['max_close20_prev'][i], ind['rsi'][i], ind['max_rsi20_prev'][i]
    return _ok(mx) and _ok(r) and _ok(rmx) and ind['close'][i] > mx and r < rmx - 5


def w_trust_flip(ind, i, pos, row):
    """投信今日賣超、前一個有資料的交易日買超（籌碼資料可信時才判斷）。"""
    if not row or not row.get('chip_ok'):
        return False
    t, prev = row.get('trust_net'), pos.get('prev_trust')
    return t is not None and prev is not None and t < 0 < prev


def w_rs_drop(ind, i, pos, row):
    rs = (row or {}).get('rs')
    return rs is not None and pos.get('rs_max', 0) >= 80 and rs < 60


def w_grade_ab(ind, i, pos, row):
    g = (row or {}).get('grade')
    return pos.get('entry_grade') == 'A' and bool(g) and g not in ('A', 'B')


# ── 確認 ──────────────────────────────────────────────────────────────────
def c_ma20_2d(ind, i, pos, row):
    """連 3 個收盤都在 MA20 之下（跌破當天＋之後 2 天都沒收回）。"""
    if i < 2:
        return False
    return all(_ok(ind['ma20'][k]) and ind['close'][k] < ind['ma20'][k] for k in (i - 2, i - 1, i))


def c_breakdown(ind, i, pos, row):
    return bool((row or {}).get('breakdown'))


def c_head(ind, i, pos, row):
    return bool((row or {}).get('head_top'))


def c_atr_stop(ind, i, pos, row):
    """收盤 < 進場價 − ATR_K_STOP（config，2.0）× 進場時 ATR。"""
    a = pos.get('entry_atr')
    return _ok(a) and ind['close'][i] < pos['entry_px'] - _QC.ATR_K_STOP * a


W_FN = {'atr2': w_atr2, 'ma10': w_ma10, 'swing_low': w_swing_low, 'black_candle': w_black_candle,
        'new_high_low_vol': w_new_high_low_vol, 'divergence': w_divergence, 'trust_flip': w_trust_flip,
        'rs_drop': w_rs_drop, 'grade_ab': w_grade_ab}
C_FN = {'ma20_2d': c_ma20_2d, 'breakdown': c_breakdown, 'head': c_head, 'atr_stop': c_atr_stop}


# ── 規則評估：回傳 None 或 {'frac': 要賣掉的「剩餘部位」比例, 'reason', 'kind'} ─────────
def evaluate(rule, params, ind, i, pos, row):
    held = i - pos['entry_idx'] + 1            # 含進場當天，到今天收盤共持有幾天
    c = ind['close'][i]
    if rule == 'fixed':
        n = int(params.get('n', 20))
        return {'frac': 1.0, 'reason': f'持有滿 {n} 日', 'kind': 'exit'} if held >= n else None
    if rule == 'sell_signal':
        if row and row.get('sell_urgent'):
            rs = '；'.join(row.get('sell_reasons') or []) or '賣訊'
            return {'frac': 1.0, 'reason': f'賣訊：{rs}', 'kind': 'exit'}
        return None
    if rule == 'chandelier':
        k = float(params.get('k', 3.0))
        atr = ind['atr'][i]
        if _ok(atr) and c < pos['high_close'] - k * atr:
            return {'frac': 1.0, 'reason': f'ATR 吊燈（最高收盤 − {k:g}×ATR）', 'kind': 'exit'}
        return None
    if rule == 'grade_drop':
        g = (row or {}).get('grade')
        if g and g not in ('A', 'B'):
            return {'frac': 1.0, 'reason': f'評級降至 {g}', 'kind': 'exit'}
        return None
    if rule == 'time_stop':
        n = int(params.get('n', 10))
        band = float(params.get('band_atr', 1.0))
        a = pos.get('entry_atr')
        if held == n and _ok(a) and pos['high_close'] < pos['entry_px'] + band * a:
            return {'frac': 1.0, 'reason': f'{n} 日未脫離成本區', 'kind': 'exit'}
        return None
    if rule == 'tiered':
        confirms = params.get('confirms') or list(C_FN)
        warns = params.get('warnings') or list(W_FN)
        hit = [CONFIRMS[k] for k in confirms if k in C_FN and C_FN[k](ind, i, pos, row)]
        if hit:
            return {'frac': 1.0, 'reason': '確認：' + '、'.join(hit), 'kind': 'exit'}
        if not pos.get('reduced'):
            hit = [WARNINGS[k] for k in warns if k in W_FN and W_FN[k](ind, i, pos, row)]
            if hit:
                return {'frac': float(params.get('reduce', 0.5)), 'reason': '預警：' + '、'.join(hit),
                        'kind': 'reduce'}
        return None
    raise ValueError(f'未知的出場規則：{rule}')


def rule_label(rule, params):
    p = {**DEFAULT_PARAMS.get(rule, {}), **(params or {})}
    if rule == 'fixed':
        return f"固定 {p['n']} 日"
    if rule == 'tiered':
        return f"分級（減碼 {int(round(p['reduce'] * 100))}%）"
    if rule == 'chandelier':
        return f"ATR 吊燈 {p['k']:g}×"
    if rule == 'time_stop':
        return f"時間停損 {p['n']} 日"
    return RULES[rule]
