"""自選清單資料：讀取、分類、新增、移除、所屬題材、忽略清單、CSV。

分類規則一律交給 main.py 既有函式（_stored_verdict、StockAnalysisApp._verdict_from_text），
這裡只把資料庫欄位拆成前端需要的欄位。

報告摘要（分數、評級、R、建議）一律透過 snapshot_service.watchlist_summaries 取得：
有有效快照用快照，沒有或舊介面較新時才用舊介面寫的 watchlist 欄位，並標示來源。
「所屬題材」來自題材雷達資料表（webui.themes），與自選清單分開存放。
舊的 watchlist_groups／watchlist_group_members 保留不刪，新介面不再使用。
"""

import csv
import datetime
import io
import json
import os
import re

from webui import PROJECT_DIR, db_safe, snapshot_service, themes
from webui.analysis import get_db, _main

MAX_STOCKS = 100          # 同舊介面 add_to_watchlist 的上限
IGNORE_PATH = os.path.join(PROJECT_DIR, 'ignore_list.json')


def _classify(m, row, rmap):
    symbol, name, market = row[0], row[1], row[2]
    recommendation = row[5] if len(row) > 5 else ''
    signal, scen_name, short_act, timing, verdict = '待分析', '', '', '', ''
    if recommendation and '|' in recommendation:
        parts = recommendation.split('|')
        signal = parts[0] if len(parts) > 0 else '待分析'
        scen_name = parts[1] if len(parts) > 1 else ''
        short_act = parts[2] if len(parts) > 2 else ''
        timing = parts[3] if len(parts) > 3 else ''
        verdict = m._stored_verdict(recommendation)
    elif recommendation:
        signal = recommendation
    if verdict not in ('A', 'B', 'C', 'SKIP', 'WAIT', 'SELL', 'X'):
        verdict = m.StockAnalysisApp._verdict_from_text(signal, scen_name, short_act)
    r = rmap.get(symbol)
    r_signal = (list(r) + [None])[0] if isinstance(r, (tuple, list)) else r
    return {
        'symbol': symbol, 'name': name or '', 'market': market or '台股',
        'industry': row[6] if len(row) > 6 else '',
        'quant_score': row[8] if len(row) > 8 else 0,
        'trend_status': row[9] if len(row) > 9 else '',
        'bias_20': row[11] if len(row) > 11 else 0,
        'last_analyzed': row[12] if len(row) > 12 else '',
        'added_date': row[3] if len(row) > 3 else '',
        'sort_order': row[7] if len(row) > 7 else 0,
        'signal': signal, 'scen_name': scen_name, 'short_act': short_act, 'timing': timing,
        'verdict': verdict, 'grade': verdict if verdict in ('A', 'B', 'C') else '',
        'is_skip': verdict == 'SKIP', 'is_sell': verdict == 'SELL',
        'r_signal': r_signal or '',
        'analyzed': bool(recommendation and recommendation != '待分析'),
    }


def watch_symbols():
    return {r[0] for r in db_safe.query("SELECT symbol FROM watchlist")}


def list_rows():
    m = _main()
    db = get_db()
    rows = db_safe.with_retry(db.get_all_stocks, order_by='sort_order')
    try:
        rmap = m.load_r_signal_map(db.db_name)
    except Exception:
        rmap = {}
    extra = {}
    try:
        for sym, rk, la in db_safe.query("SELECT symbol, rs_rank_60d, last_analyzed FROM watchlist"):
            extra[sym] = {'rs_rank_60d': rk, 'last_analyzed': la}
    except Exception:
        pass
    last_hist = {}
    try:
        for sym, d in db_safe.query("SELECT symbol, MAX(analysis_date) FROM analysis_history GROUP BY symbol"):
            last_hist[sym] = d
    except Exception:
        pass
    try:
        mem = themes.membership()
    except Exception:
        mem = {}
    legacy = {}
    for r in rows:
        c = _classify(m, r, rmap)
        c.update({k: v for k, v in (extra.get(c['symbol']) or {}).items() if v not in (None, '')})
        legacy[c['symbol']] = (r, c)
    summ = snapshot_service.watchlist_summaries({s: c for s, (r, c) in legacy.items()})
    out = []
    for sym, (r, c) in legacy.items():
        sm = summ.get(sym) or {}
        if sm.get('from') == 'snapshot':
            # 用快照的摘要重新分類（同一個 _classify，口徑與舊介面一致）
            r2 = list(r) + [None] * max(0, 13 - len(r))
            r2[5] = sm['recommendation']
            r2[8] = sm['quant_score']
            c = _classify(m, r2, {sym: sm['r_signal']})
            c.update({k: v for k, v in (extra.get(sym) or {}).items() if v not in (None, '')})
        c['report'] = {k: sm.get(k) for k in ('from', 'stamp', 'version', 'generated_at', 'is_today', 'stale', 'source')}
        c['last_report'] = last_hist.get(sym) or ''
        c['themes'] = mem.get(sym, [])
        out.append(c)
    return out


