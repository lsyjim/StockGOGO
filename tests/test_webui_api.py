"""新介面（webui）單元測試：不連網、不連富邦、不動真實資料庫。

涵蓋：db_safe 重試、族群資料表、代號解析、下單安全閘（webui_live_order_enabled／登入）、
舊介面偵測、設定檔、回測橋接（注入假價格）、js_api 包裝與導覽設定。
"""

import json
import os
import sqlite3
import sys
import time

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from webui import db_safe, groups, instance_lock, settings  # noqa: E402


# ── db_safe ──────────────────────────────────────────────────────────
def test_with_retry_recovers_from_busy():
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise sqlite3.OperationalError('database is locked')
        return 'ok'

    assert db_safe.with_retry(flaky, sleep=lambda s: None) == 'ok'
    assert len(calls) == 3


def test_with_retry_gives_up_with_db_busy_error():
    def always_locked():
        raise sqlite3.OperationalError('database is locked')

    with pytest.raises(db_safe.DbBusyError) as ei:
        db_safe.with_retry(always_locked, attempts=3, sleep=lambda s: None)
    assert '資料未寫入' in str(ei.value)


def test_with_retry_does_not_swallow_other_errors():
    def bad_sql():
        raise sqlite3.OperationalError('no such table: x')

    with pytest.raises(sqlite3.OperationalError):
        db_safe.with_retry(bad_sql, sleep=lambda s: None)


def test_run_write_is_atomic(tmp_path):
    p = str(tmp_path / 't.db')
    db_safe.run_write([("CREATE TABLE t (a INTEGER UNIQUE)", ())], p)
    with pytest.raises(sqlite3.IntegrityError):
        db_safe.run_write([("INSERT INTO t VALUES (1)", ()), ("INSERT INTO t VALUES (1)", ())], p)
    assert db_safe.query("SELECT COUNT(*) FROM t", (), p)[0][0] == 0   # 整筆 rollback


def test_connect_sets_busy_timeout(tmp_path):
    conn = db_safe.connect(str(tmp_path / 'x.db'))
    try:
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == int(db_safe.BUSY_TIMEOUT_SEC * 1000)
    finally:
        conn.close()


# ── 族群 ─────────────────────────────────────────────────────────────
@pytest.fixture
def gdb(tmp_path):
    p = str(tmp_path / 'g.db')
    db_safe.run_write([("CREATE TABLE watchlist (symbol TEXT PRIMARY KEY, name TEXT)", ()),
                       ("INSERT INTO watchlist VALUES ('2330', '台積電')", ()),
                       ("INSERT INTO watchlist VALUES ('2454', '聯發科')", ())], p)
    groups.migrate(p)
    groups.migrate(p)        # 冪等
    return p


def test_groups_crud_and_membership(gdb):
    gid = groups.create_group('AI 伺服器', gdb)
    assert groups.assign(['2330', '2454'], gid, gdb) == 2
    assert groups.list_groups(gdb) == [{'id': gid, 'name': 'AI 伺服器', 'sort_order': 0, 'count': 2}]
    groups.rename_group(gid, 'AI', gdb)
    assert groups.membership(gdb)['2330'] == {'group_id': gid, 'group_name': 'AI'}
    groups.assign(['2454'], None, gdb)
    assert '2454' not in groups.membership(gdb)
    groups.delete_group(gid, gdb)
    assert groups.list_groups(gdb) == [] and groups.membership(gdb) == {}


def test_groups_validation(gdb):
    groups.create_group('散熱', gdb)
    for bad in ('', '  ', '未分組', '全部', '散熱', 'x' * 31):
        with pytest.raises(ValueError):
            groups.create_group(bad, gdb)
    with pytest.raises(ValueError):
        groups.assign(['2330'], 999, gdb)


def test_groups_migration_leaves_watchlist_untouched(gdb):
    cols = [r[1] for r in db_safe.query("PRAGMA table_info(watchlist)", (), gdb)]
    assert cols == ['symbol', 'name']
    assert db_safe.query("SELECT COUNT(*) FROM watchlist", (), gdb)[0][0] == 2


