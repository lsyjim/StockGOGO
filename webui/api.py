"""pywebview js_api 橋接層。

只負責：呼叫現有模組／webui 橋接模組 → 把結果整理成 JSON。
每個方法回傳 {'ok': True, 'data': ...} 或 {'ok': False, 'error': '訊息'}，前端統一處理。
長時間工作（分析、回測、AI、資料更新）用 start_* 啟動背景工作，前端以 job_status 輪詢。

注意：pywebview 會把 js_api 物件的「公開」屬性都暴露給 JS，
所以內部狀態一律用底線開頭。
"""

import datetime
import functools
import traceback

from webui import analysis, groups, instance_lock, settings
from webui.db_safe import DbBusyError
from webui.jobs import JobManager

VERSION = 'WebUI 0.1（科技藍）'

# 導覽列：已實作頁面 + 尚無設計稿的停用項目（標「設計中」）
NAV = [
    {'key': 'overview', 'label': '總覽', 'enabled': True},
    {'key': 'watchlist', 'label': '自選清單', 'enabled': True},
    {'key': 'report', 'label': '完整報告', 'enabled': True},
    {'key': 'backtest', 'label': '回測', 'enabled': True},
    {'key': 'order', 'label': '下單', 'enabled': True},
    {'key': 'signal_recall', 'label': '訊號驗證', 'enabled': False},
    {'key': 'correlation', 'label': '相關性分析', 'enabled': False},
    {'key': 'historical', 'label': '歷史分析報告', 'enabled': False},
    {'key': 'auto_trader', 'label': '自動交易', 'enabled': False},
    {'key': 'r_positions', 'label': 'R 軌持倉', 'enabled': False},
    {'key': 'ai_settings', 'label': 'AI 判讀設定', 'enabled': False},
    {'key': 'settings', 'label': '系統設定', 'enabled': False},
]


def _api(fn):
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        try:
            return {'ok': True, 'data': fn(self, *args, **kwargs)}
        except DbBusyError as e:
            return {'ok': False, 'error': str(e), 'kind': 'db_busy'}
        except (ValueError, KeyError) as e:
            return {'ok': False, 'error': str(e).strip("'")}
        except Exception as e:
            traceback.print_exc()
            return {'ok': False, 'error': f"{e.__class__.__name__}: {e}"}
    return wrapper


