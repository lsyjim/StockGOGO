"""自選股「族群」（新介面專屬功能）。

資料表（冪等 CREATE TABLE IF NOT EXISTS，與 main.migrate_watchlist_r_signal 同一套
「啟動時檢查、只新增不改既有」的升級方式；不動 watchlist 任何既有欄位與資料）：

  watchlist_groups        (id, name UNIQUE, sort_order, created_at)
  watchlist_group_members (symbol PRIMARY KEY, group_id, assigned_at)

一檔股票最多屬於一個族群；沒有成員列 = 未分組。舊介面不讀這兩張表，完全不受影響。
"""

import datetime

from webui import db_safe

UNGROUPED = '未分組'


def migrate(path: str | None = None) -> None:
    db_safe.run_write([
        ("""CREATE TABLE IF NOT EXISTS watchlist_groups (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                name       TEXT NOT NULL UNIQUE,
                sort_order INTEGER DEFAULT 0,
                created_at TEXT
            )""", ()),
        ("""CREATE TABLE IF NOT EXISTS watchlist_group_members (
                symbol      TEXT PRIMARY KEY,
                group_id    INTEGER NOT NULL,
                assigned_at TEXT
            )""", ()),
    ], path)


def _now():
    return datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def list_groups(path: str | None = None) -> list:
    rows = db_safe.query(
        """SELECT g.id, g.name, g.sort_order,
                  (SELECT COUNT(*) FROM watchlist_group_members m
                     JOIN watchlist w ON w.symbol = m.symbol
                    WHERE m.group_id = g.id) AS cnt
             FROM watchlist_groups g ORDER BY g.sort_order, g.id""", (), path)
    return [{'id': r[0], 'name': r[1], 'sort_order': r[2], 'count': r[3]} for r in rows]


def membership(path: str | None = None) -> dict:
    """symbol -> {'group_id', 'group_name'}"""
    rows = db_safe.query(
        """SELECT m.symbol, g.id, g.name FROM watchlist_group_members m
             JOIN watchlist_groups g ON g.id = m.group_id""", (), path)
    return {r[0]: {'group_id': r[1], 'group_name': r[2]} for r in rows}


def create_group(name: str, path: str | None = None) -> int:
    name = (name or '').strip()
    if not name:
        raise ValueError('族群名稱不可空白')
    if name == UNGROUPED or name == '全部':
        raise ValueError(f'「{name}」是保留名稱')
    if len(name) > 30:
        raise ValueError('族群名稱最多 30 字')
    exist = db_safe.query("SELECT id FROM watchlist_groups WHERE name = ?", (name,), path)
    if exist:
        raise ValueError(f'族群「{name}」已存在')
    nxt = db_safe.query("SELECT COALESCE(MAX(sort_order), -1) + 1 FROM watchlist_groups", (), path)[0][0]
    db_safe.run_write([("INSERT INTO watchlist_groups (name, sort_order, created_at) VALUES (?, ?, ?)",
                        (name, nxt, _now()))], path)
    return db_safe.query("SELECT id FROM watchlist_groups WHERE name = ?", (name,), path)[0][0]


def rename_group(group_id: int, name: str, path: str | None = None) -> None:
    name = (name or '').strip()
    if not name or name in (UNGROUPED, '全部'):
        raise ValueError('族群名稱不可用')
    dup = db_safe.query("SELECT id FROM watchlist_groups WHERE name = ? AND id != ?", (name, group_id), path)
    if dup:
        raise ValueError(f'族群「{name}」已存在')
    db_safe.run_write([("UPDATE watchlist_groups SET name = ? WHERE id = ?", (name, group_id))], path)


def delete_group(group_id: int, path: str | None = None) -> None:
    """刪除族群：成員變回未分組（股票本身不動）。"""
    db_safe.run_write([
        ("DELETE FROM watchlist_group_members WHERE group_id = ?", (group_id,)),
        ("DELETE FROM watchlist_groups WHERE id = ?", (group_id,)),
    ], path)


def assign(symbols, group_id, path: str | None = None) -> int:
    """把 symbols 移到 group_id；group_id 為 None/0 → 改回未分組。"""
    symbols = [str(s) for s in (symbols or []) if str(s).strip()]
    if not symbols:
        return 0
    if group_id:
        ok = db_safe.query("SELECT 1 FROM watchlist_groups WHERE id = ?", (group_id,), path)
        if not ok:
            raise ValueError('族群不存在')
        steps = [("INSERT OR REPLACE INTO watchlist_group_members (symbol, group_id, assigned_at) "
                  "VALUES (?, ?, ?)", (s, int(group_id), _now())) for s in symbols]
    else:
        steps = [("DELETE FROM watchlist_group_members WHERE symbol = ?", (s,)) for s in symbols]
    db_safe.run_write(steps, path)
    return len(symbols)


def forget(symbols, path: str | None = None) -> None:
    """股票從自選移除時，一併清掉族群成員列。"""
    steps = [("DELETE FROM watchlist_group_members WHERE symbol = ?", (str(s),)) for s in symbols or []]
    if steps:
        db_safe.run_write(steps, path)
