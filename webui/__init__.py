"""StockGOGO 新版網頁介面（pywebview，科技藍）。

與舊版 tkinter 介面（main.py）並存：共用同一套運算模組與 watchlist_v4.db，
但本套件不修改任何舊檔案，也不在匯入時建立視窗、連線或排程。
"""

import os

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')
DB_NAME = 'watchlist_v4.db'      # 與 WatchlistDatabase 預設相同（相對於專案目錄）


def db_path() -> str:
    return os.path.join(PROJECT_DIR, DB_NAME)
