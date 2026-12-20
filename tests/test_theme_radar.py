"""題材雷達與共用分析快照的單元測試（不連網、不用真實資料庫、不 import main）。"""

import datetime
import json
import os
import sqlite3
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from webui import snapshot_service as S, theme_scan as TS, themes as T  # noqa: E402


@pytest.fixture
def db(tmp_path):
    p = str(tmp_path / 'w.db')
    con = sqlite3.connect(p)
    con.executescript("""
        CREATE TABLE watchlist (id INTEGER PRIMARY KEY, symbol TEXT UNIQUE, name TEXT, market TEXT,
                                added_date TEXT, notes TEXT, recommendation TEXT, last_analyzed TEXT DEFAULT '');
        CREATE TABLE analysis_history (id INTEGER PRIMARY KEY, symbol TEXT, analysis_date TEXT, technical_signal TEXT,
                                       fundamental_signal TEXT, recommendation TEXT, analysis_data TEXT);
        CREATE TABLE trading_calendar (date TEXT PRIMARY KEY, source TEXT);
        CREATE TABLE chip_daily (symbol TEXT, date TEXT, foreign_net INTEGER, PRIMARY KEY(symbol, date));
    """)
    con.commit()
    con.close()
    S.migrate(p)
    T.migrate(p)
    TS.migrate(p)
    return p


def fake_analyze(grade='B', score=66, delay=0.0, rec='偏多|情境|短線|時機|B'):
    def run(symbol, source, mode, path):
        if delay:
            time.sleep(delay)
        now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        con = sqlite3.connect(path)
        con.execute("INSERT INTO analysis_history (symbol, analysis_date, recommendation) VALUES (?, ?, ?)",
                    (symbol, now, rec))
        con.execute("UPDATE watchlist SET recommendation = ?, last_analyzed = ? WHERE symbol = ?", (rec, now, symbol))
        con.commit()
        con.close()
        result = {'symbol': symbol, 'name': '測試', 'current_price': 100.0, 'technical': {'ret_60d': 5.0},
                  'relative_strength': {'rs_score': 85}, 'volume_price': {'vol_ratio': 1.3},
                  'bias': {'bias_20': 4.0}, 'decision_matrix': {'score': score},
                  'huge_unused_series': list(range(1000))}
        verdict = {'grade': grade, 'score': score, 'grade_label': f'{grade} 級', 'overall_text': 'x'}
        S._store(symbol, result, verdict, source, mode, rec, {'r_signal': None}, None, path)
    return run


def _events_after(seq):
    return [e for e in S.events_since(seq)['events']]


# ── 快照：基本、force、事件 ─────────────────────────────────────────────
def test_ensure_snapshot_creates_then_reuses(db):
    S._runs.clear()
    s1 = S.ensure_snapshot('2330', source='theme_scan', path=db, _analyze=fake_analyze())
    assert s1['version'] == 1 and s1['source'] == 'theme_scan' and s1['valid_today']
    assert s1['stamp'].endswith('· 題材掃描')
    s2 = S.ensure_snapshot('2330', source='watchlist', path=db, _analyze=fake_analyze())
    assert s2['version'] == 1 and S._runs['2330'] == 1          # 今日有效 → 不重跑
    snap = S.get_snapshot('2330', with_result=True, path=db)
    assert 'huge_unused_series' not in snap['result']            # result_json 只存需要的欄位
    assert snap['verdict']['grade'] == 'B' and snap['grade'] == 'B'


def test_force_bumps_version_and_emits_event(db):
    seq = S.events_since(0)['seq']
    S.ensure_snapshot('2454', source='theme_scan', path=db, _analyze=fake_analyze('B'))
    s2 = S.ensure_snapshot('2454', force=True, source='report_page', path=db, _analyze=fake_analyze('A', 80))
    assert s2['version'] == 2 and s2['grade'] == 'A' and s2['source'] == 'report_page'
    evs = [e for e in _events_after(seq) if e['symbol'] == '2454']
    assert [e['version'] for e in evs] == [1, 2]
    assert evs[-1]['type'] == 'snapshot_updated' and evs[-1]['generated_at'] == s2['generated_at']


def test_concurrent_calls_run_once(db):
    S._runs.clear()
    out = []
    slow = fake_analyze(delay=0.3)

    def call(src):
        out.append(S.ensure_snapshot('3017', force=True, source=src, path=db, _analyze=slow))
    ts = [threading.Thread(target=call, args=(s,)) for s in ('watchlist', 'theme_scan', 'stock_view')]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert S._runs['3017'] == 1
    assert {o['version'] for o in out} == {1}


