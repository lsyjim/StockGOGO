"""題材雷達的題材資料：題材、子題材、成分股（與自選清單完全分開）。

資料表（啟動時冪等建立，只新增不改既有資料表）：
  theme        (id, key UNIQUE, name, sort, is_custom, created_at, updated_at)
  theme_sub    (id, theme_id, key, name, sort)
  theme_member (id, theme_id, sub_id NULL, symbol, name, in_master, sort, added_at)
               同一檔股票可出現在多個題材或子題材；同一個（題材, 子題材）內不重複。

分離原則：
  - 不讀寫 watchlist、theme_map.json、watchlist.industry；刪除自選股不影響題材，反之亦然。
  - 舊的 watchlist_groups／watchlist_group_members 保留不刪，新介面不再使用。
"""

import datetime
import json
import re
import uuid

from webui import db_safe


def migrate(path=None):
    db_safe.run_write([
        ("""CREATE TABLE IF NOT EXISTS theme (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                key        TEXT NOT NULL UNIQUE,
                name       TEXT NOT NULL,
                sort       INTEGER DEFAULT 0,
                is_custom  INTEGER DEFAULT 0,
                created_at TEXT,
                updated_at TEXT
            )""", ()),
        ("""CREATE TABLE IF NOT EXISTS theme_sub (
                id       INTEGER PRIMARY KEY AUTOINCREMENT,
                theme_id INTEGER NOT NULL,
                key      TEXT NOT NULL,
                name     TEXT NOT NULL,
                sort     INTEGER DEFAULT 0,
                UNIQUE(theme_id, key)
            )""", ()),
        ("""CREATE TABLE IF NOT EXISTS theme_member (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                theme_id  INTEGER NOT NULL,
                sub_id    INTEGER,
                symbol    TEXT NOT NULL,
                name      TEXT,
                in_master INTEGER DEFAULT 1,
                sort      INTEGER DEFAULT 0,
                added_at  TEXT
            )""", ()),
        ("CREATE UNIQUE INDEX IF NOT EXISTS ux_theme_member ON theme_member(theme_id, IFNULL(sub_id, 0), symbol)", ()),
        ("CREATE INDEX IF NOT EXISTS ix_theme_member_symbol ON theme_member(symbol)", ()),
    ], path)


def _now():
    return datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _new_key(prefix):
    return f"{prefix}_{datetime.datetime.now():%Y%m%d%H%M%S}_{uuid.uuid4().hex[:6]}"


def _clean_name(name, what='題材'):
    name = (name or '').strip()
    if not name:
        raise ValueError(f'{what}名稱不可空白')
    if len(name) > 40:
        raise ValueError(f'{what}名稱太長（最多 40 字）')
    return name


# ── 讀取 ──────────────────────────────────────────────────────────────
def list_themes(path=None):
    rows = db_safe.query("""SELECT t.id, t.key, t.name, t.sort, t.is_custom,
                                   (SELECT COUNT(*) FROM theme_member m WHERE m.theme_id = t.id),
                                   (SELECT COUNT(DISTINCT symbol) FROM theme_member m WHERE m.theme_id = t.id)
                              FROM theme t ORDER BY t.sort, t.id""", (), path)
    return [{'id': r[0], 'key': r[1], 'name': r[2], 'sort': r[3], 'is_custom': bool(r[4]),
             'member_rows': r[5], 'count': r[6]} for r in rows]


def get_theme(theme_id, path=None):
    t = db_safe.query("SELECT id, key, name, sort, is_custom FROM theme WHERE id = ?", (int(theme_id),), path)
    if not t:
        raise ValueError('找不到這個題材（可能已被刪除）')
    t = t[0]
    subs = db_safe.query("SELECT id, key, name, sort FROM theme_sub WHERE theme_id = ? ORDER BY sort, id",
                         (t[0],), path)
    mems = db_safe.query("""SELECT id, sub_id, symbol, name, in_master, sort, added_at FROM theme_member
                             WHERE theme_id = ? ORDER BY sort, id""", (t[0],), path)

    def mem(r):
        return {'id': r[0], 'sub_id': r[1], 'symbol': r[2], 'name': r[3] or '', 'in_master': bool(r[4]),
                'sort': r[5], 'added_at': r[6]}
    members = [mem(r) for r in mems]
    return {
        'id': t[0], 'key': t[1], 'name': t[2], 'sort': t[3], 'is_custom': bool(t[4]),
        'subs': [{'id': s[0], 'key': s[1], 'name': s[2], 'sort': s[3],
                  'members': [m for m in members if m['sub_id'] == s[0]]} for s in subs],
        'members': [m for m in members if m['sub_id'] is None],
        'symbols': list(dict.fromkeys(m['symbol'] for m in members)),
    }


