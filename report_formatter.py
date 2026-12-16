"""
report_formatter.py — 量化建議「單一真相源」（build_prompt_06 任務1a）

build_verdict(result) → dict：**只讀不重算**。所有等級/分數/建議一律取自
result['decision_matrix']（engine analyze 最終裁決）與 result['recommendation']
（_generate_recommendation_v43 輸出）。首頁量化建議、完整報告、左下摘要全部改接此函式，
杜絕「首頁 B 級、報告 A 級」的多鏈路不一致。

鐵律：本模組不得重算任何分數、目標價、停損、連買天數——只做欄位彙整與顯示格式化。
"""

from __future__ import annotations


def _num(x):
    if x is None or isinstance(x, str):
        return None
    try:
        v = float(x)
        return None if v != v else v
    except (TypeError, ValueError):
        return None


# action_code → 簡短動作標籤（首頁欄位用；與 decision_engine 裁決同源）
_ACTION_SHORT = {
    'STRONG_BUY': '主攻｜積極進場',
    'BUY':        '追蹤｜分批佈局',
    'HOLD':       '觀察｜續抱不加碼',
    'WAIT':       '等待｜拉回再進',
    'SKIP':       '跳過｜方向不利',
    'SELL':       '賣出｜出場',
    'TAKE_PROFIT': '停利｜分批了結',
}

_GRADE_LABELS = {
    'A': 'A 級主攻', 'B': 'B 級追蹤', 'C': 'C 級觀察',
    'SELL': '賣出訊號', 'WAIT': '等待拉回', 'SKIP': '方向不佳',
    'X': '無訊號',
}

# ── build_prompt_20：建議部位（接 portfolio_engine）─────────────────────
#
# 核心防線：這個區塊**只產生數字與客觀計算依據**，一個強度形容詞都不准出現。
# 「強烈建議買進」「積極進場」這類字眼的唯一來源仍是 overall_text
# （_generate_recommendation_v43），本輪完全沒動那條路徑。
#
# 等級閘門（fix_prompt_07 3149 事件的延伸紀律）：
#   A/B      → 顯示部位 % 與股數
#   C/X/其他 → position_pct=None，只給 POSITION_NOTE_WATCH，不給任何百分比，
#              避免「C 級也有 5%」被讀成「C 級也值得進場」
#   賣出族   → 完全不碰 portfolio_engine（那是買進情境的引擎），
#              UI 維持既有「出清 / 避開」
POSITION_NOTE_WATCH = '觀察中，暫無建議部位'
_SIZED_GRADES = ('A', 'B')

_THEME_MAP_CACHE = None


def _theme_map():
    """theme_map.json（讀一次快取）。讀不到就回空 dict，集中度限制自然不作用。"""
    global _THEME_MAP_CACHE
    if _THEME_MAP_CACHE is None:
        import json
        import os
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'theme_map.json')
        try:
            with open(p, encoding='utf-8') as f:
                _THEME_MAP_CACHE = json.load(f)
        except Exception:
            _THEME_MAP_CACHE = {}
    return _THEME_MAP_CACHE


def _no_price_history(_symbol):
    """本輪 current_positions 恆為空清單，相關性層不會被用到。

    多持倉整合時，這裡要換成真的「近 N 日收盤價」取數器。
    """
    return None


def _position_block(grade, is_exit, result, current_price):
    """回傳要併進 plan 的部位欄位。只回資料，不回任何描述性文案。"""
    blank = {'position_pct': None, 'position_note': None, 'position_shares': None,
             'position_steps': None, 'position_risk_pct': None,
             'position_capped_by': [], 'position_rejected': False}

    if is_exit:
        # 賣出族：UI 既有「出清 / 避開」照舊，不接 portfolio_engine
        return blank
    if grade not in _SIZED_GRADES:
        return {**blank, 'position_note': POSITION_NOTE_WATCH}

    try:
        import portfolio_engine as _PE
        from config import QuantConfig as _QC
    except Exception:
        return {**blank, 'position_note': POSITION_NOTE_WATCH}

    tech = result.get('technical', {}) or {}
    atr = _num(tech.get('atr14'))
    if atr is None:
        atr = _num(tech.get('atr'))
    mreg = result.get('market_regime', {}) or {}

    try:
        out = _PE.evaluate_new_position(
            {'symbol': result.get('symbol'), 'grade': grade,
             'entry_price': current_price, 'atr': atr},
            current_positions=[],          # 本輪單檔視角；多持倉整合是下一輪
            capital=_QC.SIMULATED_CAPITAL,
            regime=mreg.get('trend_direction'),
            market_available=bool(mreg.get('available')),
            theme_map=_theme_map(),
            price_history_getter=_no_price_history,
        )
    except Exception:
        return {**blank, 'position_note': POSITION_NOTE_WATCH}

    if out.get('rejected'):
        return {**blank, 'position_note': POSITION_NOTE_WATCH,
                'position_steps': out.get('steps'), 'position_rejected': True}

    sizing = (out['steps'][0].get('detail') or {}) if out.get('steps') else {}
    # 哪幾層真的縮減了（供 UI 加註「受限縮減」）。position_sizing 的單筆上限
    # 不算集中度限制，故從第二層起算。
    capped_by = [s['step'] for s in (out.get('steps') or [])[1:] if s.get('capped')]

    return {
        # 單位沿用既有 UI 契約：百分比數字（20.0 = 20%），不是小數
        'position_pct':      round(out['final_pct'] * 100, 1),
        'position_shares':   out['final_shares'],
        'position_steps':    out['steps'],
        'position_risk_pct': round((sizing.get('risk_pct_used') or 0) * 100, 2),
        'position_capped_by': capped_by,
        'position_rejected': False,
        'position_note':     None,
    }