def test_error_propagates_to_waiters_and_releases_lock(db):
    def boom(*a):
        time.sleep(0.2)
        raise RuntimeError('資料抓取失敗')
    errs = []

    def call():
        try:
            S.ensure_snapshot('9999', force=True, source='manual', path=db, _analyze=boom)
        except RuntimeError as e:
            errs.append(str(e))
    ts = [threading.Thread(target=call) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert errs == ['資料抓取失敗'] * 2
    s = S.ensure_snapshot('9999', source='manual', path=db, _analyze=fake_analyze())   # 鎖已釋放
    assert s['version'] == 1


def test_unknown_source_rejected(db):
    with pytest.raises(ValueError):
        S.ensure_snapshot('2330', source='legacy', path=db, _analyze=fake_analyze())


# ── 舊介面較新 → 過期 ────────────────────────────────────────────────────
def test_legacy_history_newer_marks_stale_and_reruns(db):
    S.ensure_snapshot('2382', source='theme_scan', path=db, _analyze=fake_analyze())
    later = (datetime.datetime.now() + datetime.timedelta(seconds=5)).strftime('%Y-%m-%d %H:%M:%S')
    con = sqlite3.connect(db)
    con.execute("INSERT INTO analysis_history (symbol, analysis_date) VALUES ('2382', ?)", (later,))
    con.commit()
    con.close()
    s = S.get_snapshot('2382', path=db)
    assert s['stale'] and s['stale_reason'] == S.STALE_LEGACY and not s['valid_today']
    S._runs.clear()
    s2 = S.ensure_snapshot('2382', source='stock_view', path=db, _analyze=fake_analyze())
    assert S._runs['2382'] == 1 and s2['version'] == 2 and not s2['stale']


def test_legacy_watchlist_scan_newer_marks_stale_and_touch_clears(db):
    con = sqlite3.connect(db)
    con.execute("INSERT INTO watchlist (symbol, name, recommendation) VALUES ('2345', '智邦', '')")
    con.commit()
    S.ensure_snapshot('2345', source='watchlist', path=db, _analyze=fake_analyze())
    later = (datetime.datetime.now() + datetime.timedelta(seconds=5)).strftime('%Y-%m-%d %H:%M:%S')
    con.execute("UPDATE watchlist SET last_analyzed = ? WHERE symbol = '2345'", (later,))   # 舊介面 Scan
    con.commit()
    con.close()
    assert S.get_snapshot('2345', path=db)['stale']
    S.touch_legacy_refs(['2345'], path=db)          # 新介面自己的批次寫回（RS 排名）不算舊介面
    assert not S.get_snapshot('2345', path=db)['stale']


def test_not_today_snapshot_is_rerun(db):
    S.ensure_snapshot('6669', source='theme_scan', path=db, _analyze=fake_analyze())
    con = sqlite3.connect(db)
    con.execute("UPDATE analysis_snapshot SET trading_date = '2000-01-03' WHERE symbol = '6669'")
    con.commit()
    con.close()
    s = S.get_snapshot('6669', path=db)
    assert not s['is_today'] and not s['valid_today']
    S._runs.clear()
    assert S.ensure_snapshot('6669', source='theme_scan', path=db, _analyze=fake_analyze())['version'] == 2
    assert S._runs['6669'] == 1


def test_current_trading_date_uses_calendar(db):
    con = sqlite3.connect(db)
    con.executemany("INSERT INTO trading_calendar (date) VALUES (?)", [('2026-12-11',), ('2026-12-14',)])
    con.commit()
    con.close()
    sat = datetime.date(2026, 12, 12)            # 週六 → 最近交易日
    assert S.current_trading_date(sat, db) == '2026-12-11'
    assert S.current_trading_date(datetime.date(2026, 12, 14), db) == '2026-12-14'
    # 平日、日曆尚未補到今天（盤中）→ 暫以今天為交易日
    assert S.current_trading_date(datetime.date(2026, 12, 15), db) == '2026-12-15'


def test_watchlist_summaries_prefer_snapshot_then_legacy(db):
    con = sqlite3.connect(db)
    con.executemany("INSERT INTO watchlist (symbol, name, recommendation, last_analyzed) VALUES (?, ?, ?, ?)",
                    [('1111', 'a', 'old|x|y|z|C', '2026-01-01 10:00:00'), ('2222', 'b', '', '')])
    con.commit()
    con.close()
    S.ensure_snapshot('1111', source='watchlist', path=db, _analyze=fake_analyze('B', 70, rec='new|x|y|z|B'))
    out = S.watchlist_summaries({'1111': {'last_analyzed': ''}, '2222': {'last_analyzed': ''}}, path=db)
    assert out['1111']['from'] == 'snapshot' and out['1111']['recommendation'] == 'new|x|y|z|B'
    assert out['1111']['quant_score'] == 70 and out['1111']['version'] == 1
    assert out['2222']['from'] == 'legacy' and out['2222']['version'] is None


def test_versions_and_get_many(db):
    S.ensure_snapshot('2330', source='theme_scan', path=db, _analyze=fake_analyze())
    S.ensure_snapshot('2330', force=True, source='manual', path=db, _analyze=fake_analyze())
    assert S.versions(['2330', '0000'], path=db) == {'2330': 2}
    many = S.get_many(['2330', '0000'], path=db)
    assert list(many) == ['2330'] and many['2330']['summary']['rs_score'] == 85


def test_ai_version_record(db):
    S.record_ai_version(7, '2330', 3, path=db)
    S.record_ai_version(8, '2330', 4, path=db)
    assert S.ai_versions('2330', path=db) == {7: 3, 8: 4}


def test_stamp_format():
    today = datetime.date.today().isoformat()
    assert S.stamp(f'{today} 14:30:05', 'theme_scan') == '14:30 · 題材掃描'
    assert S.stamp('2026-12-12 08:12:00', 'watchlist', today='2026-12-17') == '12/12 08:12 · 自選清單'


# ── 題材 CRUD ─────────────────────────────────────────────────────────
@pytest.fixture
def no_lookup(monkeypatch):
    names = {'2330': '台積電', '2454': '聯發科', '2049': '上銀'}
    monkeypatch.setattr(T, 'lookup_name', lambda s: names.get(s, ''))


def test_theme_crud_and_separation(db, no_lookup):
    con = sqlite3.connect(db)
    con.execute("INSERT INTO watchlist (symbol, name) VALUES ('2330', '台積電')")
    con.commit()
    con.close()
    tid = T.create_theme('晶圓代工', ['先進製程'], path=db)
    with pytest.raises(ValueError):
        T.create_theme('晶圓代工', path=db)
    d = T.get_theme(tid, db)
    sid = d['subs'][0]['id']
    assert T.add_member(tid, '2330', path=db)['in_master'] is True
    assert T.add_member(tid, '2330', sub_id=sid, path=db)['name'] == '台積電'    # 同檔可在不同子題材
    with pytest.raises(ValueError):
        T.add_member(tid, '2330', path=db)                                     # 同組不重複
    assert T.add_member(tid, '9999', path=db) == {'need_name': True, 'symbol': '9999'}
    r = T.add_member(tid, '9999', name='手動公司', path=db)
    assert r['in_master'] is False and r['name'] == '手動公司'
    with pytest.raises(ValueError):
        T.add_member(tid, '12', path=db)
    mem = T.membership(db)
    assert {m['sub'] for m in mem['2330']} == {None, '先進製程'}
    T.rename_theme(tid, '晶圓代工2', db)
    T.rename_sub(sid, '成熟製程', db)
    d = T.get_theme(tid, db)
    assert d['name'] == '晶圓代工2' and d['subs'][0]['name'] == '成熟製程' and d['symbols'] == ['2330', '9999']
    # 移除成分股、刪題材都不影響自選清單
    T.remove_member(d['members'][0]['id'], db)
    T.delete_theme(tid, db)
    con = sqlite3.connect(db)
    assert con.execute("SELECT COUNT(*) FROM watchlist").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM theme_member").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM theme_sub").fetchone()[0] == 0
    con.close()