# ── 代號解析（純函式；webui.watchlist 會延遲載入 main，故只在需要時 import）──────
def test_parse_codes():
    from webui.watchlist import parse_codes
    assert parse_codes("2330, 2454\n3017.TW 6488.TWO 2330") == ['2330', '2454', '3017', '6488']
    assert parse_codes('代號,名稱\n"2308",台達電\n00878,國泰永續') == ['2308', '00878']
    assert parse_codes('abcd 12') == []


# ── 設定 ─────────────────────────────────────────────────────────────
def test_live_order_default_false_and_strict_true(tmp_path):
    p = str(tmp_path / 's.json')
    assert settings.live_order_enabled(p) is False
    settings.ensure_file(p)
    written = json.load(open(p, encoding='utf-8'))
    assert written['webui_live_order_enabled'] is False and written.get('ai_price_usd_per_1m') == {}
    for v in ('true', 1, 'yes'):
        json.dump({'webui_live_order_enabled': v}, open(p, 'w'))
        assert settings.live_order_enabled(p) is False
    json.dump({'webui_live_order_enabled': True}, open(p, 'w'))
    assert settings.live_order_enabled(p) is True
    settings.ensure_file(p)          # 不覆寫既有檔
    assert settings.live_order_enabled(p) is True


# ── 下單安全閘（假 fubon_trading，不連券商）─────────────────────────────
class FakeTrader:
    is_logged_in = True

    def __init__(self):
        self.placed = []

    def place_order(self, **kw):
        self.placed.append(kw)
        return {'success': True, 'message': '', 'order_no': 'T1'}

    def cancel_order(self, no):
        return {'success': True, 'message': ''}


@pytest.fixture
def order_env(monkeypatch):
    from webui import order_bridge
    state = {'live': False, 'trader': None}
    fake_ft = type(sys)('fubon_trading')
    fake_ft.FUBON_SDK_AVAILABLE = True
    monkeypatch.setitem(sys.modules, 'fubon_trading', fake_ft)
    monkeypatch.setattr(order_bridge.settings, 'live_order_enabled', lambda path=None: state['live'])

    def set_trader(t):
        state['trader'] = t
        fake_ft._global_trader = t
    set_trader(None)
    order_bridge._pending.clear()
    return order_bridge, state, set_trader


ORDER = {'symbol': '2330', 'side': 'buy', 'price_type': '限價', 'price': '1000', 'quantity': '2',
         'time_in_force': '當日有效', 'market_type': '一般'}


def test_order_blocked_when_live_disabled(order_env):
    ob, state, set_trader = order_env
    tr = FakeTrader()
    set_trader(tr)
    pv = ob.preview(ORDER)
    assert pv['blocked'] == '新介面下單尚未啟用' and 'token' not in pv
    assert pv['shares'] == 2000 and pv['est_amount'] == 2_000_000
    assert ob.submit('anything')['success'] is False
    assert tr.placed == []


def test_order_blocked_when_not_logged_in(order_env):
    ob, state, _ = order_env
    state['live'] = True
    assert ob.preview(ORDER)['blocked'] == '尚未登入富邦'
    assert ob.status()['logged_in'] is False


def test_order_submit_flow_and_token_single_use(order_env):
    ob, state, set_trader = order_env
    state['live'] = True
    tr = FakeTrader()
    set_trader(tr)
    pv = ob.preview(ORDER)
    assert 'blocked' not in pv
    r = ob.submit(pv['token'])
    assert r == {'success': True, 'message': '', 'order_no': 'T1'}
    assert tr.placed[0]['quantity'] == 2000 and tr.placed[0]['action'] == 'buy'
    assert ob.submit(pv['token'])['success'] is False          # 一次性
    # 確認期間被關閉 → 送出時再次檢查
    pv2 = ob.preview(ORDER)
    state['live'] = False
    assert ob.submit(pv2['token'])['message'] == '新介面下單尚未啟用'
    assert len(tr.placed) == 1