def build_verdict(result: dict) -> dict:
    """單一真相源。回傳完整 verdict dict（見 build_prompt_06 任務1a 規格）。"""
    dm  = result.get('decision_matrix', {}) or {}
    rec = result.get('recommendation', {})
    if not isinstance(rec, dict):
        rec = {}
    tl  = dm.get('three_layer', {}) or {}
    direction = tl.get('direction') or {}
    position  = tl.get('position') or {}
    timing    = tl.get('timing') or {}
    tech      = result.get('technical', {}) or {}
    symbol    = result.get('symbol', '')

    grade = dm.get('scenario', 'X')
    action_code = dm.get('action_code', '')

    # ── 分期建議（同源：v43 依 action_code 產生的 short/mid/long）──
    def _term(key):
        d = rec.get(key) or {}
        if isinstance(d, dict):
            return {'action': d.get('action', '—'), 'reason': d.get('reason', '')}
        return {'action': str(d), 'reason': ''}
    term_advice = {'short': _term('short_term'), 'mid': _term('mid_term'), 'long': _term('long_term')}

    # ── 三層分數與各層一行摘要 ──
    scores = {
        'direction': direction.get('score'),
        'position':  position.get('score'),
        'timing':    timing.get('grade', grade),
    }
    def _first_detail(layer):
        ds = layer.get('details') or layer.get('triggers') or []
        return ds[0] if ds else '—'
    score_notes = {
        'direction': _first_detail(direction),
        'position':  _first_detail(position),
        'timing':    _first_detail(timing),
    }

    # ── 交易計畫（全部取自引擎 price_targets / risk_manager，不重算）──
    pt = dm.get('price_targets', {}) or {}
    rm = result.get('risk_manager', {}) or {}
    sr = result.get('support_resistance', {}) or {}
    current = _num(result.get('current_price'))
    _sup1 = _num(sr.get('support1'))
    entry_zone = None
    if current is not None:
        if _sup1 is not None and 0 < _sup1 < current:
            entry_zone = (round(_sup1, 2), round(current, 2))
        else:
            entry_zone = (round(current, 2), round(current, 2))
    try:
        from config import QuantConfig as _QC
        _atr_mult = _QC.ATR_K_STOP
    except Exception:
        _atr_mult = 2.0
    # fix_07 任務4：賣出族 → 出場計畫版型（is_exit）。壓力位作持有者停損。
    _ac_u = str(action_code).upper()
    _is_exit = _ac_u.startswith('SELL') or _ac_u in ('EXIT', 'TAKE_PROFIT')
    _res1 = _num(sr.get('resistance1'))
    plan = {
        'is_exit':      _is_exit,
        'entry_zone':   entry_zone,
        'stop_loss':    pt.get('stop_loss'),
        'stop_atr_mult': _atr_mult,
        'target':       pt.get('target_price'),
        'target2':      None,
        'rr':           pt.get('rr_ratio'),
        # build_prompt_20：建議部位改由 portfolio_engine 決定（見下方 _position_block）
        'position_pct': None,
        # 出場版型專用：現價（出場參考）、上方壓力（持有者停損）、下檔目標
        'exit_ref':     current,
        'holder_stop':  (_res1 if (_res1 is not None and current is not None and _res1 > current) else None),
        'downside_ref': pt.get('target_price'),
    }
    plan.update(_position_block(grade, _is_exit, result, current))

    # ── 量價分析（05 區）──
    va = result.get('volume_analysis', {}) or {}
    vp = result.get('volume_price', {}) or {}
    vp_signals = [s.get('name') or s.get('code') for s in (vp.get('signals') or [])] if vp.get('available') else []

    # fix_07 任務5：hist Volume 單位為「股」，統一 // 1000 轉「張」再輸出
    def _to_lots(x):
        v = _num(x)
        return int(v // 1000) if v is not None else None
    volume_profile = {
        'today_volume': _to_lots(va.get('current_volume')),   # 張
        'avg_volume':   _to_lots(va.get('avg_volume')),       # 張（20日）
        'vol_ratio':    va.get('volume_ratio'),
        'volume_zscore': tech.get('volume_zscore'),
        'volume_trend': va.get('volume_trend'),
        'spike_signal': va.get('spike_signal'),
        'vp_signals':   vp_signals,
        'vp_score':     vp.get('vp_score') if vp.get('available') else None,
    }

    # ── 籌碼近10日明細 + 摘要（只讀 DB，不重算連買）──
    chip_flow = result.get('chip_flow', {}) or {}
    chip_detail = []
    try:
        from chip_data_manager import get_chip_manager
        _as_of = result.get('analysis_date') if result.get('is_historical') else None
        mgr = get_chip_manager()
        chip_detail = mgr.get_daily_detail(symbol, days=10, as_of=_as_of)
    except Exception:
        chip_detail = []
    chip_summary = {
        'foreign_days':  chip_flow.get('foreign_consecutive_days'),
        'trust_days':    chip_flow.get('trust_consecutive_days'),
        'reliable':      chip_flow.get('data_reliable'),
        'missing_dates': chip_flow.get('missing_dates', []),
        'available':     chip_flow.get('available', False),
    }

    # ── 證據明細（07 區）──
    rev = result.get('revenue_momentum', {}) or {}
    tf  = result.get('timeframe_profile', {}) or {}
    evidence = {
        'pth':          tech.get('pth_52w'),
        'dist_from_high': (round((tech['pth_52w'] - 1) * 100, 1)
                           if _num(tech.get('pth_52w')) is not None else None),
        'dist_from_low': tech.get('dist_from_low_52w'),
        'rs_rank':      result.get('rs_rank_60d'),
        'rs_score':     (result.get('relative_strength', {}) or {}).get('rs_score'),
        'triggers':     list(timing.get('triggers') or []),
        'timeframe':    {'short_swing': tf.get('short_swing_ready'),
                         'position_trend': tf.get('position_trend_ready')},
        'revenue_yoy':  rev.get('revenue_yoy'),
        'rev_12m_high': rev.get('is_12m_high'),
        'combo_tag':    rev.get('combo_label') or '',
        # build_prompt_08：所屬題材（顯示用）
        'theme':        result.get('theme_info', {}) or {},
    }

    # ── 警示彙整 ──
    warnings = []
    for w in (dm.get('warning_message'), rec.get('warning_message')):
        if w and w not in warnings:
            warnings.append(w)
    if chip_summary['reliable'] is False:
        _md = chip_summary.get('missing_dates') or []
        warnings.append(f'籌碼資料不完整（缺 {len(_md)} 日），已排除於連買計算')
    if result.get('price_anomaly'):
        warnings.append('資料異常：漲跌幅超過±10%漲跌停，即時價與昨收可能未對齊')

    # ── fix_07 任務2：情緒一致 fail-safe（防回歸最後保險，正常永不觸發）──
    overall_text = rec.get('overall', dm.get('recommendation', '')) or ''
    _ac = str(action_code).upper()
    _ac_sell = _ac.startswith('SELL') or _ac in ('EXIT', 'TAKE_PROFIT')
    _ac_buy  = _ac in ('STRONG_BUY', 'BUY')
    _buy_kw  = ('買進', '進場', '佈局', '加碼')
    _sell_kw = ('賣出', '出場', '減碼', '避開')
    _txt_buy  = any(k in overall_text for k in _buy_kw)
    _txt_sell = any(k in overall_text for k in _sell_kw)
    if (_ac_sell and _txt_buy) or (_ac_buy and _txt_sell):
        _canon = _ACTION_SHORT.get(action_code, '')
        _fixed = f"{_GRADE_LABELS.get(grade, grade)}：{_canon}" if _canon else _GRADE_LABELS.get(grade, grade)
        import logging
        logging.getLogger(__name__).warning(
            "verdict text/action mismatch: symbol=%s action_code=%s overall=%r -> corrected=%r",
            symbol, action_code, overall_text, _fixed)
        overall_text = _fixed
        warnings.insert(0, '文字與裁決不一致已自動校正（以引擎 action_code 為準）')

    return {
        'symbol':       symbol,
        'name':         result.get('name', symbol),
        'grade':        grade,
        'grade_label':  _GRADE_LABELS.get(grade, dm.get('scenario_name', grade)),
        'action_code':  action_code,
        'action_short': _ACTION_SHORT.get(action_code, ''),
        'overall_text': overall_text,
        'score':        dm.get('score'),
        'confidence':   dm.get('confidence', rec.get('confidence', '')),
        'data_date':    result.get('data_time', result.get('analysis_date', '')),
        'scores':       scores,
        'score_notes':  score_notes,
        'term_advice':  term_advice,
        'adjustments':  dm.get('adjustment_trail', []),
        'plan':         plan,
        'volume_profile': volume_profile,
        'chip_detail':  chip_detail,
        'chip_summary': chip_summary,
        # build_prompt_12：籌碼強度四因子（只讀 result，不重算；純顯示不影響裁決）
        'chip_strength': result.get('chip_strength') or {'available': False},
        'evidence':     evidence,
        'warnings':     warnings,
    }


def chip_strength_line(verdict: dict) -> str:
    """
    build_prompt_12：籌碼強度摘要列（報告 06 區上方）。
    缺資料一律顯示 '—'，不報錯、不以 0 充數。
    法人均價明確標註為近似值（當日收盤價，非逐筆成交均價）。
    """
    cs = (verdict or {}).get('chip_strength') or {}
    if not cs.get('available'):
        return "籌碼強度：—（資料不足）"

    st = cs.get('strength') or {}
    co = cs.get('consistency') or {}
    mg = cs.get('margin') or {}
    ac = cs.get('avg_cost') or {}

    z = st.get('combined_z') if st.get('available') else None
    z_txt = f"{z:+.1f}" if isinstance(z, (int, float)) else "—"

    r = co.get('consistency_ratio') if co.get('available') else None
    r_txt = f"{r:.0%}（{co.get('dominant_direction', '')}）" if isinstance(r, (int, float)) else "—"

    d_txt = mg.get('divergence_type') if mg.get('available') else "—"

    cost = ac.get('avg_cost_proxy') if ac.get('available') else None
    prem = ac.get('premium_pct') if ac.get('available') else None
    if isinstance(cost, (int, float)):
        c_txt = f"{cost:.2f}≈"       # ≈ 標示近似值
        p_txt = f"{prem:+.1f}%" if isinstance(prem, (int, float)) else "—"
        cost_txt = f"{c_txt} vs 現價 {p_txt}"
    else:
        cost_txt = "—"

    return (f"強度 Z={z_txt} · 一致性 {r_txt} · 融資背離：{d_txt} · 法人均價 {cost_txt}")


def watchlist_cell(verdict: dict) -> str:
    """首頁 watchlist「量化建議」欄字串：{等級} {簡短action}。"""
    g = verdict.get('grade', '')
    act = verdict.get('action_short', '') or verdict.get('overall_text', '')
    return f"{g} {act}".strip()


# ── AI 判讀用精簡報告（純顯示，結果不得回接任何決策引擎）──────────────────
_AI_REPORT_MAX_CHARS = 4000


def _ai_fmt(x, dec=2, sign=False):
    v = _num(x)
    if v is None:
        return None
    return f"{v:+,.{dec}f}" if sign else f"{v:,.{dec}f}"


def _ai_days(d):
    if not isinstance(d, (int, float)) or d == 0:
        return None
    return f"連{abs(int(d))}日{'買' if d > 0 else '賣'}超"


def build_ai_report(analysis_result: dict, verdict: dict | None = None,
                    history: dict | None = None) -> str:
    """
    AI 判讀用的精簡 Markdown，三個區塊以標題分開：
      【本次報告】          一律從 build_verdict 取值（單一真相源），不重算任何分數
      【區間變化（程式計算）】 build_history_context()['period']，由程式計算
      【上次看法（日期）】    依間隔決定帶入內容（見 build_history_context）
    history=None 時只輸出【本次報告】。
    """
    parts = ["# 【本次報告】\n\n" + _build_current_report_md(analysis_result, verdict)]
    if history:
        pmd = format_period_change_md(history.get('period') or {})
        if pmd:
            parts.append("# 【區間變化（程式計算）】\n\n" + pmd)
        prev_md = format_previous_md(history)
        if prev_md:
            prev = history.get('previous') or {}
            parts.append(f"# 【上次看法（{prev.get('date', '日期不明')}）】\n\n" + prev_md)
    return "\n\n".join(parts)


def _build_current_report_md(analysis_result: dict, verdict: dict | None = None) -> str:
    """【本次報告】本體：從 build_verdict 取值，空值省略，約 4,000 字內。"""
    result = analysis_result or {}
    v = verdict if verdict is not None else build_verdict(result)
    sec = []

    def _add(title, lines):
        lines = [ln for ln in lines if ln]
        if lines:
            sec.append(f"### {title}\n" + "\n".join(lines))

    # 基本
    name = v.get('name') or v.get('symbol') or ''
    sym = v.get('symbol') or ''
    is_hist = bool(result.get('is_historical'))
    a_date = (result.get('analysis_date') if is_hist else None) or v.get('data_date') or ''
    head = [f"## {sym} {name}".rstrip()]
    head.append(f"- 分析日期：{a_date}" + ("（歷史回溯分析）" if is_hist else "") if a_date else None)
    cp = _ai_fmt(result.get('current_price'))
    head.append(f"- 現價：{cp}" if cp else None)
    sec.append("\n".join(h for h in head if h))

    # 評級
    g = []
    if v.get('grade_label') or v.get('grade'):
        g.append(f"- 評級：{v.get('grade', '')}（{v.get('grade_label', '')}）")
    sc = _ai_fmt(v.get('score'), 0)
    g.append(f"- 方向位置分（總分，不含時機分級）：{sc}" if sc else None)
    g.append(f"- 信心：{v.get('confidence')}" if v.get('confidence') else None)
    g.append(f"- 綜合建議：{v.get('overall_text')}" if v.get('overall_text') else None)
    g.append(f"- 動作：{v.get('action_short')}" if v.get('action_short') else None)
    _add("評級與總分", g)

    # 各面向分數
    scores = v.get('scores') or {}
    notes = v.get('score_notes') or {}
    labels = {'direction': '方向', 'position': '位置', 'timing': '時機'}
    s_lines = []
    for k, lab in labels.items():
        val = scores.get(k)
        if val is None or val == '':
            continue
        note = notes.get(k)
        s_lines.append(f"- {lab}：{val}" + (f"（{note}）" if note and note != '—' else ''))
    for step in (v.get('adjustments') or [])[:6]:
        if not isinstance(step, dict):
            continue
        chg = f"{step.get('from')}→{step.get('to')}" if step.get('from') is not None and step.get('to') is not None else ''
        txt = " ".join(x for x in (step.get('stage', ''), chg, step.get('reason', '')) if x)
        if txt:
            s_lines.append(f"- 裁決軌跡：{txt}")
    _add("各面向分數與說明", s_lines)

    # 分期建議
    ta = v.get('term_advice') or {}
    t_lines = []
    for k, lab in (('short', '短線 5–20 日'), ('mid', '中線 1–3 月'), ('long', '長線 3–6 月')):
        a = ta.get(k) or {}
        act = a.get('action')
        if act and act != '—':
            t_lines.append(f"- {lab}：{act}" + (f" — {a['reason']}" if a.get('reason') else ''))
    _add("多空與長短期建議", t_lines)

    # 籌碼
    cs = v.get('chip_summary') or {}
    c_lines = []
    fd, td = _ai_days(cs.get('foreign_days')), _ai_days(cs.get('trust_days'))
    c_lines.append(f"- 外資：{fd}" if fd else None)
    c_lines.append(f"- 投信：{td}" if td else None)
    if cs.get('reliable') is False:
        c_lines.append(f"- 注意：籌碼資料缺 {len(cs.get('missing_dates') or [])} 日，已排除於連買計算")
    if (v.get('chip_strength') or {}).get('available'):
        c_lines.append(f"- 籌碼強度：{chip_strength_line(v)}")
    detail = [d for d in (v.get('chip_detail') or []) if isinstance(d, dict) and not d.get('is_missing')]
    if detail:
        c_lines.append("- 近日法人買賣超（張；外資/投信/自營/合計）：")
        for d in detail[:5]:
            nets = [_ai_fmt(d.get(k), 0, sign=True) or '—'
                    for k in ('foreign_net', 'trust_net', 'dealer_net', 'total_net')]
            c_lines.append(f"  - {d.get('date', '')}：{' / '.join(nets)}")
    _add("籌碼", c_lines)

    # 月營收
    ev = v.get('evidence') or {}
    r_lines = []
    yoy = _num(ev.get('revenue_yoy'))
    r_lines.append(f"- 月營收 YoY：{yoy * 100:+.1f}%" + ("（創 12 個月新高）" if ev.get('rev_12m_high') else '')
                   if yoy is not None else None)
    r_lines.append(f"- 組合標籤：{ev.get('combo_tag')}" if ev.get('combo_tag') else None)
    _add("月營收", r_lines)

    # 量價
    vp = v.get('volume_profile') or {}
    vp_lines = []
    tv, av = _ai_fmt(vp.get('today_volume'), 0), _ai_fmt(vp.get('avg_volume'), 0)
    vp_lines.append(f"- 今日量：{tv} 張" + (f"（20 日均量 {av} 張）" if av else '') if tv else None)
    vr = _ai_fmt(vp.get('vol_ratio'))
    vp_lines.append(f"- 量比：{vr}" if vr else None)
    vz = _ai_fmt(vp.get('volume_zscore'))
    vp_lines.append(f"- 量能 Z：{vz}" if vz else None)
    vp_lines.append(f"- 均量結構：{vp.get('volume_trend')}" if vp.get('volume_trend') else None)
    vp_lines.append(f"- 量能異常：{vp.get('spike_signal')}" if vp.get('spike_signal') else None)
    sigs = [s for s in (vp.get('vp_signals') or []) if s]
    vp_lines.append(f"- 量價訊號：{'、'.join(map(str, sigs))}" if sigs else None)
    pth = _ai_fmt(ev.get('pth'), 3)
    if pth:
        dh = _ai_fmt(ev.get('dist_from_high'), 1, sign=True)
        vp_lines.append(f"- 52 週高位置 PTH：{pth}" + (f"（距 52 週高 {dh}%）" if dh else ''))
    rs = ev.get('rs_rank') if ev.get('rs_rank') is not None else ev.get('rs_score')
    rs_t = _ai_fmt(rs, 0)
    vp_lines.append(f"- RS 同儕排名：{rs_t}" if rs_t else None)
    trig = [t for t in (ev.get('triggers') or []) if t]
    vp_lines.append(f"- 時機觸發：{'；'.join(map(str, trig[:6]))}" if trig else None)
    _add("量價分布與技術位置", vp_lines)

    # 進出場計畫
    p = v.get('plan') or {}
    p_lines = []
    if p.get('is_exit'):
        p_lines.append("- 版型：出場計畫")
        for k, lab in (('exit_ref', '出場參考價'), ('holder_stop', '持有者停損'), ('downside_ref', '下檔風險參考')):
            x = _ai_fmt(p.get(k))
            p_lines.append(f"- {lab}：{x}" if x else None)
    else:
        ez = p.get('entry_zone')
        if isinstance(ez, (list, tuple)) and len(ez) == 2 and _ai_fmt(ez[0]) != _ai_fmt(ez[1]):
            p_lines.append(f"- 進場區：{_ai_fmt(ez[0])} – {_ai_fmt(ez[1])}")
        sl = _ai_fmt(p.get('stop_loss'))
        p_lines.append(f"- 停損：{sl}（ATR×{_ai_fmt(p.get('stop_atr_mult'), 1)}）" if sl else None)
        tg = _ai_fmt(p.get('target'))
        p_lines.append(f"- 目標價：{tg}" if tg else None)
        rr = _num(p.get('rr'))
        p_lines.append(f"- 風報比：{rr:.1f}" if rr is not None and rr > 0 else None)
        pp = _num(p.get('position_pct'))
        if pp is not None:
            p_lines.append(f"- 建議部位：{pp:.1f}%（portfolio_engine）")
        elif p.get('position_note'):
            p_lines.append(f"- 建議部位：{p.get('position_note')}")
    _add("進出場計畫與停損", p_lines)

    # 題材
    th = ev.get('theme') or {}
    th_lines = []
    if th.get('theme_name'):
        extra = []
        if th.get('theme_rank_pct') is not None:
            extra.append(f"題材強度 {_ai_fmt(th.get('theme_rank_pct'), 0)}")
        if th.get('is_theme_leader'):
            extra.append("題材龍頭")
        elif th.get('is_top_theme'):
            extra.append("強勢題材")
        th_lines.append(f"- 所屬題材：{th['theme_name']}" + (f"（{'・'.join(extra)}）" if extra else ''))
    _add("題材歸屬", th_lines)

    # 警示
    _add("系統警示", [f"- {w}" for w in (v.get('warnings') or []) if w])

    text = "\n\n".join(sec)
    if len(text) > _AI_REPORT_MAX_CHARS:
        text = text[:_AI_REPORT_MAX_CHARS - 20].rstrip() + "\n…（以下截斷）"
    return text


# ════════════════════════════════════════════════════════════════════════
# 第八節：區間變化摘要（由程式計算，不交給 AI 推算）＋ 上次看法
#
# 資料來源：chip_daily / revenue_monthly / trading_calendar（資料庫連續資料）、
# 個股與加權指數日 K（DataSourceManager／yfinance；資料庫未存價格）。
# 與「有沒有分析過這檔」無關。缺漏一律明確標示「某段期間無資料」，不補值。
# 純顯示：結果只送給 AI 判讀與存檔，不回接任何決策引擎。
# ════════════════════════════════════════════════════════════════════════
import datetime as _dt
import json
import os as _os
import re as _re
import sqlite3 as _sqlite3

FRESH_LOOKBACK_DAYS = 60        # 從未分析或間隔 > 60 交易日：從 60 個交易日前起算
GAP_RECENT_MAX = 20             # ≤ 20：帶評級、總分、結論
GAP_MID_MAX = 60                # 21～60：只帶結論並註明參考價值有限
VOLUME_SPIKE_MULT = 2.0         # 爆量：量 > 20 日均量 2 倍
_MAX_EVENTS = 10


def _default_db_path():
    return _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), 'watchlist_v4.db')