def all_symbols(path=None):
    return [r[0] for r in db_safe.query(
        """SELECT symbol FROM theme_member m JOIN theme t ON t.id = m.theme_id
            GROUP BY symbol ORDER BY MIN(t.sort), MIN(m.sort)""", (), path)]


def membership(path=None):
    """symbol -> [{'theme_id', 'theme', 'sub'}]（自選清單「所屬題材」標籤、個股彈窗用）。"""
    rows = db_safe.query("""SELECT m.symbol, t.id, t.name, s.name FROM theme_member m
                              JOIN theme t ON t.id = m.theme_id
                              LEFT JOIN theme_sub s ON s.id = m.sub_id
                             ORDER BY t.sort, t.id, s.sort""", (), path)
    out = {}
    for sym, tid, tname, sname in rows:
        out.setdefault(sym, []).append({'theme_id': tid, 'theme': tname, 'sub': sname})
    return out


def theme_members(path=None):
    """theme_id -> [symbol...]（去重），掃描聚合用。"""
    out = {}
    for tid, sym in db_safe.query("SELECT theme_id, symbol FROM theme_member ORDER BY sort, id", (), path):
        lst = out.setdefault(tid, [])
        if sym not in lst:
            lst.append(sym)
    return out


# ── 題材 CRUD ─────────────────────────────────────────────────────────
def create_theme(name, subs=None, path=None):
    name = _clean_name(name)
    if db_safe.query("SELECT 1 FROM theme WHERE name = ?", (name,), path):
        raise ValueError(f'已有同名題材「{name}」')
    now = _now()
    key = _new_key('custom')
    nxt = db_safe.query("SELECT COALESCE(MAX(sort), -1) + 1 FROM theme", (), path)[0][0]
    db_safe.run_write([("INSERT INTO theme (key, name, sort, is_custom, created_at, updated_at) VALUES (?, ?, ?, 1, ?, ?)",
                        (key, name, nxt, now, now))], path)
    tid = db_safe.query("SELECT id FROM theme WHERE key = ?", (key,), path)[0][0]
    for s in subs or []:
        if str(s).strip():
            create_sub(tid, s, path)
    return tid


def rename_theme(theme_id, name, path=None):
    name = _clean_name(name)
    if db_safe.query("SELECT 1 FROM theme WHERE name = ? AND id != ?", (name, int(theme_id)), path):
        raise ValueError(f'已有同名題材「{name}」')
    _require_theme(theme_id, path)
    db_safe.run_write([("UPDATE theme SET name = ?, updated_at = ? WHERE id = ?", (name, _now(), int(theme_id)))], path)
    return True


def delete_theme(theme_id, path=None):
    """刪除題材與其子題材、成分股（不影響自選清單）。"""
    _require_theme(theme_id, path)
    tid = int(theme_id)
    db_safe.run_write([("DELETE FROM theme_member WHERE theme_id = ?", (tid,)),
                       ("DELETE FROM theme_sub WHERE theme_id = ?", (tid,)),
                       ("DELETE FROM theme WHERE id = ?", (tid,))], path)
    return True


def reorder_themes(ids, path=None):
    ids = [int(i) for i in ids]
    now = _now()
    db_safe.run_write([("UPDATE theme SET sort = ?, updated_at = ? WHERE id = ?", (i, now, tid))
                       for i, tid in enumerate(ids)], path)
    return True


def _require_theme(theme_id, path=None):
    if not db_safe.query("SELECT 1 FROM theme WHERE id = ?", (int(theme_id),), path):
        raise ValueError('找不到這個題材（可能已被刪除）')


