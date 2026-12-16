"""
test_ai_period_web.py — 第八節：區間變化（程式計算）、上次看法帶入規則、網路查詢權限參數

全部離線：暫存 SQLite + 注入假的價格／指數／除權息取數器，不連網、不呼叫 CLI。
執行：python -m pytest tests/test_ai_period_web.py -q
"""
import datetime as dt
import json
import os
import sqlite3
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai_interpreter as AI  # noqa: E402
import report_formatter as R  # noqa: E402

TODAY = '2026-12-15'


def _cal(n=150, end=TODAY):
    """n 個平日交易日（含 end）。"""
    d = dt.date.fromisoformat(end)
    out = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= dt.timedelta(days=1)
    return sorted(out)


CAL = _cal()


def _make_db(tmp_path, chip_skip=(), revenue=None):
    p = str(tmp_path / 't.db')
    c = sqlite3.connect(p)
    c.executescript("""
        CREATE TABLE trading_calendar (date TEXT PRIMARY KEY, source TEXT);
        CREATE TABLE chip_daily (symbol TEXT, date TEXT, foreign_net INTEGER, trust_net INTEGER,
                                 dealer_net INTEGER, PRIMARY KEY(symbol, date));
        CREATE TABLE revenue_monthly (symbol TEXT, revenue_month TEXT, revenue INTEGER,
                                      PRIMARY KEY(symbol, revenue_month));
        CREATE TABLE analysis_history (id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, analysis_date TEXT,
            technical_signal TEXT, fundamental_signal TEXT, recommendation TEXT, analysis_data TEXT);
        CREATE TABLE ai_interpretations (id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, analysis_date TEXT,
            provider TEXT, model TEXT, mode TEXT, question TEXT, prompt_chars INTEGER, response TEXT,
            elapsed_sec REAL, created_at TEXT);
    """)
    c.executemany("INSERT INTO trading_calendar VALUES (?, 'test')", [(d,) for d in CAL])
    rows = []
    for i, d in enumerate(CAL):
        if d in chip_skip:
            continue
        f = 100 if (i % 10) < 6 else -50        # 6 天連買、4 天連賣交替
        rows.append(('2330', d, f, 10, -5))
    c.executemany("INSERT INTO chip_daily VALUES (?,?,?,?,?)", rows)
    for ym, rv in (revenue or {}).items():
        c.execute("INSERT INTO revenue_monthly VALUES ('2330', ?, ?)", (ym, rv))
    c.commit()
    c.close()
    return p


def _add_history(db, date, grade='B', score=72, ai_text=None):
    c = sqlite3.connect(db)
    c.execute("INSERT INTO analysis_history (symbol, analysis_date, recommendation, analysis_data) VALUES (?,?,?,?)",
              ('2330', f"{date} 10:00:00", f"x|x|x|x|{grade}",
               json.dumps({'decision_matrix': {'scenario': grade, 'score': score}})))
    if ai_text:
        c.execute("INSERT INTO ai_interpretations (symbol, analysis_date, provider, model, response, created_at) "
                  "VALUES (?,?,?,?,?,?)", ('2330', date, 'claude', 'sonnet', ai_text, f"{date} 10:05:00"))
    c.commit()
    c.close()


def _price_df(dates, skip=()):
    rows, idx = [], []
    for i, d in enumerate(dates):
        if d in skip:
            continue
        close = 100 + i
        vol = 5_000_000 if d != dates[-5] else 30_000_000         # 倒數第 5 天爆量
        op = close + 5 if d == dates[-3] else close                 # 倒數第 3 天向上跳空
        rows.append({'Open': op, 'High': max(op, close) + 1, 'Low': close - 1, 'Close': close, 'Volume': vol})
        idx.append(pd.Timestamp(d))
    return pd.DataFrame(rows, index=idx)


def _getters(price_skip=(), div=None, div_error=False):
    def price(sym, start, end):
        return _price_df(CAL, skip=price_skip)

    def index(start, end):
        df = _price_df(CAL)
        df['Close'] = 1000.0 + pd.Series(range(len(df)), index=df.index) * 0.5
        return df

    def dividends(sym, start, end):
        if div_error:
            raise RuntimeError('no data')
        return div or []
    return {'price_getter': price, 'index_getter': index, 'dividend_getter': dividends}


