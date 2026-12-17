"""把舊題材資料（themes／sub_themes／constituents）匯入題材雷達資料表。

    python scripts/import_theme_radar.py --dry-run     # 只列出會新增／更新／略過的筆數，不寫入
    python scripts/import_theme_radar.py               # 正式匯入（執行前自動備份 watchlist_v4.db）

- 來源資料庫以唯讀模式開啟（sqlite URI mode=ro），來源資料夾不寫入任何檔案。
- 可重複執行：題材以 key 比對；子題材以（題材 key, 子題材 key）比對；
  成分股以（題材 key, 子題材 key, 代號）比對。同一檔可在多個題材／子題材出現，
  所以比對鍵要含子題材（例如同一題材的兩個子題材都有同一檔）。
- 題材名稱、子題材、成分股、排序原樣保留；已存在且名稱或排序不同的會更新。
- 不動 watchlist、theme_map.json 與任何既有資料表。
"""

import argparse
import datetime
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
sys.path.insert(0, PROJECT)

DEFAULT_SOURCE = '/Users/jimlai/Desktop/Winho/Python/MVPTracker/storage/app.db'
DEFAULT_TARGET = os.path.join(PROJECT, 'watchlist_v4.db')


def open_source(path):
    if not os.path.exists(path):
        raise SystemExit(f"找不到來源資料庫：{path}")
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def read_source(con):
    themes = [dict(zip(('id', 'key', 'name', 'sort', 'is_custom'), r)) for r in
              con.execute("SELECT id, key, name, sort, is_custom FROM themes ORDER BY sort, id")]
    subs = [dict(zip(('id', 'theme_id', 'key', 'name', 'sort'), r)) for r in
            con.execute("SELECT id, theme_id, key, name, sort FROM sub_themes ORDER BY theme_id, sort, id")]
    cons = [dict(zip(('id', 'theme_id', 'sub_id', 'code', 'name', 'in_master', 'sort'), r)) for r in
            con.execute("SELECT id, theme_id, sub_theme_id, code, name, in_master, sort FROM constituents "
                        "ORDER BY theme_id, sort, id")]
    return themes, subs, cons


def backup(target):
    ts = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    os.makedirs(os.path.join(PROJECT, 'backups'), exist_ok=True)
    dst = os.path.join(PROJECT, 'backups', f"watchlist_v4_before_theme_radar_{ts}.db")
    src = sqlite3.connect(target, timeout=15)
    out = sqlite3.connect(dst)
    try:
        src.backup(out)           # 一致性快照（即使另一個介面正在使用）
    finally:
        out.close()
        src.close()
    return dst


def plan_and_apply(themes, subs, cons, target, dry_run):
    from webui import themes as T
    from webui import db_safe
    if not dry_run:
        T.migrate(target)
    have = lambda sql, p=(): db_safe.query(sql, p, target)   # noqa: E731
    tables = {r[0] for r in have("SELECT name FROM sqlite_master WHERE type='table'")}
    exists = 'theme' in tables
    now = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    stats = {k: {'add': 0, 'update': 0, 'skip': 0} for k in ('theme', 'sub', 'member')}
    theme_key = {t['id']: t['key'] for t in themes}
    sub_key = {s['id']: (theme_key.get(s['theme_id']), s['key']) for s in subs}

    def tid_of(key):
        if not exists and dry_run:
            return None
        r = have("SELECT id FROM theme WHERE key = ?", (key,))
        return r[0][0] if r else None

    def sid_of(tid, key):
        if tid is None:
            return None
        r = have("SELECT id FROM theme_sub WHERE theme_id = ? AND key = ?", (tid, key))
        return r[0][0] if r else None

    for t in themes:
        tid = tid_of(t['key'])
        if tid is None:
            stats['theme']['add'] += 1
            if not dry_run:
                db_safe.run_write([("INSERT INTO theme (key, name, sort, is_custom, created_at, updated_at) "
                                    "VALUES (?, ?, ?, ?, ?, ?)",
                                    (t['key'], t['name'], t['sort'], int(t['is_custom'] or 0), now, now))], target)
        else:
            cur = have("SELECT name, sort, is_custom FROM theme WHERE id = ?", (tid,))[0]
            if (cur[0], cur[1], cur[2]) != (t['name'], t['sort'], int(t['is_custom'] or 0)):
                stats['theme']['update'] += 1
                if not dry_run:
                    db_safe.run_write([("UPDATE theme SET name = ?, sort = ?, is_custom = ?, updated_at = ? WHERE id = ?",
                                        (t['name'], t['sort'], int(t['is_custom'] or 0), now, tid))], target)
            else:
                stats['theme']['skip'] += 1

    for s in subs:
        tk = theme_key.get(s['theme_id'])
        tid = tid_of(tk)
        sid = sid_of(tid, s['key'])
        if sid is None:
            stats['sub']['add'] += 1
            if not dry_run:
                db_safe.run_write([("INSERT INTO theme_sub (theme_id, key, name, sort) VALUES (?, ?, ?, ?)",
                                    (tid, s['key'], s['name'], s['sort']))], target)
        else:
            cur = have("SELECT name, sort FROM theme_sub WHERE id = ?", (sid,))[0]
            if (cur[0], cur[1]) != (s['name'], s['sort']):
                stats['sub']['update'] += 1
                if not dry_run:
                    db_safe.run_write([("UPDATE theme_sub SET name = ?, sort = ? WHERE id = ?",
                                        (s['name'], s['sort'], sid))], target)
            else:
                stats['sub']['skip'] += 1

    for c in cons:
        tk = theme_key.get(c['theme_id'])
        tid = tid_of(tk)
        sid = sid_of(tid, sub_key[c['sub_id']][1]) if c['sub_id'] is not None else None
        code = str(c['code']).strip().upper()
        row = None
        if tid is not None:
            row = have("SELECT id, name, in_master, sort FROM theme_member WHERE theme_id = ? "
                       "AND IFNULL(sub_id, 0) = ? AND symbol = ?", (tid, sid or 0, code))
        if not row:
            stats['member']['add'] += 1
            if not dry_run:
                db_safe.run_write([("INSERT INTO theme_member (theme_id, sub_id, symbol, name, in_master, sort, added_at) "
                                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                                    (tid, sid, code, c['name'], int(c['in_master'] if c['in_master'] is not None else 1),
                                     c['sort'], now))], target)
        else:
            mid, name, inm, srt = row[0]
            want = (c['name'], int(c['in_master'] if c['in_master'] is not None else 1), c['sort'])
            if (name, inm, srt) != want:
                stats['member']['update'] += 1
                if not dry_run:
                    db_safe.run_write([("UPDATE theme_member SET name = ?, in_master = ?, sort = ? WHERE id = ?",
                                        (*want, mid))], target)
            else:
                stats['member']['skip'] += 1
    return stats


