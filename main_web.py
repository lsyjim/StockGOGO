"""StockGOGO 新版介面（科技藍，pywebview）入口。

    python main_web.py            # 一般啟動
    python main_web.py --debug    # 開啟網頁開發者工具

與舊版 `python main.py` 並存、共用同一個資料庫與運算模組；本程式不 import main.py
（分析時才在背景執行緒延遲載入其中的 QuickAnalyzer，見 webui/analysis.py），
不登入富邦、不啟動每日籌碼排程，因此不會與舊介面重複登入或重複排程。
"""

import atexit
import datetime
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)                      # 從 Finder／捷徑啟動時 cwd 不是專案目錄；DB 與設定檔都用相對路徑
if HERE not in sys.path:
    sys.path.insert(0, HERE)
os.environ.setdefault('MPLBACKEND', 'Agg')   # 只影響本行程：分析模組載入 matplotlib 時不碰 macOS 視窗系統


def _redirect_logs_when_detached():
    """從 Finder 雙擊啟動時沒有終端機，把輸出寫到 log/ 方便除錯。"""
    if sys.stdout is not None and sys.stdout.isatty():
        return
    os.makedirs(os.path.join(HERE, 'log'), exist_ok=True)
    path = os.path.join(HERE, 'log', f"webui_{datetime.date.today():%Y%m%d}.log")
    f = open(path, 'a', encoding='utf-8', buffering=1)
    sys.stdout = sys.stderr = f
    print(f"\n===== WebUI 啟動 {datetime.datetime.now():%Y-%m-%d %H:%M:%S} =====")


def main():
    _redirect_logs_when_detached()
    try:
        import webview
    except ImportError:
        print("缺少 pywebview，請先執行：pip install -r requirements-webui.txt")
        sys.exit(1)

    from webui import STATIC_DIR, analysis, groups, instance_lock, settings
    from webui.api import WebApi

    lock_info = instance_lock.acquire()
    atexit.register(instance_lock.release)
    for w in lock_info['warnings']:
        print(f"[WebUI] 注意：{w}")
    settings.ensure_file()
    try:
        groups.migrate()
    except Exception as e:
        print(f"[WebUI] 族群資料表建立失敗（族群功能停用）：{e}")
    threading.Thread(target=analysis.warmup, name='warmup', daemon=True).start()

    api = WebApi(lock_info)
    window = webview.create_window(
        'StockGOGO · 科技藍', url=os.path.join(STATIC_DIR, 'index.html'), js_api=api,
        width=1480, height=960, min_size=(1100, 720), background_color='#030814')
    api._attach(window)
    webview.start(debug='--debug' in sys.argv, private_mode=False)


if __name__ == '__main__':
    main()