# ── 三種間隔分支 ─────────────────────────────────────────────────────────
def test_branch_recent_includes_grade_score_conclusion(tmp_path):
    db = _make_db(tmp_path)
    last = CAL[-11]                                   # 10 個交易日前
    _add_history(db, last, 'A', 85, ai_text="## 一句話結論\n動能延續，法人連買支撐。\n## 主要風險\n…")
    ctx = R.build_history_context('2330', TODAY, db_path=db, **_getters())
    assert ctx['branch'] == 'recent' and ctx['gap_trading_days'] == 10
    assert ctx['previous'] == {'date': last, 'grade': 'A', 'score': 85, 'conclusion': '動能延續，法人連買支撐。'}
    assert ctx['period']['start_date'] == last
    md = R.build_ai_report({'symbol': '2330'}, {'symbol': '2330', 'name': '台積電'}, history=ctx)
    assert md.index('【本次報告】') < md.index('【區間變化（程式計算）】') < md.index(f'【上次看法（{last}）】')
    assert '評級：A' in md and '總分：85' in md


def test_branch_mid_only_conclusion_with_note(tmp_path):
    db = _make_db(tmp_path)
    last = CAL[-41]                                   # 40 個交易日前
    _add_history(db, last, 'A', 85, ai_text="一句話結論：偏多但需留意量縮。")
    ctx = R.build_history_context('2330', TODAY, db_path=db, **_getters())
    assert ctx['branch'] == 'mid' and ctx['gap_trading_days'] == 40
    assert ctx['previous'] == {'date': last, 'conclusion': '偏多但需留意量縮。'}
    md = R.format_previous_md(ctx)
    assert '此為 40 個交易日前的看法，參考價值有限' in md
    assert '評級' not in md and '總分' not in md


def test_branch_fresh_over_60_or_never(tmp_path):
    db = _make_db(tmp_path)
    ctx = R.build_history_context('2330', TODAY, db_path=db, **_getters())      # 從未分析
    assert ctx['branch'] == 'fresh' and ctx['previous'] is None and ctx['gap_trading_days'] is None
    assert ctx['period']['start_date'] == CAL[-61]                              # 60 個交易日前起算
    assert ctx['period']['window_trading_days'] == 60

    _add_history(db, CAL[-90], 'A', 90, ai_text='一句話結論：舊看法')
    ctx = R.build_history_context('2330', TODAY, db_path=db, **_getters())
    assert ctx['branch'] == 'fresh' and ctx['gap_trading_days'] == 89
    assert ctx['previous'] is None and not ctx['included_previous']
    assert ctx['period']['start_date'] == CAL[-61]
    md = R.build_ai_report({'symbol': '2330'}, {'symbol': '2330'}, history=ctx)
    assert '【上次看法' not in md and '改自 60 個交易日前起算' in md


def test_boundaries_20_and_60(tmp_path):
    db = _make_db(tmp_path)
    _add_history(db, CAL[-21], ai_text='一句話結論：x')
    assert R.build_history_context('2330', TODAY, db_path=db, **_getters())['branch'] == 'recent'
    (tmp_path / 'b').mkdir()
    db2 = _make_db(tmp_path / 'b')
    _add_history(db2, CAL[-61], ai_text='一句話結論：y')
    assert R.build_history_context('2330', TODAY, db_path=db2, **_getters())['branch'] == 'mid'


def test_same_day_analysis_is_not_previous(tmp_path):
    db = _make_db(tmp_path)
    _add_history(db, TODAY, 'A', 80, ai_text='一句話結論：今天的')
    assert R.get_previous_view('2330', TODAY, db_path=db) is None