# ── 子題材 CRUD ───────────────────────────────────────────────────────
def create_sub(theme_id, name, path=None):
    name = _clean_name(name, '子題材')
    _require_theme(theme_id, path)
    tid = int(theme_id)
    if db_safe.query("SELECT 1 FROM theme_sub WHERE theme_id = ? AND name = ?", (tid, name), path):
        raise ValueError(f'這個題材已有子題材「{name}」')
    key = _new_key('sub')
    nxt = db_safe.query("SELECT COALESCE(MAX(sort), -1) + 1 FROM theme_sub WHERE theme_id = ?", (tid,), path)[0][0]
    db_safe.run_write([("INSERT INTO theme_sub (theme_id, key, name, sort) VALUES (?, ?, ?, ?)", (tid, key, name, nxt)),
                       ("UPDATE theme SET updated_at = ? WHERE id = ?", (_now(), tid))], path)
    return db_safe.query("SELECT id FROM theme_sub WHERE theme_id = ? AND key = ?", (tid, key), path)[0][0]


def rename_sub(sub_id, name, path=None):
    name = _clean_name(name, '子題材')
    r = db_safe.query("SELECT theme_id FROM theme_sub WHERE id = ?", (int(sub_id),), path)
    if not r:
        raise ValueError('找不到這個子題材')
    if db_safe.query("SELECT 1 FROM theme_sub WHERE theme_id = ? AND name = ? AND id != ?",
                     (r[0][0], name, int(sub_id)), path):
        raise ValueError(f'這個題材已有子題材「{name}」')
    db_safe.run_write([("UPDATE theme_sub SET name = ? WHERE id = ?", (name, int(sub_id))),
                       ("UPDATE theme SET updated_at = ? WHERE id = ?", (_now(), r[0][0]))], path)
    return True


def delete_sub(sub_id, path=None):
    """刪除子題材與其成分股。"""
    r = db_safe.query("SELECT theme_id FROM theme_sub WHERE id = ?", (int(sub_id),), path)
    if not r:
        raise ValueError('找不到這個子題材')
    db_safe.run_write([("DELETE FROM theme_member WHERE sub_id = ?", (int(sub_id),)),
                       ("DELETE FROM theme_sub WHERE id = ?", (int(sub_id),)),
                       ("UPDATE theme SET updated_at = ? WHERE id = ?", (_now(), r[0][0]))], path)
    return True


def reorder_subs(theme_id, ids, path=None):
    tid = int(theme_id)
    db_safe.run_write([("UPDATE theme_sub SET sort = ? WHERE id = ? AND theme_id = ?", (i, int(sid), tid))
                       for i, sid in enumerate(ids)], path)
    return True


# ── 成分股 ────────────────────────────────────────────────────────────
_CODE_RE = re.compile(r'^[0-9A-Za-z]{4,6}$')


def lookup_name(symbol):
    """母清單查名：twstock（離線）→ IndustryProvider 官方全市場行情（含名稱，1 天快取）。查不到回 ''。"""
    symbol = str(symbol).strip().upper()
    try:
        import twstock
        c = twstock.codes.get(symbol)
        if c and c.name:
            return c.name
    except Exception:
        pass
    try:
        from industry_provider import IndustryProvider
        q = (IndustryProvider._get_quotes() or {}).get(symbol) or {}
        return str(q.get('name') or '')
    except Exception:
        return ''


def add_member(theme_id, symbol, sub_id=None, name=None, path=None):
    """加入成分股。母清單查得到 → 自動帶名稱（in_master=1）；查不到 → 需手動名稱（in_master=0）。"""
    symbol = str(symbol or '').strip().upper()
    if not _CODE_RE.match(symbol):
        raise ValueError('股票代號格式不正確（4–6 碼英數）')
    _require_theme(theme_id, path)
    tid = int(theme_id)
    sid = int(sub_id) if sub_id not in (None, '', 0, '0') else None
    if sid is not None and not db_safe.query("SELECT 1 FROM theme_sub WHERE id = ? AND theme_id = ?", (sid, tid), path):
        raise ValueError('子題材不屬於這個題材')
    master = lookup_name(symbol)
    manual = (name or '').strip()
    if master:
        final, in_master = master, 1
    elif manual:
        final, in_master = manual, 0
    else:
        return {'need_name': True, 'symbol': symbol}
    if db_safe.query("SELECT 1 FROM theme_member WHERE theme_id = ? AND IFNULL(sub_id, 0) = ? AND symbol = ?",
                     (tid, sid or 0, symbol), path):
        raise ValueError(f'{symbol} 已在這個{"子題材" if sid else "題材"}裡')
    nxt = db_safe.query("SELECT COALESCE(MAX(sort), -1) + 1 FROM theme_member WHERE theme_id = ? AND IFNULL(sub_id, 0) = ?",
                        (tid, sid or 0), path)[0][0]
    db_safe.run_write([("INSERT INTO theme_member (theme_id, sub_id, symbol, name, in_master, sort, added_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)", (tid, sid, symbol, final, in_master, nxt, _now())),
                       ("UPDATE theme SET updated_at = ? WHERE id = ?", (_now(), tid))], path)
    return {'symbol': symbol, 'name': final, 'in_master': bool(in_master)}


