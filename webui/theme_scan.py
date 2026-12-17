"""題材掃描：成分股輕量指標（當日快取）＋ 題材聚合 ＋ 今日精選股。

指標定義見 docs/theme_radar_definitions.md。這裡的數字**只供題材雷達顯示**，
不參與任何評分；個股的評級／分數／訊號一律讀共用快照（snapshot_service）。

「重新掃描」做兩件事：
  a. 每檔成分股的輕量指標（1／5／20 日漲跌、RS、法人、量能、乖離）→ theme_scan_cache
  b. 沒有今日有效快照的成分股 → ensure_snapshot(source='theme_scan')；已有的直接沿用
"""

import datetime
import json
import statistics

from webui import db_safe, snapshot_service as S, themes as T
from webui.serialize import to_jsonable

LOOKBACKS = (1, 5, 20)
MAX_WORKERS = 6

# 今日精選股五因子（與舊題材工具的 PICKS 設定相同）
PICKS = {
    'grades': ('A', 'B'),
    'rs_min': 80,
    'inst_total_5d_min': 0,
    'cons_buy_min': 2,
    'vol_ratio_min': 1.2,
    'bias_max': 15.0,
    'top_n': 10,
    'w_rs': 0.4, 'w_inst': 0.2, 'w_vol': 0.2, 'w_mom': 0.2,
}
MISS_LABEL = {
    'grade': '評級未達 A/B',
    'rs': 'RS 未達 80',
    'inst': '法人買超不足',
    'vol': '量能未增',
    'bias': '乖離過大或背離',
}


def migrate(path=None):
    db_safe.run_write([
        ("""CREATE TABLE IF NOT EXISTS theme_scan_cache (
                symbol       TEXT PRIMARY KEY,
                trading_date TEXT,
                payload_json TEXT,
                updated_at   TEXT
            )""", ()),
        ("""CREATE TABLE IF NOT EXISTS theme_scan_run (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                trading_date TEXT,
                started_at  TEXT,
                finished_at TEXT,
                total       INTEGER,
                done        INTEGER,
                reused      INTEGER,
                failed      INTEGER,
                status      TEXT,
                note        TEXT
            )""", ()),
    ], path)


def _now():
    return datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')


# ── 單檔輕量指標 ──────────────────────────────────────────────────────
def _pct_changes(closes):
    """closes：由舊到新的收盤價 list → {1: %, 5: %, 20: %}（資料不足為 None）。"""
    out = {}
    for n in LOOKBACKS:
        if len(closes) > n and closes[-1 - n]:
            out[n] = round((closes[-1] / closes[-1 - n] - 1) * 100, 2)
        else:
            out[n] = None
    return out


def _closes(symbol):
    from data_fetcher import DataSourceManager
    df = DataSourceManager.get_history(str(symbol), '台股', period='3mo')
    if df is None or df.empty:
        return []
    return [float(x) for x in df['Close'].dropna().tolist()]


def _chip(symbol, path=None):
    """法人（張）：近 5 個交易日三大法人合計與各別累計、外資／投信連續買超天數。只讀 DB。"""
    from chip_data_manager import get_chip_manager
    from webui import db_path
    cm = get_chip_manager(path or db_path())
    rows = cm.get_daily_detail(str(symbol), days=5)
    have = [r for r in rows if not r['is_missing']]
    if not have:
        return {'inst_ok': False, 'inst': None, 'foreign_5d': None, 'trust_5d': None, 'dealer_5d': None,
                'fcons': 0, 'tcons': 0, 'cons_buy': 0, 'inst_missing': len(rows)}
    f = cm.get_consecutive_days(str(symbol), 'foreign').get('days', 0) or 0
    t = cm.get_consecutive_days(str(symbol), 'trust').get('days', 0) or 0
    s = lambda k: sum((r.get(k) or 0) for r in have)   # noqa: E731
    return {'inst_ok': True, 'inst': s('total_net'), 'foreign_5d': s('foreign_net'), 'trust_5d': s('trust_net'),
            'dealer_5d': s('dealer_net'), 'fcons': f, 'tcons': t,
            'cons_buy': max(f if f > 0 else 0, t if t > 0 else 0), 'inst_missing': len(rows) - len(have)}