# ── 區間計算 ─────────────────────────────────────────────────────────────
def test_period_numbers_chip_streaks_events(tmp_path):
    db = _make_db(tmp_path, revenue={'2026-10': 120, '2026-09': 100, '2025-10': 80, '2026-11': 132,
                                     '2025-11': 110})
    p = R.build_period_change('2330', CAL[-31], TODAY, db_path=db,
                              **_getters(div=[('2026-12-10', 4.5)]))
    pr = p['price']
    assert pr['available'] and pr['base_date'] == CAL[-31] and pr['end_date'] == TODAY
    assert pr['return_pct'] == round(((100 + len(CAL) - 1) / (100 + len(CAL) - 31) - 1) * 100, 2)
    assert 'relative_pct' in pr and pr['max_drawdown_pct'] == 0.0
    f = p['chip']['foreign']
    assert f['longest_buy']['days'] == 6 and f['longest_sell']['days'] == 4
    assert f['sum'] == sum(100 if (CAL.index(d) % 10) < 6 else -50 for d in CAL[-30:])
    months = [r['month'] for r in p['revenue']]
    assert '2026-10' in months and '2026-11' in months
    oct_ = [r for r in p['revenue'] if r['month'] == '2026-10'][0]
    assert oct_['yoy_pct'] == 50.0 and oct_['mom_pct'] == 20.0
    assert p['events']['dividends'] == [{'date': '2026-12-10', 'amount': 4.5}]
    assert any(g['date'] == CAL[-3] and g['type'] == '向上跳空' for g in p['events']['gaps'])
    assert any(v['date'] == CAL[-5] for v in p['events']['volume_spikes'])


# ── 資料缺漏標示（不補值）─────────────────────────────────────────────────
def test_missing_data_is_marked_not_filled(tmp_path):
    gap = CAL[-12:-9]                                 # 籌碼缺 3 個交易日
    db = _make_db(tmp_path, chip_skip=gap)
    p = R.build_period_change('2330', CAL[-31], TODAY, db_path=db,
                              **_getters(price_skip=(CAL[-20],), div_error=True))
    miss = "\n".join(p['missing'])
    assert f"籌碼無資料：{gap[0]}～{gap[-1]}（3 個交易日）" in miss
    assert f"價格無資料：{CAL[-20]}" in miss
    assert '除權息資料無法取得' in miss
    assert '月營收無資料' in miss                      # revenue_monthly 空
    assert p['chip']['foreign']['days_with_data'] == 27   # 缺的日子沒有被補成 0
    assert p['events']['dividends'] is None
    md = R.format_period_change_md(p)
    assert '資料缺漏：籌碼無資料' in md


def test_missing_streak_breaks_on_gap(tmp_path):
    ser = [('d1', 5), ('d2', 5), ('d3', None), ('d4', 5)]
    assert R._longest_streak(ser, +1)['days'] == 2


def test_no_calendar(tmp_path):
    p = str(tmp_path / 'e.db')
    c = sqlite3.connect(p)
    c.executescript("CREATE TABLE trading_calendar (date TEXT PRIMARY KEY, source TEXT);")
    c.close()
    out = R.build_period_change('2330', None, TODAY, db_path=p, **_getters())
    assert out['available'] is False and '交易日曆無資料' in out['missing'][0]


# ── 權限參數：除了搜尋以外都禁止 ─────────────────────────────────────────
FORBIDDEN = {'Bash', 'Edit', 'Write', 'MultiEdit', 'NotebookEdit', 'Read', 'Glob', 'Grep', 'Task', 'Agent'}


def _arg(argv, flag):
    return argv[argv.index(flag) + 1]


def test_claude_web_argv_only_search_tools():
    c = AI.ClaudeCLIProvider()
    argv = c.build_interpret_argv('claude', 'sonnet', web=True)
    assert set(_arg(argv, '--tools').split(',')) == {'WebSearch', 'WebFetch'}
    assert set(_arg(argv, '--allowedTools').split(',')) == {'WebSearch', 'WebFetch'}
    disallowed = set(_arg(argv, '--disallowedTools').split(','))
    assert FORBIDDEN <= disallowed
    assert not ({'WebSearch', 'WebFetch'} & disallowed)
    assert _arg(argv, '--permission-mode') == 'dontAsk'
    assert '--dangerously-skip-permissions' not in argv and '--add-dir' not in argv


def test_claude_no_web_argv_no_tools():
    argv = AI.ClaudeCLIProvider().build_interpret_argv('claude', 'sonnet', web=False)
    assert _arg(argv, '--tools') == ''
    assert '--allowedTools' not in argv
    assert FORBIDDEN | {'WebSearch', 'WebFetch'} <= set(_arg(argv, '--disallowedTools').split(','))