def test_order_token_expires(order_env, monkeypatch):
    ob, state, set_trader = order_env
    state['live'] = True
    set_trader(FakeTrader())
    pv = ob.preview(ORDER)
    real = time.time
    monkeypatch.setattr(ob.time, 'time', lambda: real() + ob.TOKEN_TTL + 1)
    assert ob.submit(pv['token'])['success'] is False


def test_order_validation(order_env):
    ob, _, _ = order_env
    bad = [dict(ORDER, symbol='23;30'), dict(ORDER, side='short'), dict(ORDER, price=''),
           dict(ORDER, quantity='0'), dict(ORDER, market_type='盤中零股', quantity='1000'),
           dict(ORDER, price_type='停損')]
    for o in bad:
        with pytest.raises(ValueError):
            ob.preview(o)
    odd = ob.preview(dict(ORDER, market_type='盤中零股', quantity='300'))
    assert odd['shares'] == 300 and odd['unit'] == '股'


def test_order_status_never_exposes_credentials(order_env):
    ob, _, set_trader = order_env
    tr = FakeTrader()
    tr.password = 'secret-pw'
    tr.cert_path = '/x/cert.pfx'
    set_trader(tr)
    blob = json.dumps(ob.status(), ensure_ascii=False)
    assert 'secret-pw' not in blob and 'cert' not in blob.lower()


# ── 舊介面偵測 ─────────────────────────────────────────────────────────
def test_find_old_ui_processes(tmp_path):
    proj = str(tmp_path)
    procs = [
        (101, ['/opt/anaconda3/bin/python', 'main.py'], proj),                     # 舊介面
        (102, ['python3', '-u', os.path.join(proj, 'main.py')], '/'),             # 絕對路徑
        (103, ['python', 'main_web.py'], proj),                                    # 新介面
        (104, ['python', 'main.py'], '/other/project'),                            # 別的專案
        (105, ['/bin/zsh', 'main.py'], proj),                                      # 非 python
        (999, ['python', 'main.py'], proj),                                        # 自己
    ]
    found = instance_lock.find_old_ui_processes(lambda: iter(procs), self_pid=999, project_dir=proj)
    assert found == [101, 102]


def test_lock_file_acquire_release(tmp_path, monkeypatch):
    p = str(tmp_path / '.webui.lock')
    monkeypatch.setattr(instance_lock, 'find_old_ui_processes', lambda: [4321])
    info = instance_lock.acquire(p)
    assert info['old_ui_pids'] == [4321]
    assert instance_lock.OLD_UI_WARNING in info['warnings']
    assert instance_lock.OLD_UI_WARNING == "舊版介面也在執行中，建議只開一個，避免重複登入富邦與重複排程"
    assert instance_lock.read_lock(p)['pid'] == os.getpid()
    instance_lock.release(p)
    assert not os.path.exists(p)


def test_stale_lock_is_ignored(tmp_path, monkeypatch):
    p = str(tmp_path / '.webui.lock')
    json.dump({'pid': 2 ** 22 + 12345}, open(p, 'w'))       # 不存在的 PID
    monkeypatch.setattr(instance_lock, 'find_old_ui_processes', lambda: [])
    info = instance_lock.acquire(p)
    assert info['other_web'] is False and info['warnings'] == []


# ── 回測橋接（注入假價格，不連網）──────────────────────────────────────
class _Job:
    def update(self, *a, **k):
        pass

    def check(self):
        pass


def _fake_history(symbol, start, end):
    idx = pd.bdate_range('2023-01-02', periods=400)
    rng = np.random.default_rng(7)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.015, len(idx))))
    return pd.DataFrame({'Open': close, 'High': close * 1.01, 'Low': close * 0.99, 'Close': close,
                         'Volume': rng.integers(1_000_000, 5_000_000, len(idx))}, index=idx)