def _d(x):
    """→ 'YYYY-MM-DD'（接受 date / datetime / 'YYYY-MM-DD HH:MM:SS'）。"""
    if x is None:
        return None
    if isinstance(x, (_dt.date, _dt.datetime)):
        return x.strftime('%Y-%m-%d')
    return str(x)[:10]


def _trading_days(conn, upto):
    rows = conn.execute("SELECT date FROM trading_calendar WHERE date <= ? ORDER BY date", (upto,)).fetchall()
    return [r[0] for r in rows]


def _segments(missing_dates, all_dates):
    """把缺漏日依交易日曆的連續性合併成區段字串。"""
    if not missing_dates:
        return []
    idx = {d: i for i, d in enumerate(all_dates)}
    ms = sorted(missing_dates, key=lambda d: idx.get(d, 0))
    segs, start, prev = [], ms[0], ms[0]
    for d in ms[1:]:
        if idx.get(d, -9) == idx.get(prev, -9) + 1:
            prev = d
            continue
        segs.append((start, prev))
        start = prev = d
    segs.append((start, prev))
    out = []
    for a, b in segs:
        n = idx.get(b, 0) - idx.get(a, 0) + 1
        out.append(f"{a}" if a == b else f"{a}～{b}（{n} 個交易日）")
    return out