def verify(themes, subs, cons, target):
    """匯入後與來源逐筆比對（以 key 對應）。回傳 (ok, 訊息清單)。"""
    from webui import db_safe
    q = lambda sql, p=(): db_safe.query(sql, p, target)   # noqa: E731
    msgs = []
    src_keys = {t['key'] for t in themes}
    tgt_themes = {r[0]: r for r in q("SELECT key, id, name, sort FROM theme")}
    for t in themes:
        r = tgt_themes.get(t['key'])
        if not r or r[2] != t['name'] or r[3] != t['sort']:
            msgs.append(f"題材不一致：{t['key']} {t['name']}")
    theme_key = {t['id']: t['key'] for t in themes}
    src_sub = {(theme_key[s['theme_id']], s['key'], s['name']) for s in subs}
    tgt_sub = {(r[0], r[1], r[2]) for r in q("SELECT t.key, s.key, s.name FROM theme_sub s JOIN theme t ON t.id = s.theme_id")
               if r[0] in src_keys}
    if src_sub - tgt_sub:
        msgs.append(f"子題材缺少 {len(src_sub - tgt_sub)} 筆")
    sub_key = {s['id']: s['key'] for s in subs}
    src_mem = {(theme_key[c['theme_id']], sub_key.get(c['sub_id']), str(c['code']).upper()) for c in cons}
    tgt_mem = {(r[0], r[1], r[2]) for r in q(
        "SELECT t.key, s.key, m.symbol FROM theme_member m JOIN theme t ON t.id = m.theme_id "
        "LEFT JOIN theme_sub s ON s.id = m.sub_id") if r[0] in src_keys}
    if src_mem - tgt_mem:
        msgs.append(f"成分股缺少 {len(src_mem - tgt_mem)} 筆")
    counts = {
        'themes': q("SELECT COUNT(*) FROM theme")[0][0],
        'subs': q("SELECT COUNT(*) FROM theme_sub")[0][0],
        'members': q("SELECT COUNT(*) FROM theme_member")[0][0],
        'distinct_symbols': q("SELECT COUNT(DISTINCT symbol) FROM theme_member")[0][0],
    }
    return not msgs, msgs, counts


def main(argv=None):
    ap = argparse.ArgumentParser(description='匯入題材雷達資料（題材／子題材／成分股）')
    ap.add_argument('--dry-run', action='store_true', help='只列出筆數，不寫入、不備份')
    ap.add_argument('--source', default=DEFAULT_SOURCE, help='來源 app.db 路徑（唯讀開啟）')
    ap.add_argument('--target', default=DEFAULT_TARGET, help='目標 watchlist_v4.db 路徑')
    ap.add_argument('--no-backup', action='store_true', help='（測試用）不備份目標資料庫')
    args = ap.parse_args(argv)

    con = open_source(args.source)
    try:
        themes, subs, cons = read_source(con)
    finally:
        con.close()
    print(f"來源：題材 {len(themes)}、子題材 {len(subs)}、成分股 {len(cons)} 筆"
          f"（不重複代號 {len({c['code'] for c in cons})} 檔）")

    if not args.dry_run and not args.no_backup:
        print(f"已備份目標資料庫 → {backup(args.target)}")

    stats = plan_and_apply(themes, subs, cons, args.target, args.dry_run)
    label = {'theme': '題材', 'sub': '子題材', 'member': '成分股'}
    print('預計' if args.dry_run else '結果', '（新增／更新／略過）：')
    for k, v in stats.items():
        print(f"  {label[k]}：新增 {v['add']}、更新 {v['update']}、略過 {v['skip']}")
    if args.dry_run:
        print('（--dry-run：未寫入任何資料）')
        return 0
    ok, msgs, counts = verify(themes, subs, cons, args.target)
    print(f"目標資料表：題材 {counts['themes']}、子題材 {counts['subs']}、成分股 {counts['members']} 筆"
          f"（不重複代號 {counts['distinct_symbols']} 檔）")
    if ok:
        print('與來源比對：一致 ✓')
        return 0
    print('與來源比對：不一致 ✗')
    for m in msgs:
        print('  -', m)
    return 1


if __name__ == '__main__':
    sys.exit(main())