class WebApi:
    def __init__(self, lock_info=None):
        self._jobs = JobManager()
        self._window = None
        self._lock_info = lock_info or {'warnings': []}

    def _attach(self, window):
        self._window = window

    # ── 系統 ──────────────────────────────────────────────────────────
    @_api
    def boot(self):
        now = datetime.datetime.now()
        session = '盤中' if (now.weekday() < 5 and (9, 0) <= (now.hour, now.minute) < (13, 30)) else (
            '盤前' if now.weekday() < 5 and now.hour < 9 else '盤後')
        return {'version': VERSION, 'today': now.strftime('%Y/%m/%d'), 'session': session,
                'warnings': list(self._lock_info.get('warnings') or []), 'nav': NAV,
                'live_order_enabled': settings.live_order_enabled()}

    @_api
    def instance_warnings(self):
        return instance_lock.current_warnings()

    # ── 背景工作 ──────────────────────────────────────────────────────
    @_api
    def job_status(self, job_id):
        snap = self._jobs.get(job_id)
        if snap is None:
            raise ValueError('找不到這個工作（可能已過期）')
        return snap

    @_api
    def job_cancel(self, job_id):
        return self._jobs.cancel(job_id)

    @_api
    def jobs_running(self):
        return self._jobs.running()

    # ── 行情／圖表 ────────────────────────────────────────────────────
    @_api
    def search(self, q):
        from webui.market import search_stocks
        return search_stocks(q)

    @_api
    def start_chart(self, symbol, interval='D', rng='6M'):
        from webui.market import get_chart
        return self._jobs.start('chart', lambda job: get_chart(str(symbol), interval, rng),
                                label=f'{symbol} K 線')

    @_api
    def start_indices(self):
        from webui.market import get_index_quotes
        return self._jobs.start('indices', lambda job: get_index_quotes(), label='大盤指數',
                                exclusive_key='indices')

    @_api
    def chip10(self, symbol):
        from webui.market import get_chip10
        return get_chip10(str(symbol))

    @_api
    def start_quotes(self, symbols):
        from webui.market import get_watchlist_quotes
        syms = [str(x) for x in symbols or []]
        return self._jobs.start('quotes', lambda job: get_watchlist_quotes(syms, job), label='清單報價',
                                exclusive_key='quotes')

    # ── 分析 ──────────────────────────────────────────────────────────
    @_api
    def start_quick_analysis(self, symbol):
        return self._jobs.start('quick', analysis.quick_analyze, str(symbol), label=f'{symbol} 快速分析',
                                exclusive_key=f'quick:{symbol}')

    @_api
    def start_report(self, symbol):
        return self._jobs.start('report', analysis.full_report, str(symbol), label=f'{symbol} 完整分析',
                                exclusive_key=f'report:{symbol}')

    @_api
    def start_scan(self, symbols=None):
        syms = None if symbols is None else [str(s) for s in symbols]
        label = '全部重新分析' if syms is None else f'重新分析 {len(syms)} 檔'
        return self._jobs.start('scan', analysis.scan_watchlist, syms, label=label, exclusive_key='scan')

    @_api
    def cached_analysis(self, symbol):
        c = analysis.cached(str(symbol))
        if not c:
            return None
        return {'kind': c['kind'], 'at': c['at']}

    # ── 自選清單 ──────────────────────────────────────────────────────
    @_api
    def watchlist(self):
        from webui import watchlist
        return watchlist.list_rows()

    @_api
    def resolve_symbol(self, q):
        from webui import watchlist
        from webui.market import stock_name
        code = watchlist.resolve_query(q)
        if not code:
            raise ValueError(f'找不到「{q}」，請輸入代號或完整名稱')
        return {'symbol': code, 'name': stock_name(code)}

    @_api
    def add_stocks(self, symbols, group_id=None, analyze=False):
        from webui import watchlist
        res = watchlist.add_stocks([str(s) for s in symbols or []], group_id or None)
        if analyze and res['added']:
            res['job_id'] = self._jobs.start('scan', analysis.scan_watchlist, res['added'],
                                             label=f"分析新加入 {len(res['added'])} 檔")
        return res

    @_api
    def parse_codes(self, text):
        from webui import watchlist
        return watchlist.parse_codes(text)

    @_api
    def pick_csv(self):
        """開啟檔案選擇，回傳檔案內解析出的代號（不寫入任何東西）。"""
        import webview
        from webui import watchlist
        if not self._window:
            raise ValueError('視窗尚未就緒')
        paths = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False,
                                                file_types=('CSV / 文字檔 (*.csv;*.txt)', '所有檔案 (*.*)'))
        if not paths:
            return None
        path = paths[0] if isinstance(paths, (list, tuple)) else paths
        for enc in ('utf-8-sig', 'cp950', 'big5', 'latin-1'):
            try:
                with open(path, 'r', encoding=enc) as f:
                    return {'path': path, 'codes': watchlist.parse_codes(f.read())}
            except UnicodeDecodeError:
                continue
        raise ValueError('無法讀取檔案編碼')

    @_api
    def remove_stocks(self, symbols):
        from webui import watchlist
        return watchlist.remove_stocks([str(s) for s in symbols or []])

    @_api
    def groups(self):
        return groups.list_groups()

    @_api
    def create_group(self, name):
        return groups.create_group(name)

    @_api
    def rename_group(self, group_id, name):
        groups.rename_group(int(group_id), name)
        return True

    @_api
    def delete_group(self, group_id):
        groups.delete_group(int(group_id))
        return True

    @_api
    def move_to_group(self, symbols, group_id):
        return groups.assign([str(s) for s in symbols or []], int(group_id) if group_id else None)

    @_api
    def ignore_list(self):
        from webui import watchlist
        return watchlist.load_ignore()

    @_api
    def add_to_ignore(self, symbols):
        from webui import watchlist
        return watchlist.add_to_ignore([str(s) for s in symbols or []])

    @_api
    def export_watchlist_csv(self):
        import webview
        from webui import watchlist
        if not self._window:
            raise ValueError('視窗尚未就緒')
        content = watchlist.to_csv(watchlist.list_rows())
        fname = f"watchlist_{datetime.date.today():%Y%m%d}.csv"
        path = self._window.create_file_dialog(webview.FileDialog.SAVE, save_filename=fname)
        if not path:
            return None
        path = path[0] if isinstance(path, (list, tuple)) else path
        with open(path, 'w', encoding='utf-8', newline='') as f:
            f.write(content)
        return path

    # ── AI 判讀 ───────────────────────────────────────────────────────
    @_api
    def ai_config(self):
        from webui import ai_bridge
        return ai_bridge.config()

    @_api
    def ai_status(self, provider, force=False):
        from webui import ai_bridge
        return ai_bridge.status(provider, force)

    @_api
    def ai_set_web(self, on):
        from webui import ai_bridge
        return ai_bridge.set_web_enabled(on)

    @_api
    def ai_previous(self, symbol):
        from webui import ai_bridge
        return ai_bridge.previous_view(str(symbol))

    @_api
    def start_ai(self, symbol, provider, model, mode, question='', web=True, use_history=True):
        from webui import ai_bridge
        return self._jobs.start('ai', ai_bridge.interpret, str(symbol), provider, model, mode,
                                question, bool(web), bool(use_history), label=f'{symbol} AI 判讀',
                                exclusive_key=f'ai:{symbol}')

    @_api
    def ai_history(self, symbol):
        from webui import ai_bridge
        return ai_bridge.history(str(symbol))

    # ── 回測 ──────────────────────────────────────────────────────────
    @_api
    def backtest_options(self):
        from webui import backtest_bridge
        return backtest_bridge.options()

    @_api
    def start_backtest(self, symbol, strategy, start, end, capital, slippage=None):
        from webui import backtest_bridge
        slip = backtest_bridge.DEFAULT_SLIPPAGE if slippage in (None, '') else slippage
        return self._jobs.start('backtest', backtest_bridge.run, symbol, strategy, start, end, capital, slip,
                                label=f'{symbol} {strategy} 回測')

    # ── 下單 ──────────────────────────────────────────────────────────
    @_api
    def order_status(self):
        from webui import order_bridge
        return order_bridge.status()

    @_api
    def start_order_quote(self, symbol):
        from webui import order_bridge
        return self._jobs.start('quote', lambda job: order_bridge.quote(symbol), label=f'{symbol} 報價')

    @_api
    def order_inventory(self):
        from webui import order_bridge
        return order_bridge.inventory()

    @_api
    def order_today(self):
        from webui import order_bridge
        return order_bridge.orders()

    @_api
    def order_preview(self, order):
        from webui import order_bridge
        return order_bridge.preview(order)

    @_api
    def order_submit(self, token):
        from webui import order_bridge
        return order_bridge.submit(token)

    @_api
    def order_cancel(self, order_no):
        from webui import order_bridge
        return order_bridge.cancel(order_no)