def _longest_streak(series, sign):
    """series=[(date, value_or_None)]（交易日序）；缺漏日中斷連續。回傳最長連買/連賣段。"""
    best = {'days': 0, 'start': None, 'end': None, 'total': 0}
    cur = {'days': 0, 'start': None, 'end': None, 'total': 0}
    for d, v in series:
        if v is not None and ((v > 0) if sign > 0 else (v < 0)):
            if cur['days'] == 0:
                cur = {'days': 0, 'start': d, 'end': d, 'total': 0}
            cur['days'] += 1
            cur['end'] = d
            cur['total'] += v
            if cur['days'] > best['days']:
                best = dict(cur)
        else:
            cur = {'days': 0, 'start': None, 'end': None, 'total': 0}
    return best if best['days'] else None


def _default_price_getter(symbol, start, end):
    from data_fetcher import DataSourceManager
    return DataSourceManager.get_history(symbol, '台股', start_date=start, end_date=end)


def _default_index_getter(start, end):
    import yfinance as yf
    return yf.Ticker('^TWII').history(start=start, end=end)


def _default_dividend_getter(symbol, start, end):
    """回傳 [(date, 金額), ...]；取不到資料丟例外（上層標示無資料）。"""
    import yfinance as yf
    last_err = None
    for suf in ('.TW', '.TWO'):
        try:
            s = yf.Ticker(f"{symbol}{suf}").dividends
            if s is None:
                continue
            out = []
            for ts, amt in s.items():
                d = _d(ts)
                if start < d <= end:
                    out.append((d, float(amt)))
            # 有歷史資料（即使區間內為空）就代表查到了
            if len(s) > 0:
                return out
        except Exception as e:
            last_err = e
    if last_err:
        raise last_err
    return []


