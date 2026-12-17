"""資料庫同時存取保護（兩個介面共用 watchlist_v4.db）。

- connect()：所有新介面自己的連線都帶 busy timeout（等待對方寫完，而不是立刻失敗）。
- with_retry()：包住寫入（含呼叫舊 WatchlistDatabase 方法），遇到 locked/busy 重試，
  最後仍失敗就丟 DbBusyError，讓前端提示「資料未寫入」——絕不部分寫入或吞錯。

不切換 journal_mode（WAL 會永久改變資料庫檔，影響舊介面），只靠 busy timeout + 重試。
"""

import sqlite3
import time

from webui import db_path

BUSY_TIMEOUT_SEC = 15.0
RETRY_ATTEMPTS = 5
RETRY_BACKOFF_SEC = 0.6


class DbBusyError(Exception):
    """重試後仍無法寫入：資料庫正被另一個程式（多半是舊介面）長時間鎖住。"""


def connect(path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(path or db_path(), timeout=BUSY_TIMEOUT_SEC)
    conn.execute(f"PRAGMA busy_timeout = {int(BUSY_TIMEOUT_SEC * 1000)}")
    return conn


def _is_busy(e: Exception) -> bool:
    msg = str(e).lower()
    return isinstance(e, sqlite3.OperationalError) and ('locked' in msg or 'busy' in msg)


def with_retry(fn, *args, attempts: int = RETRY_ATTEMPTS, backoff: float = RETRY_BACKOFF_SEC,
               sleep=time.sleep, **kwargs):
    """執行 fn(*args, **kwargs)；若遇 database is locked / busy 就退避重試。"""
    last = None
    for i in range(attempts):
        try:
            return fn(*args, **kwargs)
        except sqlite3.OperationalError as e:
            if not _is_busy(e):
                raise
            last = e
            sleep(backoff * (i + 1))
    raise DbBusyError(f"資料庫忙碌（可能另一個介面正在寫入），重試 {attempts} 次仍失敗，資料未寫入：{last}")


def run_write(sql_steps, path: str | None = None):
    """在單一交易內執行多個 (sql, params)；失敗整筆 rollback，搭配重試。"""
    def _do():
        conn = connect(path)
        try:
            with conn:   # 成功 commit、例外 rollback
                for sql, params in sql_steps:
                    conn.execute(sql, params)
        finally:
            conn.close()
    return with_retry(_do)


def query(sql: str, params=(), path: str | None = None):
    def _do():
        conn = connect(path)
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()
    return with_retry(_do)
