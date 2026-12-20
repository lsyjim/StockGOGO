"""pywebview js_api 橋接層。

只負責：呼叫現有模組／webui 橋接模組 → 把結果整理成 JSON。
每個方法回傳 {'ok': True, 'data': ...} 或 {'ok': False, 'error': '訊息'}，前端統一處理。
長時間工作（分析、回測、AI、資料更新）用 start_* 啟動背景工作，前端以 job_status 輪詢。

注意：pywebview 會把 js_api 物件的「公開」屬性都暴露給 JS，
所以內部狀態一律用底線開頭。
"""

import datetime
import functools
import json
import traceback

from webui import analysis, instance_lock, settings, snapshot_service, theme_scan, themes
from webui.db_safe import DbBusyError
from webui.jobs import JobManager

VERSION = 'WebUI 0.1（科技藍）'

# 導覽列：已實作頁面 + 尚無設計稿的停用項目（標「設計中」）
NAV = [
    {'key': 'overview', 'label': '總覽', 'enabled': True},
    {'key': 'theme', 'label': '題材雷達', 'enabled': True},
    {'key': 'watchlist', 'label': '自選清單', 'enabled': True},
    {'key': 'report', 'label': '完整報告', 'enabled': True},
    {'key': 'backtest', 'label': '回測', 'enabled': True},
    {'key': 'order', 'label': '下單', 'enabled': True},
    {'key': 'about', 'label': '關於／授權', 'enabled': True},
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
        snapshot_service.subscribe(self._push_event)

    def _attach(self, window):
        self._window = window

    def _push_event(self, evt):
        """後端 → 前端推送（snapshot_updated 等）。前端另以 snapshot_events 輪詢補漏，依 seq 去重。"""
        w = self._window
        if not w:
            return
        try:
            w.evaluate_js(f"window.__sgEvent && window.__sgEvent({json.dumps(evt, ensure_ascii=False)})")
        except Exception as e:
            print(f"[WebUI] 事件推送失敗：{e}")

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

    # ── 說明系統 ──────────────────────────────────────────────────────
    @_api
    def help_registry(self):
        """webui/help/help.json：{key: {title, what, how, read, code, pending}}。"""
        import json as _json
        import os as _os
        p = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), 'help', 'help.json')
        with open(p, encoding='utf-8') as f:
            data = _json.load(f)
        return {k: v for k, v in data.items() if not k.startswith('_')}

    # ── 前端錯誤紀錄、外部連結 ─────────────────────────────────────────────
    @_api
    def client_log(self, level, message):
        """前端（圖表等）錯誤寫進 log（stdout；從 Finder 啟動時即 log/webui_YYYYMMDD.log）。"""
        msg = str(message or '')[:4000]
        print(f"[WebUI-JS][{str(level or 'info')[:10]}] {msg}")
        return True

    @_api
    def open_external(self, url):
        """外部連結一律用系統瀏覽器開啟，主視窗不跳離程式。只允許 http/https。"""
        import webbrowser
        from urllib.parse import urlparse
        u = str(url or '').strip()
        if urlparse(u).scheme not in ('http', 'https'):
            raise ValueError('只能開啟 http／https 連結')
        webbrowser.open(u, new=2)
        return True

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

    # ── 分析（報告資料一律經共用快照）──────────────────────────────────────
    def _ensure_job(self, symbol, source, force, mode=None, label=''):
        sym = str(symbol).strip()

        def run(job):
            job.update(f"{'重新分析' if force else '讀取報告'} {sym}…"
                       + ("（完整版含基本面、風險、策略，約 10–40 秒）" if (mode or snapshot_service.DEFAULT_MODE.get(source)) == 'full' else ''))
            snap = snapshot_service.ensure_snapshot(sym, force=bool(force), source=source, mode=mode)
            full = snapshot_service.get_snapshot(sym, with_result=True)
            return analysis.payload(full or snap)
        return self._jobs.start('report', run, label=label or f'{sym} 分析',
                                exclusive_key=f'snap:{sym}:{int(bool(force))}')

    @_api
    def start_quick_analysis(self, symbol):
        """總覽選股：有今日快照就直接用，沒有才跑 scan 模式並寫入快照（來源：個股檢視）。"""
        return self._ensure_job(symbol, 'stock_view', False, label=f'{symbol} 分析')

    @_api
    def start_report(self, symbol, force=False, source='report_page'):
        """完整報告頁：有今日快照就顯示它；force＝重新分析（完整版）並覆蓋快照。"""
        source = source if source in snapshot_service.SOURCES and source != 'legacy' else 'report_page'
        mode = 'full' if force else None
        return self._ensure_job(symbol, source, force, mode, label=f'{symbol} 完整分析')

    @_api
    def start_upgrade_report(self, symbol):
        """完整報告頁：今日快照是快速版時，背景升級成完整版（完成後推送 snapshot_updated）。"""
        sym = str(symbol).strip()

        def run(job):
            job.update(f"{sym} 升級為完整版報告（含基本面、風險、策略）…")
            snapshot_service.ensure_snapshot(sym, source='report_page', require_full=True)
            return analysis.payload(snapshot_service.get_snapshot(sym, with_result=True))
        return self._jobs.start('report', run, label=f'{sym} 升級完整版', exclusive_key=f'upgrade:{sym}')

    @_api
    def start_reanalyze(self, symbol, source='manual', mode=None):
        """任何頁面的「重新分析」：force=True 覆蓋快照（version + 1）並推送 snapshot_updated。"""
        source = source if source in snapshot_service.SOURCES and source != 'legacy' else 'manual'
        return self._ensure_job(symbol, source, True, mode if mode in analysis.MODES else None,
                                label=f'{symbol} 重新分析')

    @_api
    def snapshot(self, symbol, with_result=True):
        snap = snapshot_service.get_snapshot(str(symbol), with_result=bool(with_result))
        if not snap:
            return None
        return analysis.payload(snap) if with_result else {k: v for k, v in snap.items() if k != 'verdict'}

    @_api
    def snapshot_versions(self, symbols=None):
        return snapshot_service.versions([str(s) for s in symbols] if symbols else None)

    @_api
    def snapshot_events(self, seq=0):
        return snapshot_service.events_since(seq)

    @_api
    def start_scan(self, symbols=None):
        syms = None if symbols is None else [str(s) for s in symbols]
        label = '全部重新分析' if syms is None else f'重新分析 {len(syms)} 檔'
        return self._jobs.start('scan', analysis.scan_watchlist, syms, label=label, exclusive_key='scan')

    # ── 自選清單 ──────────────────────────────────────────────────────
    @_api
    def watchlist(self):
        from webui import watchlist
        return watchlist.list_rows()

    @_api
    def watch_symbols(self):
        from webui import watchlist
        return sorted(watchlist.watch_symbols())

    @_api
    def resolve_symbol(self, q):
        from webui import watchlist
        from webui.market import stock_name
        code = watchlist.resolve_query(q)
        if not code:
            raise ValueError(f'找不到「{q}」，請輸入代號或完整名稱')
        return {'symbol': code, 'name': stock_name(code)}

    @_api
    def add_stocks(self, symbols, analyze=False):
        """加入自選：與舊介面相同的 WatchlistDatabase.add_stock（題材頁、個股彈窗也走這裡）。"""
        from webui import watchlist
        res = watchlist.add_stocks([str(s) for s in symbols or []])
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

    # ── 題材雷達 ──────────────────────────────────────────────────────
    @_api
    def theme_overview(self, lookback=5):
        return theme_scan.overview(int(lookback))

    @_api
    def theme_detail(self, theme_id, lookback=5):
        return theme_scan.detail(int(theme_id), int(lookback))

    @_api
    def theme_ranking(self, lookback=1):
        return theme_scan.ranking(int(lookback))

    @_api
    def theme_recommended(self):
        return theme_scan.recommended()

    @_api
    def theme_list(self):
        return themes.list_themes()

    @_api
    def start_theme_scan(self, theme_id=None):
        syms = themes.get_theme(int(theme_id))['symbols'] if theme_id else None
        label = '題材掃描' if not theme_id else '掃描此題材'
        return self._jobs.start('theme_scan', theme_scan.scan, syms, label=label, exclusive_key='theme_scan')

    @_api
    def theme_create(self, name, subs=None):
        return themes.create_theme(name, [s for s in (subs or []) if str(s).strip()])

    @_api
    def theme_rename(self, theme_id, name):
        return themes.rename_theme(int(theme_id), name)

    @_api
    def theme_delete(self, theme_id):
        return themes.delete_theme(int(theme_id))

    @_api
    def theme_reorder(self, ids):
        return themes.reorder_themes([int(i) for i in ids or []])

    @_api
    def theme_sub_create(self, theme_id, name):
        return themes.create_sub(int(theme_id), name)

    @_api
    def theme_sub_rename(self, sub_id, name):
        return themes.rename_sub(int(sub_id), name)

    @_api
    def theme_sub_delete(self, sub_id):
        return themes.delete_sub(int(sub_id))

    @_api
    def theme_sub_reorder(self, theme_id, ids):
        return themes.reorder_subs(int(theme_id), [int(i) for i in ids or []])

    @_api
    def theme_member_add(self, theme_id, symbol, sub_id=None, name=None):
        q = str(symbol or '').strip()
        from webui import watchlist
        code = watchlist.resolve_query(q) or q.upper()
        return themes.add_member(int(theme_id), code, sub_id, name)

    @_api
    def theme_member_remove(self, member_id):
        return themes.remove_member(int(member_id))

    @_api
    def stock_view(self, symbol):
        """個股快速檢視：名稱、所屬題材、快照狀態、輕量指標、是否在自選。"""
        from webui import watchlist
        sym = str(symbol).strip()
        snap = snapshot_service.get_snapshot(sym)
        mem = themes.membership().get(sym, [])
        names = [n for n in (themes.lookup_name(sym),) if n]
        light = theme_scan.cached_rows().get(sym)
        return {'symbol': sym, 'name': names[0] if names else '', 'themes': mem,
                'in_watchlist': sym in watchlist.watch_symbols(), 'metrics': light,
                'snapshot': None if not snap else {k: v for k, v in snap.items() if k != 'verdict'}
                | {'verdict_brief': {k: snap['verdict'].get(k) for k in ('grade', 'grade_label', 'overall_text', 'score')}}}

    @_api
    def export_concept_map(self):
        import webview
        if not self._window:
            raise ValueError('視窗尚未就緒')
        data = themes.export_concept_map()
        path = self._window.create_file_dialog(webview.FileDialog.SAVE,
                                               save_filename=f"concept_map_{datetime.date.today():%Y%m%d}.json")
        if not path:
            return None
        path = path[0] if isinstance(path, (list, tuple)) else path
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return path

    @_api
    def import_concept_map(self):
        import webview
        if not self._window:
            raise ValueError('視窗尚未就緒')
        paths = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False,
                                                file_types=('JSON (*.json)', '所有檔案 (*.*)'))
        if not paths:
            return None
        path = paths[0] if isinstance(paths, (list, tuple)) else paths
        with open(path, 'r', encoding='utf-8-sig') as f:
            return themes.import_concept_map(f.read())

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

    # ── 回測 v2（用現有評級系統逐日回測）─────────────────────────────
    @_api
    def bt2_options(self):
        from webui import backtest_v2_bridge
        return backtest_v2_bridge.options()

    @_api
    def start_bt2(self, mode, cfg):
        from webui import backtest_v2_bridge as B
        fn = {'strategy': B.run_strategy, 'signals': B.run_signals, 'portfolio': B.run_portfolio}.get(mode)
        if fn is None:
            raise ValueError('未知的回測模式')
        label = {'strategy': '策略回測', 'signals': '訊號統計', 'portfolio': '組合回測'}[mode]
        return self._jobs.start('backtest', fn, dict(cfg or {}), label=label, exclusive_key='bt2')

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