def _norm_ohlcv(df):
    """DataFrame → {date: (open, high, low, close, volume_lots)}。"""
    out = {}
    if df is None or getattr(df, 'empty', True):
        return out
    for ts, row in df.iterrows():
        try:
            vals = (float(row['Open']), float(row['High']), float(row['Low']), float(row['Close']))
            vol = float(row.get('Volume', 0) or 0)
        except Exception:
            continue
        # 缺值（例如盤中未完成的當日列為 NaN）一律視為無資料，不補值
        if any(v != v or v <= 0 for v in vals):
            continue
        out[_d(ts)] = (*vals, (vol if vol == vol else 0.0) / 1000.0)
    return out


def _period_bounds(cal, last_date, today):
    """回傳 (start_date, gap_trading_days, window_days, fresh)。"""
    gap = None
    if last_date:
        gap = sum(1 for d in cal if last_date < d <= today)
    fresh = gap is None or gap > GAP_MID_MAX
    if fresh:
        upto = [d for d in cal if d <= today]
        start = upto[-(FRESH_LOOKBACK_DAYS + 1)] if len(upto) > FRESH_LOOKBACK_DAYS else (upto[0] if upto else today)
    else:
        start = max([d for d in cal if d <= last_date] or [last_date])
    window = [d for d in cal if start < d <= today]
    return start, gap, window, fresh


