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


def migrate_all():
    """新介面專屬資料表（皆為 CREATE IF NOT EXISTS，只新增、不改既有資料表）。"""
    from webui import groups, snapshot_service, theme_scan, themes
    for name, fn in (('族群（舊，保留）', groups.migrate), ('分析快照', snapshot_service.migrate),
                     ('題材雷達', themes.migrate), ('題材掃描快取', theme_scan.migrate)):
        try:
            fn()
        except Exception as e:
            print(f"[WebUI] {name}資料表建立失敗：{e}")