def light_row(symbol, snap=None, closes_fn=None, chip_fn=None, path=None):
    """單檔輕量指標（不是報告）。snap：該檔快照（RS、量比、乖離取自快照的 summary）。"""
    sm = (snap or {}).get('summary') or {}
    bias = sm.get('bias_20_mr')
    if snap and 'bias_20_mr' not in sm:          # 較早產生的快照：從報告內容取
        full = S.get_snapshot(str(symbol), with_result=True, path=path) or {}
        bias = S.mr_bias(full.get('result'))
    closes = (closes_fn or _closes)(symbol)
    ch = _pct_changes(closes)
    chip = (chip_fn or _chip)(symbol, path)
    d5 = ch.get(5)
    inst = chip['inst']
    row = {
        'symbol': str(symbol),
        'price': closes[-1] if closes else sm.get('current_price'),
        'chg1': ch.get(1), 'chg5': d5, 'chg20': ch.get(20),
        'rs': round(sm['rs_score']) if sm.get('rs_score') is not None else None,
        'vol_ratio': round(sm['vol_ratio'], 2) if sm.get('vol_ratio') is not None else None,
        'bias': round(bias, 1) if bias is not None else None,
        **chip,
        'diverge': bool(chip['inst_ok'] and inst is not None and d5 is not None
                        and ((d5 > 0 and inst < 0) or (d5 < 0 and inst > 0))),
        'ok': bool(closes),
    }
    return to_jsonable(row)


def _put_rows(rows, trading_date, path=None):
    now = _now()
    db_safe.run_write([("INSERT OR REPLACE INTO theme_scan_cache (symbol, trading_date, payload_json, updated_at) "
                        "VALUES (?, ?, ?, ?)", (r['symbol'], trading_date, json.dumps(r, ensure_ascii=False), now))
                       for r in rows], path)


def cached_rows(path=None, trading_date=None):
    """當日快取的輕量指標 {symbol: row}（不是今日的不回傳）。"""
    td = trading_date or S.current_trading_date(path=path)
    out = {}
    for sym, payload, upd in db_safe.query(
            "SELECT symbol, payload_json, updated_at FROM theme_scan_cache WHERE trading_date = ?", (td,), path):
        try:
            r = json.loads(payload)
            r['updated_at'] = upd
            out[sym] = r
        except Exception:
            pass
    return out


def last_run(path=None):
    r = db_safe.query("SELECT trading_date, started_at, finished_at, total, done, reused, failed, status, note "
                      "FROM theme_scan_run ORDER BY id DESC LIMIT 1", (), path)
    if not r:
        return None
    k = ('trading_date', 'started_at', 'finished_at', 'total', 'done', 'reused', 'failed', 'status', 'note')
    d = dict(zip(k, r[0]))
    d['is_today'] = d['trading_date'] == S.current_trading_date(path=path)
    return d