def build_period_change(symbol: str, last_date, today, *, db_path: str | None = None,
                        price_getter=None, index_getter=None, dividend_getter=None) -> dict:
    """
    區間變化摘要。last_date=None（從未分析）或間隔 > 60 交易日 → 從 60 個交易日前起算。
    所有數字由程式計算；缺漏只標示，不補值。
    """
    symbol = str(symbol)
    today = _d(today) or _dt.date.today().isoformat()
    last_date = _d(last_date)
    price_getter = price_getter or _default_price_getter
    index_getter = index_getter or _default_index_getter
    dividend_getter = dividend_getter or _default_dividend_getter
    missing = []

    conn = _sqlite3.connect(db_path or _default_db_path())
    try:
        cal = _trading_days(conn, today)
        if not cal:
            return {'available': False, 'symbol': symbol, 'end_date': today,
                    'missing': ['交易日曆無資料，無法計算區間變化']}
        start, gap, window, fresh = _period_bounds(cal, last_date, today)
        out = {'available': True, 'symbol': symbol, 'start_date': start, 'end_date': today,
               'last_date': last_date, 'gap_trading_days': gap, 'window_trading_days': len(window),
               'fresh': fresh}

        # ── 籌碼（chip_daily，單位：張）──
        rows = {}
        if window:
            q = ",".join("?" * len(window))
            for r in conn.execute(f"SELECT date, foreign_net, trust_net, dealer_net FROM chip_daily "
                                  f"WHERE symbol=? AND date IN ({q})", [symbol, *window]):
                rows[r[0]] = r
        chip_missing = [d for d in window if d not in rows or rows[d][1] is None]
        chip = {}
        for i, key in ((1, 'foreign'), (2, 'trust'), (3, 'dealer')):
            ser = [(d, (rows[d][i] if d in rows else None)) for d in window]
            vals = [v for _, v in ser if v is not None]
            chip[key] = {
                'sum': int(sum(vals)) if vals else None,
                'days_with_data': len(vals),
                'longest_buy': _longest_streak(ser, +1),
                'longest_sell': _longest_streak(ser, -1),
            }
        out['chip'] = chip
        if chip_missing:
            missing.append("籌碼無資料：" + "、".join(_segments(chip_missing, cal)))

        # ── 月營收（revenue_monthly）：期間內公布者（M 月營收約於 M+1 月 10 日前公布）──
        rev_rows = dict(conn.execute("SELECT revenue_month, revenue FROM revenue_monthly WHERE symbol=?",
                                     (symbol,)).fetchall())
    finally:
        conn.close()

    def _pub_date(ym):
        y, m = int(ym[:4]), int(ym[5:7])
        y2, m2 = (y + 1, 1) if m == 12 else (y, m + 1)
        return f"{y2:04d}-{m2:02d}-10"

    def _prev_month(ym, k=1):
        y, m = int(ym[:4]), int(ym[5:7]) - k
        while m <= 0:
            y, m = y - 1, m + 12
        return f"{y:04d}-{m:02d}"

    # 期間內「應公布」的月份
    expect = []
    y, m = int(start[:4]), int(start[5:7])
    for _ in range(36):
        ym = f"{y:04d}-{m:02d}"
        pd_ = _pub_date(ym)
        if pd_ > today:
            break
        if pd_ > start:
            expect.append(ym)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    # 往前補一個月：起點前一個月的營收也可能落在期間內公布
    pm = _prev_month(start[:7])
    if start < _pub_date(pm) <= today and pm not in expect:
        expect.insert(0, pm)
    revs = []
    for ym in expect:
        rv = rev_rows.get(ym)
        if rv is None:
            missing.append(f"{ym} 月營收無資料")
            continue
        ly, pv = rev_rows.get(_prev_month(ym, 12)), rev_rows.get(_prev_month(ym, 1))
        revs.append({'month': ym, 'revenue': rv,
                     'yoy_pct': round((rv / ly - 1) * 100, 1) if ly else None,
                     'mom_pct': round((rv / pv - 1) * 100, 1) if pv else None})
    out['revenue'] = revs

    # ── 價格：區間漲跌、最大回檔、跳空、爆量 ──
    fetch_from = (_dt.date.fromisoformat(start) - _dt.timedelta(days=45)).isoformat()
    fetch_to = (_dt.date.fromisoformat(today) + _dt.timedelta(days=1)).isoformat()
    price = {'available': False}
    events = {'gaps': [], 'volume_spikes': [], 'dividends': None}
    try:
        px = _norm_ohlcv(price_getter(symbol, fetch_from, fetch_to))
    except Exception as e:
        px = {}
        missing.append(f"個股價格取得失敗（{type(e).__name__}）")
    if px:
        dates = sorted(px)
        base = [d for d in dates if d <= start]
        inwin = [d for d in dates if start < d <= today]
        px_missing = [d for d in window if d not in px]
        if px_missing:
            missing.append("價格無資料：" + "、".join(_segments(px_missing, cal)))
        if base and inwin:
            c0, c1 = px[base[-1]][3], px[inwin[-1]][3]
            peak, mdd, mdd_peak, mdd_trough = c0, 0.0, None, None
            peak_d = base[-1]
            for d in inwin:
                c = px[d][3]
                if c > peak:
                    peak, peak_d = c, d
                dd = (c / peak - 1) * 100
                if dd < mdd:
                    mdd, mdd_peak, mdd_trough = dd, peak_d, d
            price = {'available': True, 'base_date': base[-1], 'base_close': round(c0, 2),
                     'end_date': inwin[-1], 'end_close': round(c1, 2),
                     'return_pct': round((c1 / c0 - 1) * 100, 2),
                     'max_drawdown_pct': round(mdd, 2),
                     'max_drawdown_from': mdd_peak, 'max_drawdown_to': mdd_trough}
            # 跳空缺口（開盤 > 前日高 / < 前日低）
            for i, d in enumerate(dates):
                if not (start < d <= today) or i == 0:
                    continue
                o, h, l, c, v = px[d]
                ph, pl = px[dates[i - 1]][1], px[dates[i - 1]][2]
                if o > ph:
                    events['gaps'].append({'date': d, 'type': '向上跳空', 'pct': round((o / ph - 1) * 100, 2)})
                elif o < pl:
                    events['gaps'].append({'date': d, 'type': '向下跳空', 'pct': round((o / pl - 1) * 100, 2)})
                # 爆量：量 > 前 20 日均量 × 2
                prev = [px[x][4] for x in dates[max(0, i - 20):i]]
                if len(prev) >= 20:
                    avg = sum(prev) / len(prev)
                    if avg > 0 and v > VOLUME_SPIKE_MULT * avg:
                        events['volume_spikes'].append({'date': d, 'volume_lots': int(v),
                                                        'ratio': round(v / avg, 1)})
            events['gaps'] = sorted(events['gaps'], key=lambda g: -abs(g['pct']))[:_MAX_EVENTS]
            events['volume_spikes'] = sorted(events['volume_spikes'], key=lambda g: -g['ratio'])[:_MAX_EVENTS]
        else:
            missing.append(f"{start}～{today} 價格無資料")
    elif not any('價格' in m for m in missing):
        missing.append(f"{start}～{today} 價格無資料")
    # 相對大盤
    if price.get('available'):
        try:
            ix = _norm_ohlcv(index_getter(fetch_from, fetch_to))
            ib = [d for d in sorted(ix) if d <= price['base_date']]
            ie = [d for d in sorted(ix) if d <= price['end_date']]
            if ib and ie and ie[-1] > ib[-1]:
                ir = (ix[ie[-1]][3] / ix[ib[-1]][3] - 1) * 100
                price['index_return_pct'] = round(ir, 2)
                price['relative_pct'] = round(price['return_pct'] - ir, 2)
            else:
                missing.append("加權指數同區間無資料，無法計算相對強弱")
        except Exception as e:
            missing.append(f"加權指數取得失敗（{type(e).__name__}），無法計算相對強弱")
    out['price'] = price
    # 除權息
    try:
        events['dividends'] = [{'date': d, 'amount': a} for d, a in (dividend_getter(symbol, start, today) or [])]
    except Exception as e:
        events['dividends'] = None
        missing.append(f"除權息資料無法取得（{type(e).__name__}）")
    out['events'] = events
    out['missing'] = missing
    return out