def test_theme_reorder_and_sub_delete(db, no_lookup):
    a = T.create_theme('A', path=db)
    b = T.create_theme('B', path=db)
    T.reorder_themes([b, a], db)
    assert [t['name'] for t in T.list_themes(db)] == ['B', 'A']
    s1 = T.create_sub(a, 's1', db)
    s2 = T.create_sub(a, 's2', db)
    T.reorder_subs(a, [s2, s1], db)
    assert [s['name'] for s in T.get_theme(a, db)['subs']] == ['s2', 's1']
    T.add_member(a, '2454', sub_id=s1, path=db)
    T.delete_sub(s1, db)
    assert T.get_theme(a, db)['symbols'] == []


def test_concept_map_roundtrip(db, no_lookup):
    tid = T.create_theme('機器人', ['傳動'], path=db)
    sid = T.get_theme(tid, db)['subs'][0]['id']
    T.add_member(tid, '2049', sub_id=sid, path=db)
    data = T.export_concept_map(db)
    assert data['version'] == 1 and data['themes'][0]['sub_themes'][0]['constituents'][0]['code'] == '2049'
    again = T.import_concept_map(json.dumps(data), db)       # 重匯入不產生重複
    assert again == {'themes_added': 0, 'subs_added': 0, 'members_added': 0, 'members_skipped': 1}
    with pytest.raises(ValueError):
        T.import_concept_map({'nope': 1}, db)