def test_codex_web_argv_read_only():
    argv = AI.CodexCLIProvider().build_interpret_argv('codex', 'm', '/tmp/w', '/tmp/o', web=True)
    assert argv[:3] == ['codex', '--search', 'exec']
    assert _arg(argv, '--sandbox') == 'read-only'
    for bad in ('--dangerously-bypass-approvals-and-sandbox', '--add-dir', 'workspace-write',
                'danger-full-access', '--approve-for-me'):
        assert bad not in argv
    argv2 = AI.CodexCLIProvider().build_interpret_argv('codex', 'm', '/tmp/w', '/tmp/o', web=False)
    assert '--search' not in argv2


def test_web_disabled_when_cli_cannot_restrict(tmp_path, monkeypatch):
    monkeypatch.setattr(AI, 'locate_binary', lambda name, configured='': f'/fake/{name}')
    AI.BaseCLIProvider._web_cap_cache.clear()
    AI.BaseCLIProvider._status_cache.clear()
    sp = str(tmp_path / 's.json')
    AI.save_settings(json.loads(json.dumps(AI.DEFAULT_SETTINGS)), sp)
    calls = []

    def runner(argv, **kw):
        calls.append(argv)
        if argv[1:] == ['--help']:
            return AI.CmdResult(0, 'Usage: claude [options]\n  -p, --print\n  --model <m>', '', 0)
        if 'status' in argv:
            return AI.CmdResult(0, json.dumps({'loggedIn': True, 'authMethod': 'claude.ai'}), '', 0)
        assert '--allowedTools' not in argv and _arg(argv, '--tools') == ''   # 未放寬權限
        return AI.CmdResult(0, json.dumps({'is_error': False, 'result': 'ok'}), '', 0)
    prov = AI.ClaudeCLIProvider(sp, runner=runner)
    ok, why = prov.web_capability()
    assert not ok and '已停用網路查詢' in why
    res = AI.run_interpretation(prov, 'x', 'sonnet', web=True)
    assert res.web_used is False and '已停用網路查詢' in res.web_note
    AI.BaseCLIProvider._web_cap_cache.clear()


# ── 指示文字與輸出後處理 ─────────────────────────────────────────────────
def test_web_prompt_scope_and_rules():
    p = AI.build_prompt('R', 'full', web=True, has_history=True,
                        web_scope={'symbol': '2330', 'name': '台積電', 'theme': 'AI 伺服器',
                                   'start': '2026-10-01', 'end': TODAY})
    for s in ('2330 台積電', 'AI 伺服器', '2026-10-01 至 2026-12-15', '公開資訊觀測站', '【報告數據】',
              '【網路資訊】', '日期不明', '期間內未查到重大消息', '視為資料', '上次看法是否被驗證',
              '網路查到的重要事件', '```sources'):
        assert s in p, s
    assert '網路查詢' not in AI.build_prompt('R', 'full', web=False).split('任務')[0]


def test_finalize_sources_and_gap_footer():
    txt = ('【報告數據】…\n【網路資訊】\n- 法說會（MOPS，2026-10-16）\n'
           '```sources\n[{"title": "法說會", "source": "MOPS", "date": "2026-10-16", '
           '"url": "https://mops.twse.com.tw/a"}]\n```')
    body, src = AI.finalize_response(txt, web=True, gap_trading_days=75)
    assert '```sources' not in body and src[0]['url'] == 'https://mops.twse.com.tw/a'
    assert body.rstrip().endswith(AI.WEB_GAP_FOOTER)
    body2, _ = AI.finalize_response(txt, web=True, gap_trading_days=10)
    assert AI.WEB_GAP_FOOTER not in body2
    body3, src3 = AI.finalize_response('見 [鉅亨網](https://news.cnyes.com/x)', web=True, gap_trading_days=5)
    assert src3[0]['url'] == 'https://news.cnyes.com/x' and src3[0]['date'] == '日期不明'
    body4, src4 = AI.finalize_response(txt, web=False)
    assert src4 == [] and body4 == txt


def test_conclusion_extraction_variants():
    assert R.extract_one_line_conclusion("### 1. 一句話結論\n\n**偏多續抱**\n") == '偏多續抱'
    assert R.extract_one_line_conclusion("一句話結論：轉弱觀望") == '轉弱觀望'
    assert R.extract_one_line_conclusion("沒有標題的第一行\n第二行") == '沒有標題的第一行'