# ── 上次看法 ───────────────────────────────────────────────────────────
def extract_one_line_conclusion(text: str) -> str:
    """從 AI 判讀文字取出「一句話結論」；找不到就取第一個有內容的行。"""
    if not text:
        return ''
    lines = [ln.strip() for ln in str(text).splitlines()]
    for i, ln in enumerate(lines):
        if '一句話結論' in ln:
            after = _re.split(r'一句話結論[\s*#：:）)\]】]*', ln, maxsplit=1)
            tail = after[1].strip(' *：:') if len(after) > 1 else ''
            if tail:
                return tail[:200]
            for nxt in lines[i + 1:]:
                if nxt and not nxt.startswith('#'):
                    return _re.sub(r'^[-*>\d.\s]+', '', nxt).strip('* ')[:200]
    for ln in lines:
        if ln and not ln.startswith('#') and not ln.startswith('【'):
            return _re.sub(r'^[-*>\d.\s]+', '', ln).strip('* ')[:200]
    return ''


def get_previous_view(symbol: str, before_date, db_path: str | None = None) -> dict | None:
    """
    最近一次（早於 before_date 當天）的看法：analysis_history 的評級／總分，
    ai_interpretations 的一句話結論。都取不到回 None。
    """
    before = _d(before_date) or _dt.date.today().isoformat()
    conn = _sqlite3.connect(db_path or _default_db_path())
    try:
        h = conn.execute("SELECT analysis_date, recommendation, analysis_data FROM analysis_history "
                         "WHERE symbol=? AND substr(analysis_date,1,10) < ? "
                         "ORDER BY analysis_date DESC, id DESC LIMIT 1", (str(symbol), before)).fetchone()
        try:
            a = conn.execute("SELECT analysis_date, created_at, response, provider, model FROM ai_interpretations "
                             "WHERE symbol=? AND substr(COALESCE(analysis_date, created_at),1,10) < ? "
                             "ORDER BY COALESCE(analysis_date, created_at) DESC, id DESC LIMIT 1",
                             (str(symbol), before)).fetchone()
        except _sqlite3.OperationalError:
            a = None
    finally:
        conn.close()
    if not h and not a:
        return None
    view = {'grade': None, 'score': None, 'conclusion': None, 'date': None,
            'grade_date': None, 'ai_date': None, 'ai_source': None}
    if h:
        view['grade_date'] = _d(h[0])
        try:
            data = json.loads(h[2]) if h[2] else {}
        except Exception:
            data = {}
        dm = (data.get('decision_matrix') or {}) if isinstance(data, dict) else {}
        view['grade'] = dm.get('scenario')
        view['score'] = _num(dm.get('score'))
        if not view['grade'] and h[1] and '|' in str(h[1]):
            parts = str(h[1]).split('|')
            view['grade'] = parts[4].strip() if len(parts) > 4 else None
    if a:
        view['ai_date'] = _d(a[0] or a[1])
        view['conclusion'] = extract_one_line_conclusion(a[2]) or None
        view['ai_source'] = f"{a[3]}/{a[4]}" if a[3] else None
    view['date'] = max(d for d in (view['grade_date'], view['ai_date']) if d)
    if not view['grade'] and view['score'] is None and not view['conclusion']:
        return None
    return view