def remove_member(member_id, path=None):
    """從題材移除成分股（不影響自選清單）。"""
    r = db_safe.query("SELECT theme_id FROM theme_member WHERE id = ?", (int(member_id),), path)
    if not r:
        raise ValueError('找不到這筆成分股')
    db_safe.run_write([("DELETE FROM theme_member WHERE id = ?", (int(member_id),)),
                       ("UPDATE theme SET updated_at = ? WHERE id = ?", (_now(), r[0][0]))], path)
    return True


# ── concept_map.json 匯出／匯入（格式同舊題材工具規格，version 1）──────────
def export_concept_map(path=None):
    themes = []
    for t in list_themes(path):
        d = get_theme(t['id'], path)
        themes.append({
            'key': d['key'], 'name': d['name'], 'is_custom': d['is_custom'],
            'sub_themes': [{'key': s['key'], 'name': s['name'],
                            'constituents': [{'code': m['symbol'], 'name': m['name']} for m in s['members']]}
                           for s in d['subs']],
            'constituents': [{'code': m['symbol'], 'name': m['name']} for m in d['members']],
        })
    return {'version': 1, 'exported_at': datetime.date.today().isoformat(), 'themes': themes}


def import_concept_map(data, path=None):
    """以 theme.key（＋子題材 key＋代號）合併匯入，可重複執行；不刪除既有資料。回傳筆數統計。"""
    if isinstance(data, (str, bytes)):
        data = json.loads(data)
    if not isinstance(data, dict) or not isinstance(data.get('themes'), list):
        raise ValueError('不是有效的 concept_map.json（缺 themes 陣列）')
    stats = {'themes_added': 0, 'subs_added': 0, 'members_added': 0, 'members_skipped': 0}
    now = _now()
    for ti, t in enumerate(data['themes']):
        key, name = str(t.get('key') or '').strip(), str(t.get('name') or '').strip()
        if not key or not name:
            continue
        row = db_safe.query("SELECT id FROM theme WHERE key = ?", (key,), path)
        if not row:
            nxt = db_safe.query("SELECT COALESCE(MAX(sort), -1) + 1 FROM theme", (), path)[0][0]
            db_safe.run_write([("INSERT INTO theme (key, name, sort, is_custom, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                                (key, name, nxt, 1 if t.get('is_custom') else 0, now, now))], path)
            row = db_safe.query("SELECT id FROM theme WHERE key = ?", (key,), path)
            stats['themes_added'] += 1
        tid = row[0][0]
        groups = [(None, t.get('constituents') or [])]
        for si, s in enumerate(t.get('sub_themes') or []):
            skey, sname = str(s.get('key') or '').strip(), str(s.get('name') or '').strip()
            if not skey or not sname:
                continue
            srow = db_safe.query("SELECT id FROM theme_sub WHERE theme_id = ? AND key = ?", (tid, skey), path)
            if not srow:
                db_safe.run_write([("INSERT INTO theme_sub (theme_id, key, name, sort) VALUES (?, ?, ?, ?)",
                                    (tid, skey, sname, si))], path)
                srow = db_safe.query("SELECT id FROM theme_sub WHERE theme_id = ? AND key = ?", (tid, skey), path)
                stats['subs_added'] += 1
            groups.append((srow[0][0], s.get('constituents') or []))
        for sid, cons in groups:
            for ci, c in enumerate(cons):
                code = str(c.get('code') or '').strip().upper()
                if not code:
                    continue
                if db_safe.query("SELECT 1 FROM theme_member WHERE theme_id = ? AND IFNULL(sub_id, 0) = ? AND symbol = ?",
                                 (tid, sid or 0, code), path):
                    stats['members_skipped'] += 1
                    continue
                in_master = c.get('in_master')
                if in_master is None:
                    in_master = 1 if lookup_name(code) else 0
                db_safe.run_write([("INSERT INTO theme_member (theme_id, sub_id, symbol, name, in_master, sort, added_at) "
                                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                                    (tid, sid, code, str(c.get('name') or ''), int(bool(in_master)), ci, now))], path)
                stats['members_added'] += 1
    return stats