# ── 匯入腳本 ──────────────────────────────────────────────────────────
def _make_source(path):
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE themes(id INTEGER PRIMARY KEY, key TEXT UNIQUE, name TEXT, sort INTEGER, is_custom INTEGER);
        CREATE TABLE sub_themes(id INTEGER PRIMARY KEY, theme_id INTEGER, key TEXT, name TEXT, sort INTEGER);
        CREATE TABLE constituents(id INTEGER PRIMARY KEY, theme_id INTEGER, sub_theme_id INTEGER,
                                  code TEXT, name TEXT, in_master INTEGER, sort INTEGER);
        INSERT INTO themes VALUES (1,'01_ai','AI/伺服器',0,0),(2,'18_robot','機器人',1,0),(5,'custom_x','功率元件',2,1);
        INSERT INTO sub_themes VALUES (1,2,'joint','傳動/關節核心',0),(2,2,'servo','伺服馬達',1);
        INSERT INTO constituents VALUES (1,1,NULL,'2382','廣達',1,0),(2,1,NULL,'6669','緯穎',1,1),
            (3,2,1,'2049','上銀',1,0),(4,2,1,'4576','大銀微系統',1,1),(5,2,2,'4576','大銀微系統',1,0),
            (6,5,NULL,'9999','手動',0,0);
    """)
    con.commit()
    con.close()


def test_import_script_dry_run_then_apply_idempotent(db, tmp_path, capsys):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'scripts'))
    import import_theme_radar as IMP
    src = str(tmp_path / 'app.db')
    _make_source(src)
    mtime = os.path.getmtime(src)
    assert IMP.main(['--dry-run', '--source', src, '--target', db]) == 0
    out = capsys.readouterr().out
    assert '題材：新增 3' in out and '子題材：新增 2' in out and '成分股：新增 6' in out
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM theme").fetchone()[0] == 0   # dry-run 不寫
    assert IMP.main(['--source', src, '--target', db, '--no-backup']) == 0
    out = capsys.readouterr().out
    assert '與來源比對：一致' in out and '成分股 6 筆' in out
    assert IMP.main(['--source', src, '--target', db, '--no-backup']) == 0     # 重跑
    out = capsys.readouterr().out
    assert '成分股：新增 0、更新 0、略過 6' in out and '成分股 6 筆' in out
    con = sqlite3.connect(db)
    assert con.execute("SELECT in_master FROM theme_member WHERE symbol = '9999'").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM theme_member WHERE symbol = '4576'").fetchone()[0] == 2
    con.close()
    assert os.path.getmtime(src) == mtime                     # 來源沒被修改


def test_import_script_backup(db, tmp_path, monkeypatch):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'scripts'))
    import import_theme_radar as IMP
    monkeypatch.setattr(IMP, 'PROJECT', str(tmp_path))
    dst = IMP.backup(db)
    assert os.path.exists(dst) and 'watchlist_v4_before_theme_radar_' in os.path.basename(dst)
    assert sqlite3.connect(dst).execute("SELECT COUNT(*) FROM analysis_snapshot").fetchone()[0] == 0


# ── 題材掃描：聚合、精選股、掃描流程 ──────────────────────────────────────
def test_pct_changes():
    assert TS._pct_changes([100, 110]) == {1: 10.0, 5: None, 20: None}
    closes = list(range(100, 125))
    ch = TS._pct_changes(closes)
    assert ch[1] == round((124 / 123 - 1) * 100, 2) and ch[20] == round((124 / 104 - 1) * 100, 2)


def test_aggregate_inst_and_diverge():
    rows = [{'symbol': 'a', 'ok': True, 'chg1': 1, 'chg5': 4, 'inst_ok': True, 'inst': -10},
            {'symbol': 'b', 'ok': True, 'chg1': -1, 'chg5': 2, 'inst_ok': True, 'inst': -5},
            {'symbol': 'c', 'ok': True, 'chg1': 2, 'chg5': 6, 'inst_ok': False, 'inst': None}]
    snaps = {'a': {'grade': 'A'}, 'b': {'grade': 'C'}}
    agg = TS.aggregate(rows, snaps, 5)
    assert agg['momentum'] == 4.0 and agg['inst_net'] == -100 and agg['inst_avail'] == 2
    assert agg['diverge'] is True and agg['up'] == 2 and agg['down'] == 1
    assert agg['strong_ratio'] == round(1 / 3, 3)
    assert TS.aggregate([], {}, 5)['momentum'] is None


def test_select_picks_full_and_near():
    base = {'ok': True, 'grade': 'A', 'rs': 90, 'inst': 500, 'cons_buy': 3, 'vol_ratio': 1.5,
            'bias': 5, 'diverge': False, 'chg5': 3}
    near = dict(base, symbol='n', vol_ratio=1.0)
    full, nr = TS.select_picks([dict(base, symbol='f'), near, dict(base, symbol='x', grade='C', rs=10)])
    assert [s['symbol'] for s in full] == ['f']
    assert [s['symbol'] for s in nr] == ['n'] and nr[0]['miss_label'] == '量能未增'


class _Job:
    def __init__(self):
        self.cancelled = False
        self.msgs = []

    def update(self, m=None, p=None):
        self.msgs.append(m)

    def check(self):
        pass


def test_theme_scan_reuses_today_snapshots_and_caches_rows(db, no_lookup):
    tid = T.create_theme('AI', path=db)
    for s in ('2330', '2454'):
        T.add_member(tid, s, path=db)
    S.ensure_snapshot('2330', source='watchlist', path=db, _analyze=fake_analyze())   # 已有今日報告
    calls = []

    def ensure(sym, **kw):
        calls.append(sym)
        return S.ensure_snapshot(sym, path=db, _analyze=fake_analyze(), **kw)

    def light(sym, snap):
        return {'symbol': sym, 'ok': True, 'chg1': 1.0, 'chg5': 2.0, 'chg20': 3.0, 'inst_ok': True, 'inst': 10,
                'rs': 85, 'vol_ratio': 1.3, 'bias': 4.0, 'cons_buy': 2, 'diverge': False}
    job = _Job()
    res = TS.scan(job, path=db, _ensure=ensure, _light=light, _prefetch=lambda syms: None)
    assert res['total'] == 2 and res['done'] == 2 and res['reused'] == 1 and res['status'] == 'done'
    assert S.get_snapshot('2330', path=db)['version'] == 1          # 沿用，不重跑
    assert S.get_snapshot('2454', path=db)['source'] == 'theme_scan'
    assert set(TS.cached_rows(db)) == {'2330', '2454'}
    assert any('其中 1 檔沿用今日已產生的分析報告' in (m or '') for m in job.msgs)
    assert TS.last_run(db)['reused'] == 1


def test_theme_scan_cancel_keeps_completed(db, no_lookup, monkeypatch):
    monkeypatch.setattr(TS, 'MAX_WORKERS', 1)
    tid = T.create_theme('AI', path=db)
    for s in ('2330', '2454', '2049'):
        T.add_member(tid, s, path=db)

    class CancelAfterFirst(_Job):
        def update(self, m=None, p=None):
            super().update(m, p)
            if m and m.startswith('1 / '):
                self.cancelled = True

    def light(sym, snap):
        return {'symbol': sym, 'ok': True, 'chg1': 1.0}
    job = CancelAfterFirst()
    res = TS.scan(job, path=db, _ensure=lambda sym, **kw: None, _light=light, _prefetch=lambda syms: None)
    assert res['status'] == 'cancelled' and res['cancelled'] and 1 <= res['done'] < 3
    assert len(TS.cached_rows(db)) == res['done']             # 已完成的保留
    assert TS.last_run(db)['status'] == 'cancelled'


def test_require_full_upgrades_scan_snapshot(db):
    S._runs.clear()
    S.ensure_snapshot('3231', source='theme_scan', path=db, _analyze=fake_analyze())
    assert S.get_snapshot('3231', path=db)['mode'] == 'scan'
    s = S.ensure_snapshot('3231', source='report_page', require_full=True, path=db, _analyze=fake_analyze())
    assert s['mode'] == 'full' and s['version'] == 2 and S._runs['3231'] == 2
    again = S.ensure_snapshot('3231', source='report_page', require_full=True, path=db, _analyze=fake_analyze())
    assert again['version'] == 2 and S._runs['3231'] == 2       # 已是完整版 → 不重跑