def build_history_context(symbol: str, today, *, db_path: str | None = None, **getters) -> dict:
    """
    依間隔決定要帶入給 AI 的內容（8-1 第 3 點）：
      ≤ 20 交易日：區間摘要 + 上次看法（評級、總分、結論）
      21～60：區間摘要 + 上次看法（只給結論）+ 參考價值有限註記
      > 60 或從未分析：區間摘要（從 60 個交易日前起算），不帶上次看法
    """
    today = _d(today) or _dt.date.today().isoformat()
    prev = get_previous_view(symbol, today, db_path=db_path)
    last_date = prev['date'] if prev else None
    period = build_period_change(symbol, last_date, today, db_path=db_path, **getters)
    gap = period.get('gap_trading_days')
    if prev is None or gap is None or gap > GAP_MID_MAX:
        branch, shown = 'fresh', None
    elif gap <= GAP_RECENT_MAX:
        branch = 'recent'
        shown = {k: prev.get(k) for k in ('date', 'grade', 'score', 'conclusion')}
    else:
        branch = 'mid'
        shown = {'date': prev.get('date'), 'conclusion': prev.get('conclusion')}
        if not shown['conclusion']:
            shown = None
    return {'symbol': str(symbol), 'today': today, 'branch': branch, 'gap_trading_days': gap,
            'previous': shown, 'included_previous': shown is not None,
            'start_date': period.get('start_date'), 'period': period}


def _fmt_lots(x):
    return '—' if x is None else f"{int(x):+,} 張"


def format_period_change_md(p: dict) -> str:
    if not p:
        return ''
    if not p.get('available'):
        return "\n".join(f"- {m}" for m in (p.get('missing') or ['區間變化無法計算']))
    L = []
    gap = p.get('gap_trading_days')
    head = f"- 區間：{p.get('start_date')} → {p.get('end_date')}（{p.get('window_trading_days')} 個交易日）"
    if gap is None:
        head += "；從未分析過，自 60 個交易日前起算"
    elif p.get('fresh'):
        head += f"；距上次分析 {gap} 個交易日（> 60），改自 60 個交易日前起算"
    else:
        head += f"；距上次分析 {gap} 個交易日"
    L.append(head)
    pr = p.get('price') or {}
    if pr.get('available'):
        s = f"- 區間漲跌幅：{pr['return_pct']:+.2f}%（{pr['base_close']} → {pr['end_close']}）"
        if pr.get('index_return_pct') is not None:
            s += f"；加權指數 {pr['index_return_pct']:+.2f}%，相對大盤 {pr['relative_pct']:+.2f} 個百分點"
        L.append(s)
        if pr.get('max_drawdown_to'):
            L.append(f"- 最大回檔：{pr['max_drawdown_pct']:.2f}%（{pr['max_drawdown_from']} 高點 → "
                     f"{pr['max_drawdown_to']}）")
        else:
            L.append("- 最大回檔：0%（區間內未自高點回落）")
    ch = p.get('chip') or {}
    names = {'foreign': '外資', 'trust': '投信', 'dealer': '自營商'}
    for k, nm in names.items():
        c = ch.get(k) or {}
        if c.get('sum') is None:
            continue
        s = f"- {nm}區間累計：{_fmt_lots(c['sum'])}"
        lb, ls = c.get('longest_buy'), c.get('longest_sell')
        def _span(x):
            return x['start'] if x['start'] == x['end'] else f"{x['start']}～{x['end']}"
        if lb:
            s += f"；最長連買 {lb['days']} 日（{_span(lb)}，{_fmt_lots(lb['total'])}）"
        if ls:
            s += f"；最長連賣 {ls['days']} 日（{_span(ls)}，{_fmt_lots(ls['total'])}）"
        L.append(s)
    for r in p.get('revenue') or []:
        yoy = '—' if r.get('yoy_pct') is None else f"{r['yoy_pct']:+.1f}%"
        mom = '—' if r.get('mom_pct') is None else f"{r['mom_pct']:+.1f}%"
        L.append(f"- 月營收 {r['month']}：YoY {yoy}、MoM {mom}")
    if not p.get('revenue'):
        L.append("- 月營收：期間內無公布資料")
    ev = p.get('events') or {}
    if ev.get('dividends'):
        L.append("- 除權息：" + "、".join(f"{x['date']}（{x['amount']:.2f} 元）" for x in ev['dividends']))
    elif ev.get('dividends') == []:
        L.append("- 除權息：期間內無")
    if ev.get('gaps'):
        L.append("- 跳空缺口：" + "、".join(f"{g['date']} {g['type']} {g['pct']:+.2f}%" for g in ev['gaps']))
    if ev.get('volume_spikes'):
        L.append("- 爆量日（> 20 日均量 2 倍）：" + "、".join(
            f"{v['date']}（{v['volume_lots']:,} 張，{v['ratio']} 倍）" for v in ev['volume_spikes']))
    for m in p.get('missing') or []:
        L.append(f"- 資料缺漏：{m}")
    return "\n".join(L)


def format_previous_md(history: dict) -> str:
    prev = (history or {}).get('previous')
    if not prev:
        return ''
    L = []
    if history.get('branch') == 'mid':
        L.append(f"- 註：此為 {history.get('gap_trading_days')} 個交易日前的看法，參考價值有限")
    if prev.get('grade'):
        L.append(f"- 評級：{prev['grade']}")
    if prev.get('score') is not None:
        L.append(f"- 總分：{prev['score']:.0f}")
    if prev.get('conclusion'):
        L.append(f"- AI 判讀結論：{prev['conclusion']}")
    return "\n".join(L)