def test_backtest_uses_engine_metrics_unchanged():
    from backtesting import BacktestEngine
    from webui import backtest_bridge
    res = backtest_bridge.run(_Job(), '2330', '趨勢策略', '2023-01-01', '2024-07-01', '1,000,000',
                              history_fn=_fake_history)
    direct = BacktestEngine.backtest_trend_strategy(_fake_history(None, None, None),
                                                    slippage_pct=backtest_bridge.DEFAULT_SLIPPAGE)
    for k in ('total_return', 'annual_return', 'buy_hold_return', 'max_drawdown', 'sharpe_ratio', 'win_rate'):
        assert res['metrics'][k] == pytest.approx(direct[k], nan_ok=True)
    assert res['equity'][0]['value'] == pytest.approx(1_000_000 * direct['equity_curve'][0])
    assert min(d['value'] for d in res['drawdown']) == pytest.approx(direct['max_drawdown'], abs=0.01)
    assert res['trades'] is None and res['trades_note']


def test_backtest_input_validation():
    from webui import backtest_bridge
    with pytest.raises(ValueError):
        backtest_bridge.run(_Job(), '2330', '不存在策略', '2023-01-01', '2024-01-01', history_fn=_fake_history)
    with pytest.raises(ValueError):
        backtest_bridge.run(_Job(), '2330', '趨勢策略', '2024-01-01', '2023-01-01', history_fn=_fake_history)
    with pytest.raises(ValueError):
        backtest_bridge.run(_Job(), '2330', '趨勢策略', '2023-01-01', '2024-01-01', capital='-5',
                            history_fn=_fake_history)
    assert backtest_bridge.options()['strategies'] == ["趨勢策略", "動能策略", "通道策略", "均值回歸策略"]


# ── js_api 包裝 ───────────────────────────────────────────────────────
def test_api_wrapper_and_nav():
    from webui import api as api_mod
    from webui.api import WebApi
    a = WebApi({'warnings': [], 'old_ui_pids': [], 'other_web': False})
    r = a.job_status('nope-1')
    assert r['ok'] is True or r['ok'] is False                     # 不拋例外
    keys = [n['key'] for n in api_mod.NAV]
    assert {'overview', 'watchlist', 'report', 'backtest', 'order'} <= set(keys)
    assert all(not n['enabled'] for n in api_mod.NAV if n['key'] in ('auto_trader', 'settings', 'ai_settings'))
    # pywebview 會暴露公開屬性：內部狀態必須是底線開頭
    public_attrs = [k for k in vars(a) if not k.startswith('_')]
    assert public_attrs == []


def test_api_maps_errors_to_messages(monkeypatch):
    from webui.api import WebApi
    from webui import order_bridge
    a = WebApi({'warnings': [], 'old_ui_pids': [], 'other_web': False})
    r = a.order_preview({'symbol': ''})
    assert r == {'ok': False, 'error': '股票代號格式錯誤'}

    def busy(*a, **k):
        raise db_safe.DbBusyError('資料庫忙碌，資料未寫入')
    from webui import themes
    monkeypatch.setattr(themes, 'list_themes', busy)
    r = a.theme_list()
    assert r['ok'] is False and r['kind'] == 'db_busy'


def test_api_jobs_roundtrip():
    from webui.api import WebApi
    a = WebApi({'warnings': [], 'old_ui_pids': [], 'other_web': False})
    jid = a._jobs.start('t', lambda job, x: x * 2, 21, label='t')
    for _ in range(100):
        s = a.job_status(jid)['data']
        if s['status'] != 'running':
            break
        time.sleep(0.01)
    assert s['status'] == 'done' and s['result'] == 42


def test_api_start_quotes_passes_symbols(monkeypatch):
    from webui import market
    from webui.api import WebApi
    seen = {}

    def fake(symbols, job=None):
        seen['symbols'], seen['job'] = symbols, job
        return {'2330': {'close': 1.0}}
    monkeypatch.setattr(market, 'get_watchlist_quotes', fake)
    a = WebApi({'warnings': [], 'old_ui_pids': [], 'other_web': False})
    jid = a.start_quotes(['2330', 2454])['data']
    for _ in range(100):
        s = a.job_status(jid)['data']
        if s['status'] != 'running':
            break
        time.sleep(0.01)
    assert s['status'] == 'done', s
    assert seen['symbols'] == ['2330', '2454'] and seen['job'] is not None