# ── 新增 / 匯入 ────────────────────────────────────────────────────────
_CODE_RE = re.compile(r'^[0-9A-Za-z]{4,6}$')


def parse_codes(text):
    """貼上文字或 CSV 內容 → 代號清單（去重、保留順序）。CSV 取每列第一個像代號的欄位。"""
    text = text or ''
    out, seen = [], set()
    for line in text.replace('\r', '\n').split('\n'):
        line = line.strip()
        if not line:
            continue
        try:
            cells = next(csv.reader([line]))
        except Exception:
            cells = [line]
        tokens = []
        for cell in cells:
            tokens.extend(re.split(r'[\s,，、;；\t]+', cell.strip()))
        for t in tokens:
            t = t.strip().strip('"\'').upper()
            if t.endswith('.TW'):
                t = t[:-3]
            elif t.endswith('.TWO'):
                t = t[:-4]
            if _CODE_RE.match(t) and any(ch.isdigit() for ch in t) and t not in seen:
                seen.add(t)
                out.append(t)
    return out


def resolve_query(q):
    """「2308」或「台達電」→ 代號。"""
    q = (q or '').strip()
    if not q:
        return None
    codes = parse_codes(q)
    if codes:
        return codes[0]
    try:
        import twstock
        for code, info in twstock.codes.items():
            if getattr(info, 'name', '') == q:
                return code
    except Exception:
        pass
    return None


def add_stocks(symbols):
    """新增自選股：與舊介面相同的 WatchlistDatabase.add_stock（舊介面也看得到）。"""
    from webui.market import stock_name
    db = get_db()
    added, dup, invalid, full = [], [], [], []
    count = db_safe.with_retry(db.get_stock_count)
    for s in symbols:
        s = str(s).strip().upper()
        if not s:
            continue
        name = stock_name(s)
        if not name and not s.isdigit():
            invalid.append(s)
            continue
        if count >= MAX_STOCKS:
            full.append(s)
            continue
        if db_safe.with_retry(db.add_stock, s, name, '台股'):
            added.append(s)
            count += 1
        else:
            dup.append(s)
    return {'added': added, 'duplicate': dup, 'invalid': invalid, 'over_limit': full, 'limit': MAX_STOCKS}


def remove_stocks(symbols):
    db = get_db()
    removed = []
    for s in symbols or []:
        db_safe.with_retry(db.remove_stock, str(s))
        removed.append(str(s))
    return {'removed': removed}


# ── 忽略清單（ignore_list.json，與 AutoTrader 存股黑名單同一個檔、同一格式）──
def load_ignore():
    try:
        with open(IGNORE_PATH, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, list):
            return {'symbols': [str(x) for x in data]}
        if isinstance(data, dict):
            data['symbols'] = [str(x) for x in data.get('symbols', [])]
            return data
    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"[WebUI] ignore_list.json 讀取失敗：{e}")
    return {'symbols': []}


def add_to_ignore(symbols):
    data = load_ignore()
    cur = data.get('symbols', [])
    new = [str(s) for s in symbols if str(s) not in cur]
    if not new:
        return {'added': [], 'total': len(cur)}
    data['symbols'] = cur + new
    data['updated_at'] = datetime.datetime.now().isoformat()
    data.setdefault('description', "存股黑名單 - 這些股票只看不動，不會被自動交易")
    tmp = IGNORE_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, IGNORE_PATH)
    return {'added': new, 'total': len(data['symbols'])}


# ── 匯出 ──────────────────────────────────────────────────────────────
def to_csv(rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(['代號', '名稱', '所屬題材', '產業', '評級', '方向位置分', '建議', '短線', 'R 軌', '上次分析'])
    for r in rows:
        w.writerow([r['symbol'], r['name'], '、'.join(f"{t['theme']}{'›' + t['sub'] if t.get('sub') else ''}" for t in r.get('themes') or []), r['industry'], r['verdict'],
                    r['quant_score'], r['signal'], r['short_act'], r['r_signal'],
                    r.get('last_analyzed') or r.get('last_report') or ''])
    return '﻿' + buf.getvalue()      # BOM：Excel 開啟中文不亂碼