# ── 掃描（背景工作）──────────────────────────────────────────────────────
def scan(job, symbols=None, path=None, _ensure=None, _light=None, _prefetch=None):
    """掃描全部（或指定）成分股。可取消；取消或額度不足時已完成的保留。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed
    syms = [str(s) for s in (symbols or T.all_symbols(path))]
    total = len(syms)
    td = S.current_trading_date(path=path)
    started = _now()
    if not total:
        return {'total': 0, 'done': 0, 'reused': 0, 'failed': 0, 'errors': []}
    job.update(f"0 / {total} · 批次預抓價格與補齊籌碼…", 0.02)
    note = None
    if _prefetch is not None:
        note = _prefetch(syms)
    else:
        from webui import analysis as A
        A.check_circuit()
        note = A.prefetch(syms, job=None).get('chip_note')
    job.check()

    before = S.get_many(syms, path)
    reused = {s for s, v in before.items() if v['valid_today']}
    done, failed, errors, rows = 0, 0, [], []
    stopped = None

    def one(sym):
        snap = None
        err = None
        try:
            snap = (_ensure or S.ensure_snapshot)(sym, force=False, source='theme_scan', mode='scan')
        except Exception as e:
            err = str(e)
        try:
            row = (_light or light_row)(sym, snap)
        except Exception as e:
            row = {'symbol': sym, 'ok': False}
            err = err or str(e)
        return sym, row, err

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        futs = [ex.submit(one, s) for s in syms]
        for fut in as_completed(futs):
            if job.cancelled or stopped:
                for f in futs:
                    f.cancel()
                break
            sym, row, err = fut.result()
            done += 1
            rows.append(row)
            if err:
                failed += 1
                errors.append(f"{sym}: {err}")
                if 'Yahoo Finance API' in err and '鎖定' in err:
                    stopped = f"Yahoo Finance 暫時鎖定，已停止掃描：{err}"
            if len(rows) >= 20:
                _put_rows(rows, td, path)
                rows = []
            job.update(f"{done} / {total} · 其中 {len(reused)} 檔沿用今日已產生的分析報告", 0.05 + 0.93 * done / total)
    if rows:
        _put_rows(rows, td, path)
    status = 'cancelled' if job.cancelled else ('stopped' if stopped else 'done')
    db_safe.run_write([("INSERT INTO theme_scan_run (trading_date, started_at, finished_at, total, done, reused, "
                        "failed, status, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (td, started, _now(), total, done, len(reused), failed, status,
                         '；'.join(x for x in (stopped, note) if x) or None))], path)
    return {'total': total, 'done': done, 'reused': len(reused), 'failed': failed, 'errors': errors[:30],
            'status': status, 'stopped_reason': stopped, 'chip_note': note, 'cancelled': job.cancelled}


# ── 聚合（只供顯示，不參與評分）───────────────────────────────────────────
def _grade(snap):
    if not snap:
        return None
    g = snap.get('grade')
    return 'SELL' if g == 'SELL' else g


def aggregate(rows, snaps, lookback=5):
    """一個題材（或子題材）的成分股輕量指標 → 題材層數字。"""
    ok = [r for r in rows if r.get('ok')]
    key = f'chg{lookback}'
    moms = [r[key] for r in ok if r.get(key) is not None]
    todays = [r['chg1'] for r in ok if r.get('chg1') is not None]
    insts = [r['inst'] for r in ok if r.get('inst_ok') and r.get('inst') is not None]
    ratio = (sum(1 for v in insts if v > 0) / len(insts)) if insts else 0.0
    inst_net = round((ratio * 2 - 1) * 100) if insts else 0
    graded = [_grade(snaps.get(r['symbol'])) for r in ok]
    strong = sum(1 for g in graded if g in ('A', 'B'))
    m = round(statistics.mean(moms), 2) if moms else None
    return {
        'momentum': m,
        'today': round(statistics.mean(todays), 2) if todays else None,
        'up': sum(1 for v in todays if v > 0), 'down': sum(1 for v in todays if v < 0),
        'inst_net': inst_net, 'inst_ratio': round(ratio, 3), 'inst_buy': sum(1 for v in insts if v > 0),
        'inst_avail': len(insts), 'inst_sum': sum(insts) if insts else None,
        'strong_ratio': round(strong / len(ok), 3) if ok else 0,
        'scanned': len(ok),
        'diverge': bool(m is not None and insts and ((m > 0 and inst_net < -20) or (m < 0 and inst_net > 20))),
    }


def overview(lookback=5, path=None):
    lookback = int(lookback) if int(lookback) in LOOKBACKS else 5
    themes = T.list_themes(path)
    members = T.theme_members(path)
    cache = cached_rows(path)
    all_syms = sorted({s for v in members.values() for s in v})
    snaps = S.get_many(all_syms, path)
    out = []
    for t in themes:
        syms = members.get(t['id'], [])
        rows = [cache[s] for s in syms if s in cache]
        agg = aggregate(rows, snaps, lookback)
        out.append({'id': t['id'], 'key': t['key'], 'name': t['name'], 'count': len(syms),
                    'is_custom': t['is_custom'], 'pending': not rows, **agg})
    real = [t for t in out if not t['pending'] and t['momentum'] is not None]
    kpi = {
        'strongest': max(real, key=lambda t: t['momentum'], default=None),
        'most_inst': max([t for t in real if t['inst_avail']], key=lambda t: (t['inst_net'], t['inst_sum'] or 0), default=None),
        'diverge_count': sum(1 for t in real if t['diverge']),
    }
    picks = top_picks(cache, snaps, path)
    reports_today = sum(1 for s in all_syms if (snaps.get(s) or {}).get('valid_today'))
    return to_jsonable({'lookback': lookback, 'themes': out, 'kpi': kpi, 'picks': picks,
                        'total_symbols': len(all_syms), 'total_rows': sum(t['member_rows'] for t in themes),
                        'scanned': len(cache), 'reports_today': reports_today,
                        'last_run': last_run(path), 'inst_date': _inst_date(path),
                        'trading_date': S.current_trading_date(path=path)})


def _inst_date(path=None):
    try:
        r = db_safe.query("SELECT MAX(date) FROM chip_daily WHERE foreign_net IS NOT NULL", (), path)
        return r[0][0] if r else None
    except Exception:
        return None


# ── 今日精選股（五因子全中 + 差一項）────────────────────────────────────────
def _checks(s, cfg=PICKS):
    inst = s.get('inst')
    return {
        'grade': s.get('grade') in cfg['grades'],
        'rs': (s.get('rs') or 0) >= cfg['rs_min'],
        'inst': inst is not None and inst > cfg['inst_total_5d_min'] and (s.get('cons_buy') or 0) >= cfg['cons_buy_min'],
        'vol': (s.get('vol_ratio') or 0) >= cfg['vol_ratio_min'],
        'bias': s.get('bias') is not None and abs(s['bias']) <= cfg['bias_max'] and not s.get('diverge', False),
    }


def _score(s, cfg=PICKS):
    inst = max(s.get('inst') or 0, 0)
    return ((s.get('rs') or 0) * cfg['w_rs']
            + min(inst / 2000.0, 100) * cfg['w_inst']
            + min((s.get('vol_ratio') or 0) * 30, 100) * cfg['w_vol']
            + max(s.get('chg5') or 0, 0) * 4 * cfg['w_mom'])


def select_picks(stocks, cfg=PICKS):
    """回 (full, near)：full＝五項全中，依綜合分取前 N；near＝四項中，附缺項說明。"""
    full, near = [], []
    for s in stocks:
        if not s.get('ok'):
            continue
        chk = _checks(s, cfg)
        n = sum(chk.values())
        if n == 5:
            full.append(s)
        elif n == 4:
            miss = next(k for k, v in chk.items() if not v)
            near.append({**s, 'miss': miss, 'miss_label': MISS_LABEL[miss]})
    full.sort(key=lambda s: _score(s, cfg), reverse=True)
    near.sort(key=lambda s: _score(s, cfg), reverse=True)
    return full[:cfg['top_n']], near


def _first_theme(path=None):
    mem = T.membership(path)
    return {s: v[0]['theme'] for s, v in mem.items() if v}, mem


def top_picks(cache, snaps, path=None):
    first, _ = _first_theme(path)
    names = dict(db_safe.query("SELECT symbol, name FROM theme_member GROUP BY symbol", (), path))
    stocks = []
    for sym, r in cache.items():
        snap = snaps.get(sym)
        if not snap or not snap.get('valid_today'):
            continue            # 評級一律讀今日快照
        stocks.append({**r, 'grade': _grade(snap), 'name': names.get(sym, ''), 'theme': first.get(sym, '')})
    full, near = select_picks(stocks)
    return {'full': full, 'near': near[:8], 'near_total': len(near)}


# ── 排行 ──────────────────────────────────────────────────────────────
def ranking(lookback=1, path=None):
    lookback = int(lookback) if int(lookback) in LOOKBACKS else 1
    key = f'chg{lookback}'
    cache = cached_rows(path)
    members = T.theme_members(path)
    themes = {t['id']: t for t in T.list_themes(path)}
    first, mem = _first_theme(path)
    names = dict(db_safe.query("SELECT symbol, name FROM theme_member GROUP BY symbol", (), path))
    trows = []
    for tid, syms in members.items():
        vals = [cache[s][key] for s in syms if s in cache and cache[s].get(key) is not None]
        if vals and tid in themes:
            trows.append({'id': tid, 'name': themes[tid]['name'], 'count': len(syms), 'avg': round(statistics.mean(vals), 2),
                          'n': len(vals)})
    trows.sort(key=lambda x: x['avg'], reverse=True)
    srows = [{'symbol': s, 'name': names.get(s, ''), 'theme': first.get(s, ''),
              'theme_id': (mem.get(s) or [{}])[0].get('theme_id'), 'chg': r[key]}
             for s, r in cache.items() if r.get(key) is not None]
    srows.sort(key=lambda x: x['chg'], reverse=True)
    return to_jsonable({'lookback': lookback, 'themes': trows, 'stocks': srows[:30],
                        'scanned': len(cache), 'last_run': last_run(path)})


def recommended(path=None):
    """推薦名單：題材成分股中快照評級為 A／B 的個股（直接讀快照）。"""
    syms = T.all_symbols(path)
    snaps = S.get_many(syms, path)
    first, _ = _first_theme(path)
    names = dict(db_safe.query("SELECT symbol, name FROM theme_member GROUP BY symbol", (), path))
    cache = cached_rows(path)
    out = []
    for s in syms:
        sn = snaps.get(s)
        if not sn or sn['grade'] not in ('A', 'B'):
            continue
        out.append({'symbol': s, 'name': names.get(s, ''), 'theme': first.get(s, ''), 'grade': sn['grade'],
                    'grade_label': (sn.get('verdict_brief') or {}).get('grade_label'),
                    'rs': (cache.get(s) or {}).get('rs') or (sn['summary'] or {}).get('rs_score'),
                    'stamp': sn['stamp'], 'version': sn['version'], 'valid_today': sn['valid_today'],
                    'stale': sn['stale']})
    out.sort(key=lambda x: (x['grade'] != 'A', -(x['rs'] or 0)))
    return to_jsonable(out)


def _short_act(snap):
    """快照的短線建議（recommendation 第 3 段，與自選清單「建議」欄相同來源）。"""
    rec = ((snap or {}).get('summary') or {}).get('recommendation') or ''
    parts = rec.split('|')
    return parts[2] if len(parts) >= 3 else ''


# ── 題材明細 ──────────────────────────────────────────────────────────
def detail(theme_id, lookback=5, path=None):
    lookback = int(lookback) if int(lookback) in LOOKBACKS else 5
    d = T.get_theme(theme_id, path)
    cache = cached_rows(path)
    snaps = S.get_many(d['symbols'], path)
    from webui.watchlist import watch_symbols
    watch = watch_symbols()

    def enrich(m):
        r = cache.get(m['symbol']) or {}
        sn = snaps.get(m['symbol'])
        return {**m, 'metrics': r or None, 'in_watchlist': m['symbol'] in watch,
                'snapshot': None if not sn else {k: sn.get(k) for k in (
                    'version', 'generated_at', 'source', 'source_label', 'stamp', 'is_today', 'stale',
                    'stale_reason', 'valid_today', 'grade', 'score', 'mode', 'verdict_brief')}
                | {'short_act': _short_act(sn)}}

    def agg_for(ms):
        rows = [cache[m['symbol']] for m in ms if m['symbol'] in cache]
        return aggregate(rows, snaps, lookback)
    subs = [{**s, 'members': [enrich(m) for m in s['members']], 'agg': agg_for(s['members'])} for s in d['subs']]
    direct = [enrich(m) for m in d['members']]
    allm = d['members'] + [m for s in d['subs'] for m in s['members']]
    head = agg_for(allm)
    return to_jsonable({'id': d['id'], 'key': d['key'], 'name': d['name'], 'is_custom': d['is_custom'],
                        'lookback': lookback, 'agg': head, 'count': len(d['symbols']),
                        'reports_today': sum(1 for s in d['symbols'] if (snaps.get(s) or {}).get('valid_today')),
                        'subs': subs, 'members': direct, 'last_run': last_run(path)})