# ── AI token 用量／成本 ────────────────────────────────────────────────
def test_parse_claude_usage_and_cost():
    import ai_interpreter as AI
    data = {'result': 'x', 'total_cost_usd': 0.0123,
            'usage': {'input_tokens': 100, 'output_tokens': 50, 'cache_read_input_tokens': 1000,
                      'cache_creation_input_tokens': 10},
            'modelUsage': {'claude-sonnet': {}}}
    u = AI.parse_claude_usage(data)
    assert u['input_tokens'] == 100 and u['output_tokens'] == 50
    assert u['cache_read_tokens'] == 1000 and u['cache_write_tokens'] == 10
    assert u['total_tokens'] == 1160 and u['cost_usd'] == pytest.approx(0.0123) and u['cost_source'] == 'cli'
    assert AI.parse_claude_usage({'result': 'x'}) is None


def test_parse_codex_usage_takes_last_total():
    import ai_interpreter as AI
    u = AI.parse_codex_usage("...\ntokens used\n12,345\n")
    assert u['total_tokens'] == 12345 and u['cost_usd'] is None
    assert AI.parse_codex_usage("tokens used: 10\nmore\ntokens used: 1,000")['total_tokens'] == 1000
    assert AI.parse_codex_usage("no usage here") is None


def test_run_interpretation_carries_usage_without_changing_text():
    import ai_interpreter as AI

    class Fake:
        key, label, bin_name = 'claude', 'Claude', 'claude'
        def get_status(self, force=False): return AI.StatusInfo(AI.READY)
        def web_capability(self): return True, ''
        def interpret(self, prompt, model, timeout, cancel, web=False):
            AI._set_last_usage(AI.parse_claude_usage({'total_cost_usd': 0.5, 'usage': {'input_tokens': 1, 'output_tokens': 2}}))
            return 'TEXT'

    class NoUsage(Fake):
        def interpret(self, prompt, model, timeout, cancel, web=False):
            return 'TEXT2'
    r = AI.run_interpretation(Fake(), 'p', '')
    assert r.text == 'TEXT' and r.usage['cost_usd'] == 0.5 and r.usage['total_tokens'] == 3
    r2 = AI.run_interpretation(NoUsage(), 'p', '')     # 前一次的用量不可殘留
    assert r2.text == 'TEXT2' and r2.usage is None


def test_usage_with_cost_estimates():
    from webui.ai_bridge import usage_with_cost
    assert usage_with_cost(None, 'claude', 'sonnet') is None
    cli = usage_with_cost({'total_tokens': 10, 'cost_usd': 0.02}, 'claude', 'sonnet', prices={})
    assert cli['cost_usd'] == 0.02 and 'CLI' in cli['cost_note']
    codex = {'input_tokens': None, 'output_tokens': None, 'total_tokens': 2_000_000, 'cost_usd': None}
    blended = usage_with_cost(codex, 'chatgpt', 'gpt-x', prices={'gpt-x': {'blended': 5}})
    assert blended['cost_usd'] == pytest.approx(10.0) and blended['cost_source'] == 'estimate'
    split = usage_with_cost({'input_tokens': 1_000_000, 'output_tokens': 100_000, 'total_tokens': 1_100_000, 'cost_usd': None},
                            'chatgpt', 'gpt-y', prices={'gpt-y': {'input': 2, 'output': 10}})
    assert split['cost_usd'] == pytest.approx(3.0)
    none = usage_with_cost(codex, 'chatgpt', 'gpt-z', prices={})
    assert none['cost_usd'] is None and '未設定' in none['cost_note']


def test_scan_progress_message_matches_old_ui_format():
    import inspect
    from webui import analysis
    src = inspect.getsource(analysis.scan_watchlist)
    assert 'f"刷新中：{done}/{total} ({r[\'symbol\']})"' in src
