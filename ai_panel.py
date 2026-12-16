"""
ai_panel.py — 完整分析報告視窗內的「AI 判讀」面板與引導對話框（純呈現層）

- 判讀 / 狀態偵測 / 安裝 / 登入輪詢一律在背景 thread 執行，結果經 queue 由 after() 送回主執行緒。
- 面板關閉時（shutdown）：停止所有 after、取消判讀並中止子行程、關閉登入/安裝對話框。
- AI 結果只顯示與存檔，不回接任何決策 / 下單模組。
"""

from __future__ import annotations

import datetime
import queue
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

import ai_interpreter as AI

# ── 色彩（與 main.DarkTheme 一致；可由呼叫端覆寫）──────────────────────────
_DEFAULT_COLORS = {
    'BG_MAIN': "#1e1e1e", 'BG_CARD': "#2d2d2d", 'BG_HEADER': "#252525",
    'TEXT_PRIMARY': "#e0e0e0", 'TEXT_SECONDARY': "#9e9e9e", 'TEXT_TITLE': "#81d4fa",
    'BORDER_COLOR': "#424242", 'ACCENT_GOLD': "#ffd700",
}
_STATUS_STYLE = {
    AI.READY: ("#4CB782", "已就緒"),
    AI.NOT_LOGGED_IN: ("#EF9F27", "未登入"),
    AI.NOT_INSTALLED: ("#F0696A", "未安裝"),
    'checking': ("#8B9099", "偵測中…"),
}
_ERR_COLOR = "#F0696A"
_LOGIN_MAX_WAIT = 300      # 登入最多等 5 分鐘
_LOGIN_POLL_SEC = 3
_DEEP_VERIFY_EVERY = 15    # 登入過期情境：深度驗證（送極短請求）最短間隔


class _UIDispatch:
    """背景 thread → 主執行緒的安全通道（queue + after 輪詢），含 _closed / _after_ids 保護。"""

    def _init_dispatch(self, widget):
        self._disp_widget = widget
        self._closed = False
        self._after_ids = set()
        self._q = queue.Queue()
        self._after(60, self._drain)

    def _after(self, ms, fn):
        if self._closed:
            return None
        holder = {}

        def _run():
            self._after_ids.discard(holder.get('id'))
            if not self._closed:
                fn()
        try:
            aid = self._disp_widget.after(ms, _run)
        except Exception:
            return None
        holder['id'] = aid
        self._after_ids.add(aid)
        return aid

    def _cancel_afters(self):
        for aid in list(self._after_ids):
            try:
                self._disp_widget.after_cancel(aid)
            except Exception:
                pass
        self._after_ids.clear()

    def _post(self, fn, *args):
        if not self._closed:
            self._q.put((fn, args))

    def _drain(self):
        try:
            while True:
                fn, args = self._q.get_nowait()
                if self._closed:
                    break
                try:
                    fn(*args)
                except Exception as e:
                    print(f"[AI panel] UI 更新失敗：{e}")
        except queue.Empty:
            pass
        self._after(60, self._drain)


def _btn(parent, text, cmd, width=None):
    # macOS aqua 下 tk.Button 的 bg 不生效（白底白字），一律用 ttk.Button（與報告關閉鈕一致）
    kw = {'text': text, 'command': cmd, 'cursor': 'hand2'}
    if width:
        kw['width'] = width
    return ttk.Button(parent, **kw)


def _copy(widget, text):
    try:
        widget.clipboard_clear()
        widget.clipboard_append(text or '')
    except Exception:
        pass


# ============================================================================
# 登入對話框
# ============================================================================
class LoginDialog(_UIDispatch):
    def __init__(self, master, provider: AI.BaseCLIProvider, reason: str, on_done, colors=None):
        self.c = dict(_DEFAULT_COLORS, **(colors or {}))
        self.provider = provider
        self.reason = reason            # not_logged_in / expired / relogin
        self.on_done = on_done
        self.session = None
        self._t0 = None
        self._finished = False
        self._polling = False
        self._last_deep = 0.0
        self._verified_deep = False

        self.top = tk.Toplevel(master)
        self.top.title(f"登入 {provider.label}")
        self.top.configure(bg=self.c['BG_MAIN'])
        self.top.geometry("560x420")
        self.top.transient(master.winfo_toplevel())
        self.top.protocol("WM_DELETE_WINDOW", self.cancel)
        self._init_dispatch(self.top)
        self._build()

    def _lbl(self, parent, text, fg=None, font=("Arial", 11), **kw):
        return tk.Label(parent, text=text, fg=fg or self.c['TEXT_PRIMARY'], bg=self.c['BG_MAIN'],
                        font=font, justify=tk.LEFT, anchor='w', **kw)

    def _build(self):
        c = self.c
        body = tk.Frame(self.top, bg=c['BG_MAIN'], padx=18, pady=14)
        body.pack(fill=tk.BOTH, expand=True)
        lab = self.provider.label
        if self.reason == 'expired':
            msg = f"{lab} 登入已過期，將開啟瀏覽器重新授權。授權完成後會自動重送剛才的判讀。"
        elif self.reason == 'relogin':
            msg = f"將開啟瀏覽器重新登入 {lab}。"
        else:
            msg = f"尚未登入 {lab}，將開啟瀏覽器進行授權（僅第一次需要）。"
        self._lbl(body, msg, wraplength=510, font=("Arial", 12, "bold")).pack(fill=tk.X)
        if self.provider.key == 'chatgpt':
            self._lbl(body, "瀏覽器開啟後請選擇「用 ChatGPT 帳號登入」（Sign in with ChatGPT），不要使用 API key。",
                      fg=c['ACCENT_GOLD'], wraplength=510, font=("Arial", 10)).pack(fill=tk.X, pady=(6, 0))
        else:
            self._lbl(body, "使用 Claude 訂閱帳號登入（非 API Console）。",
                      fg=c['TEXT_SECONDARY'], wraplength=510, font=("Arial", 10)).pack(fill=tk.X, pady=(6, 0))

        self.use_device = tk.BooleanVar(value=False)
        if self.provider.key == 'chatgpt':
            tk.Checkbutton(body, text="改用驗證碼方式（瀏覽器無法自動回呼時使用）", variable=self.use_device,
                           fg=c['TEXT_SECONDARY'], bg=c['BG_MAIN'], selectcolor=c['BG_CARD'],
                           activebackground=c['BG_MAIN'], activeforeground=c['TEXT_PRIMARY'],
                           font=("Arial", 10)).pack(anchor='w', pady=(6, 0))

        self.wait_lbl = self._lbl(body, "", fg=c['TEXT_TITLE'])
        self.wait_lbl.pack(fill=tk.X, pady=(12, 4))

        # 網址 / 驗證碼 / 授權碼貼上
        self.url_frame = tk.Frame(body, bg=c['BG_MAIN'])
        self.url_var = tk.StringVar()
        tk.Entry(self.url_frame, textvariable=self.url_var, state='readonly', readonlybackground=c['BG_CARD'],
                 fg=c['TEXT_PRIMARY'], relief=tk.FLAT, font=("Menlo", 9)).pack(side=tk.LEFT, fill=tk.X, expand=True)
        _btn(self.url_frame, "複製", lambda: _copy(self.top, self.url_var.get())).pack(side=tk.LEFT, padx=4)
        _btn(self.url_frame, "開啟瀏覽器", lambda: self.url_var.get() and webbrowser.open(self.url_var.get())
             ).pack(side=tk.LEFT)

        self.code_frame = tk.Frame(body, bg=c['BG_MAIN'])
        self._lbl(self.code_frame, "驗證碼：", fg=c['TEXT_SECONDARY']).pack(side=tk.LEFT)
        self.code_var = tk.StringVar()
        tk.Label(self.code_frame, textvariable=self.code_var, font=("Menlo", 16, "bold"),
                 fg=c['ACCENT_GOLD'], bg=c['BG_MAIN']).pack(side=tk.LEFT, padx=6)
        _btn(self.code_frame, "複製", lambda: _copy(self.top, self.code_var.get())).pack(side=tk.LEFT)

        self.paste_frame = tk.Frame(body, bg=c['BG_MAIN'])
        self._lbl(self.paste_frame, "若瀏覽器頁面顯示授權碼，請貼到這裡：", fg=c['TEXT_SECONDARY'],
                  font=("Arial", 10)).pack(fill=tk.X)
        prow = tk.Frame(self.paste_frame, bg=c['BG_MAIN'])
        prow.pack(fill=tk.X, pady=(2, 0))
        self.paste_var = tk.StringVar()
        tk.Entry(prow, textvariable=self.paste_var, bg=c['BG_CARD'], fg=c['TEXT_PRIMARY'],
                 insertbackground=c['TEXT_PRIMARY'], relief=tk.FLAT).pack(side=tk.LEFT, fill=tk.X, expand=True)
        _btn(prow, "送出", self._send_code).pack(side=tk.LEFT, padx=4)

        self.log_lbl = self._lbl(body, "", fg=c['TEXT_SECONDARY'], font=("Arial", 9), wraplength=510)
        self.log_lbl.pack(side=tk.BOTTOM, fill=tk.X)

        btns = tk.Frame(self.top, bg=c['BG_MAIN'], pady=10)
        btns.pack(fill=tk.X)
        inner = tk.Frame(btns, bg=c['BG_MAIN'])
        inner.pack()
        self.start_btn = _btn(inner, "開始登入", self.start, width=12)
        self.start_btn.pack(side=tk.LEFT, padx=6)
        _btn(inner, "取消", self.cancel, width=10).pack(side=tk.LEFT, padx=6)

    # ── 流程 ──
    def start(self):
        if self.session and (self.session.running or self.session.opened_terminal):
            return
        self.start_btn.state(['disabled'])
        self.log_lbl.config(text="")
        self._verified_deep = False
        try:
            self.session = AI.LoginSession(self.provider, self._on_session_event,
                                           use_device=bool(self.use_device.get()))
            self.session.start()
        except AI.AIError as e:
            self.log_lbl.config(text=e.message, fg=_ERR_COLOR)
            self.start_btn.state(['!disabled'])
            return
        except Exception as e:
            self.log_lbl.config(text=f"無法啟動登入：{e}", fg=_ERR_COLOR)
            self.start_btn.state(['!disabled'])
            return
        if self.session.opened_terminal:
            self.log_lbl.config(text="登入指令需要終端機，已自動開啟 Terminal 視窗執行，請依瀏覽器指示完成授權。")
        self.paste_frame.pack(fill=tk.X, pady=(8, 0))
        if self._t0 is None:
            self._t0 = time.monotonic()
            self._tick()
            self._after(_LOGIN_POLL_SEC * 1000, self._poll)

    def _on_session_event(self, kind, payload):       # 背景 thread
        self._post(self._handle_event, kind, payload)

    def _handle_event(self, kind, payload):
        if kind == 'url':
            if not self.url_var.get() or 'device' in payload or 'auth' in payload:
                self.url_var.set(payload)
            if not self.url_frame.winfo_ismapped():
                kw = {'before': self.paste_frame} if self.paste_frame.winfo_ismapped() else {}
                self.url_frame.pack(fill=tk.X, pady=(4, 0), **kw)
        elif kind == 'code':
            self.code_var.set(payload)
            if not self.code_frame.winfo_ismapped():
                self.code_frame.pack(fill=tk.X, pady=(6, 0))
        elif kind == 'line':
            if payload.strip():
                self.log_lbl.config(text=payload.strip()[:300], fg=self.c['TEXT_SECONDARY'])
        elif kind == 'tty_required':
            self.log_lbl.config(text="登入指令需要終端機，已自動開啟 Terminal 視窗執行。")
        elif kind == 'exit':
            if payload == 0:
                self._poll(force_now=True)
            else:
                self.log_lbl.config(text=f"登入程序結束（代碼 {payload}），可按「開始登入」重試。", fg=_ERR_COLOR)
                self.start_btn.state(['!disabled'])

    def _send_code(self):
        if self.session:
            self.session.send_input(self.paste_var.get())
            self.paste_var.set('')
            self.log_lbl.config(text="已送出授權碼，等待確認…", fg=self.c['TEXT_SECONDARY'])

    def _tick(self):
        if self._finished or self._t0 is None:
            return
        n = int(time.monotonic() - self._t0)
        self.wait_lbl.config(text=f"等待授權中…已等待 {n} 秒")
        if n >= _LOGIN_MAX_WAIT:
            self.log_lbl.config(text="等待逾時（5 分鐘），請重試。", fg=_ERR_COLOR)
            self._finish(False)
            return
        self._after(1000, self._tick)

    def _poll(self, force_now=False):
        if self._finished:
            return
        if not force_now:
            self._after(_LOGIN_POLL_SEC * 1000, self._poll)
        if self._polling:
            return
        self._polling = True
        sess = self.session
        trust_status = self.reason == 'not_logged_in'
        exited_ok = bool(sess and sess.exit_code == 0)
        need_deep = (not trust_status and not exited_ok and sess is not None and sess.opened_terminal
                     and time.monotonic() - self._last_deep >= _DEEP_VERIFY_EVERY)

        def _work():
            ok = False
            try:
                st = self.provider.get_status(force=True)
                if st.status == AI.READY:
                    if trust_status or exited_ok:
                        ok = True
                    elif need_deep:
                        self._last_deep = time.monotonic()
                        ok = self.provider.verify_session()
            except Exception:
                ok = False
            self._post(self._poll_done, ok)
        threading.Thread(target=_work, daemon=True).start()

    def _poll_done(self, ok):
        self._polling = False
        if ok and not self._finished:
            self.wait_lbl.config(text="授權完成")
            self._finish(True)

    def cancel(self):
        self._finish(False)

    def _finish(self, ok):
        if self._finished:
            return
        self._finished = True
        if self.session:
            self.session.stop()
        self._closed = True
        self._cancel_afters()
        try:
            self.top.destroy()
        except Exception:
            pass
        try:
            self.on_done(ok)
        except Exception as e:
            print(f"[AI] login on_done 失敗：{e}")

    def close(self):
        self._finish(False)


# ============================================================================
# 安裝對話框
# ============================================================================
class InstallDialog(_UIDispatch):
    def __init__(self, master, provider: AI.BaseCLIProvider, on_done, colors=None):
        self.c = dict(_DEFAULT_COLORS, **(colors or {}))
        self.provider = provider
        self.on_done = on_done
        self._finished = False
        self._cancel = AI.CancelToken()
        self.auto, self.opts = AI.pick_auto_install(provider)

        self.top = tk.Toplevel(master)
        self.top.title(f"安裝 {provider.label} CLI")
        self.top.configure(bg=self.c['BG_MAIN'])
        self.top.geometry("620x440")
        self.top.transient(master.winfo_toplevel())
        self.top.protocol("WM_DELETE_WINDOW", self.cancel)
        self._init_dispatch(self.top)
        self._build()

    def _build(self):
        c = self.c
        body = tk.Frame(self.top, bg=c['BG_MAIN'], padx=18, pady=14)
        body.pack(fill=tk.BOTH, expand=True)
        name = 'Claude Code CLI（claude）' if self.provider.key == 'claude' else 'OpenAI Codex CLI（codex）'
        tk.Label(body, text=f"缺少 {name}，AI 判讀需要先安裝。", font=("Arial", 12, "bold"),
                 fg=c['TEXT_PRIMARY'], bg=c['BG_MAIN'], anchor='w').pack(fill=tk.X)
        if self.auto:
            tk.Label(body, text=f"將以官方建議方式在背景安裝：{self.auto.display}", font=("Arial", 10),
                     fg=c['TEXT_SECONDARY'], bg=c['BG_MAIN'], anchor='w', wraplength=570,
                     justify=tk.LEFT).pack(fill=tk.X, pady=(6, 0))
        else:
            tk.Label(body, text="找不到可免 sudo 使用的 brew / npm，請用下列指令安裝（可複製，或直接在終端機執行）：",
                     font=("Arial", 10), fg=c['ACCENT_GOLD'], bg=c['BG_MAIN'], anchor='w', wraplength=570,
                     justify=tk.LEFT).pack(fill=tk.X, pady=(6, 0))
        for o in self.opts:
            row = tk.Frame(body, bg=c['BG_MAIN'])
            row.pack(fill=tk.X, pady=2)
            tk.Label(row, text=o.display + ("（需要 sudo）" if o.needs_sudo else ""), font=("Menlo", 10),
                     fg=c['TEXT_PRIMARY'], bg=c['BG_CARD'], anchor='w', padx=6).pack(side=tk.LEFT, fill=tk.X,
                                                                                     expand=True)
            _btn(row, "複製指令", lambda t=o.display: _copy(self.top, t)).pack(side=tk.LEFT, padx=4)
            if not self.auto:
                _btn(row, "在終端機執行", lambda t=o.display: self._run_in_terminal(t)).pack(side=tk.LEFT)

        self.prog = ttk.Progressbar(body, mode='indeterminate')
        self.prog.pack(fill=tk.X, pady=(10, 4))
        self.log = tk.Text(body, height=10, bg=c['BG_CARD'], fg=c['TEXT_SECONDARY'], relief=tk.FLAT,
                           font=("Menlo", 9), wrap=tk.WORD)
        self.log.pack(fill=tk.BOTH, expand=True)
        self.log.config(state=tk.DISABLED)

        btns = tk.Frame(self.top, bg=c['BG_MAIN'], pady=10)
        btns.pack(fill=tk.X)
        inner = tk.Frame(btns, bg=c['BG_MAIN'])
        inner.pack()
        if self.auto:
            self.go_btn = _btn(inner, "自動安裝", self.start, width=12)
            self.go_btn.pack(side=tk.LEFT, padx=6)
        _btn(inner, "重新偵測", self._recheck, width=10).pack(side=tk.LEFT, padx=6)
        _btn(inner, "取消", self.cancel, width=10).pack(side=tk.LEFT, padx=6)

    def _append(self, line):
        self.log.config(state=tk.NORMAL)
        self.log.insert(tk.END, line + "\n")
        self.log.see(tk.END)
        self.log.config(state=tk.DISABLED)

    def _run_in_terminal(self, cmd):
        import subprocess
        s = cmd.replace('\\', '\\\\').replace('"', '\\"')
        subprocess.Popen(['osascript', '-e', f'tell application "Terminal" to do script "{s}"',
                          '-e', 'tell application "Terminal" to activate'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._append("已在 Terminal 執行安裝指令；完成後請按「重新偵測」。")

    def start(self):
        self.go_btn.state(['disabled'])
        self.prog.start(12)
        self._append(f"$ {self.auto.display}")

        def _work():
            ok = AI.run_install(self.auto, lambda ln: self._post(self._append, ln), cancel=self._cancel)
            self._post(self._install_done, ok)
        threading.Thread(target=_work, daemon=True).start()

    def _install_done(self, ok):
        self.prog.stop()
        if ok:
            self._append("安裝完成，偵測中…")
            self._recheck()
        else:
            self._append("安裝失敗，請參考上方 log，或改用「複製指令」手動安裝。")
            self.go_btn.state(['!disabled'])

    def _recheck(self):
        def _work():
            st = self.provider.get_status(force=True)
            self._post(self._recheck_done, st)
        threading.Thread(target=_work, daemon=True).start()

    def _recheck_done(self, st):
        if st.status != AI.NOT_INSTALLED:
            self._finish(True)
        else:
            self._append("仍找不到 CLI 執行檔。")

    def cancel(self):
        self._finish(False)

    def close(self):
        self._finish(False)

    def _finish(self, ok):
        if self._finished:
            return
        self._finished = True
        self._cancel.cancel()
        self._closed = True
        self._cancel_afters()
        try:
            self.top.destroy()
        except Exception:
            pass
        self.on_done(ok)


# ============================================================================
# 管理模型
# ============================================================================
class ModelManagerDialog:
    def __init__(self, master, provider_key: str, on_change, colors=None):
        self.c = c = dict(_DEFAULT_COLORS, **(colors or {}))
        self.key = provider_key
        self.on_change = on_change
        self.top = tk.Toplevel(master)
        self.top.title(f"管理模型 - {AI.PROVIDER_LABELS[provider_key]}")
        self.top.configure(bg=c['BG_MAIN'])
        self.top.geometry("420x400")
        self.top.transient(master.winfo_toplevel())

        body = tk.Frame(self.top, bg=c['BG_MAIN'], padx=14, pady=12)
        body.pack(fill=tk.BOTH, expand=True)
        tk.Label(body, text="模型清單（存於 ai_settings.json；預設模型標示 *）", fg=c['TEXT_SECONDARY'],
                 bg=c['BG_MAIN'], font=("Arial", 10), anchor='w').pack(fill=tk.X)
        self.lb = tk.Listbox(body, bg=c['BG_CARD'], fg=c['TEXT_PRIMARY'], selectbackground="#3A3114",
                             relief=tk.FLAT, font=("Menlo", 11), activestyle='none')
        self.lb.pack(fill=tk.BOTH, expand=True, pady=6)
        row = tk.Frame(body, bg=c['BG_MAIN'])
        row.pack(fill=tk.X)
        self.new_var = tk.StringVar()
        tk.Entry(row, textvariable=self.new_var, bg=c['BG_CARD'], fg=c['TEXT_PRIMARY'],
                 insertbackground=c['TEXT_PRIMARY'], relief=tk.FLAT).pack(side=tk.LEFT, fill=tk.X, expand=True)
        _btn(row, "新增", self._add).pack(side=tk.LEFT, padx=4)
        row2 = tk.Frame(body, bg=c['BG_MAIN'])
        row2.pack(fill=tk.X, pady=(6, 0))
        _btn(row2, "刪除", self._remove).pack(side=tk.LEFT)
        _btn(row2, "設為預設", self._set_default).pack(side=tk.LEFT, padx=4)
        if provider_key == 'chatgpt':
            _btn(row2, "從 CLI 讀取", self._from_cli).pack(side=tk.LEFT)
        _btn(row2, "關閉", self.top.destroy).pack(side=tk.RIGHT)
        self.msg = tk.Label(body, text="", fg=c['TEXT_SECONDARY'], bg=c['BG_MAIN'], font=("Arial", 9), anchor='w')
        self.msg.pack(fill=tk.X, pady=(4, 0))
        self._reload()

    def _conf(self):
        return AI.load_settings()['providers'][self.key]

    def _reload(self):
        conf = self._conf()
        self.lb.delete(0, tk.END)
        for m in conf.get('models') or []:
            self.lb.insert(tk.END, f"{m}{'  *' if m == conf.get('default_model') else ''}")

    def _selected(self):
        sel = self.lb.curselection()
        if not sel:
            return None
        return (self._conf().get('models') or [])[sel[0]]

    def _save(self, fn):
        AI.update_settings(lambda s: fn(s['providers'][self.key]))
        self._reload()
        self.on_change()

    def _add(self):
        m = self.new_var.get().strip()
        if not m:
            return

        def _f(p):
            ms = p.setdefault('models', [])
            if m not in ms:
                ms.append(m)
            if not p.get('default_model'):
                p['default_model'] = m
        self._save(_f)
        self.new_var.set('')

    def _remove(self):
        m = self._selected()
        if not m:
            return

        def _f(p):
            p['models'] = [x for x in p.get('models', []) if x != m]
            if p.get('default_model') == m:
                p['default_model'] = p['models'][0] if p['models'] else ''
        self._save(_f)

    def _set_default(self):
        m = self._selected()
        if m:
            self._save(lambda p: p.__setitem__('default_model', m))

    def _from_cli(self):
        self.msg.config(text="讀取中…")

        def _work():
            ms = AI.get_provider(self.key).list_models()
            try:
                self.top.after(0, lambda: self._apply_cli(ms))
            except Exception:
                pass
        threading.Thread(target=_work, daemon=True).start()

    def _apply_cli(self, ms):
        try:
            if not self.top.winfo_exists():
                return
        except Exception:
            return
        if not ms:
            self.msg.config(text="CLI 未回傳模型清單")
            return

        def _f(p):
            p['models'] = list(ms)
            if p.get('default_model') not in ms:
                p['default_model'] = ms[0]
        self._save(_f)
        self.msg.config(text=f"已從 CLI 讀取 {len(ms)} 個模型")


# ============================================================================
# 主面板
# ============================================================================
class AIInterpretPanel(tk.Frame, _UIDispatch):
    def __init__(self, master, analysis_result: dict, verdict: dict, db=None, colors=None):
        self.c = c = dict(_DEFAULT_COLORS, **(colors or {}))
        tk.Frame.__init__(self, master, bg=c['BG_MAIN'])
        self._init_dispatch(self)
        self.result = analysis_result or {}
        self.verdict = verdict or {}
        self._db = db
        self._busy = False
        self._cancel = None
        self._t0 = None
        self._dialogs = []
        self._history = []
        self._status = {}

        self.symbol = self.result.get('symbol', '') or self.verdict.get('symbol', '')
        self.is_historical = bool(self.result.get('is_historical'))
        self.analysis_date = (self.result.get('analysis_date') if self.is_historical else None) \
            or self.verdict.get('data_date') or datetime.date.today().isoformat()

        s = AI.load_settings()
        lu = s.get('last_used') or {}
        prov = lu.get('provider') or s.get('default_provider') or 'claude'
        if prov not in AI.PROVIDERS:
            prov = 'claude'
        self.provider_var = tk.StringVar(value=AI.PROVIDER_LABELS[prov])
        self.model_var = tk.StringVar()
        self.mode_var = tk.StringVar(value=lu.get('mode') if lu.get('mode') in AI.MODES else 'full')
        self.history_var = tk.StringVar()
        self.web_var = tk.BooleanVar(value=bool(s.get('web_enabled', True)))
        self._web_cap = {}          # provider key -> (ok, reason)
        self._build()
        self._refresh_models(prefer=lu.get('model') if lu.get('provider') == prov else None)
        self._check_status()
        self._load_history()

    # ── 工具 ──
    def _lbl(self, parent, text, fg=None, font=("Arial", 11), **kw):
        return tk.Label(parent, text=text, fg=fg or self.c['TEXT_SECONDARY'], bg=self.c['BG_MAIN'],
                        font=font, **kw)

    def _prov_key(self):
        lab = self.provider_var.get()
        for k, v in AI.PROVIDER_LABELS.items():
            if v == lab:
                return k
        return 'claude'

    def _get_db(self):
        if self._db is None:
            from database import WatchlistDatabase
            self._db = WatchlistDatabase()
        return self._db

    # ── 版面 ──
    def _build(self):
        c = self.c
        wrap = tk.Frame(self, bg=c['BG_MAIN'], padx=14, pady=10)
        wrap.pack(fill=tk.BOTH, expand=True)
        tk.Label(wrap, text="AI 判讀", font=("Arial", 14, "bold"), fg=c['TEXT_TITLE'], bg=c['BG_MAIN'],
                 anchor='w').pack(fill=tk.X)
        tk.Label(wrap, text="透過本機 Claude Code / Codex CLI 以你的訂閱帳號判讀本報告；結果僅供參考，不影響任何評級與下單。",
                 font=("Arial", 9), fg=c['TEXT_SECONDARY'], bg=c['BG_MAIN'], anchor='w').pack(fill=tk.X, pady=(0, 8))

        grid = tk.Frame(wrap, bg=c['BG_MAIN'])
        grid.pack(fill=tk.X)
        grid.columnconfigure(1, weight=1)

        # 來源 + 狀態燈 + 帳號選單
        self._lbl(grid, "AI 來源").grid(row=0, column=0, sticky='w', pady=3)
        r0 = tk.Frame(grid, bg=c['BG_MAIN'])
        r0.grid(row=0, column=1, sticky='we', pady=3)
        self.prov_cb = ttk.Combobox(r0, textvariable=self.provider_var, state='readonly', width=12,
                                    values=[AI.PROVIDER_LABELS[k] for k in AI.PROVIDERS])
        self.prov_cb.pack(side=tk.LEFT)
        self.prov_cb.bind('<<ComboboxSelected>>', lambda e: self._on_provider_change())
        self.dot = tk.Label(r0, text="●", font=("Arial", 13), fg=_STATUS_STYLE['checking'][0], bg=c['BG_MAIN'])
        self.dot.pack(side=tk.LEFT, padx=(10, 2))
        self.status_lbl = self._lbl(r0, _STATUS_STYLE['checking'][1], font=("Arial", 10))
        self.status_lbl.pack(side=tk.LEFT)
        mb = ttk.Menubutton(r0, text="帳號")
        menu = tk.Menu(mb, tearoff=0)
        menu.add_command(label="重新登入", command=self._relogin)
        menu.add_command(label="登出", command=self._logout)
        menu.add_separator()
        menu.add_command(label="重新偵測", command=lambda: self._check_status(force=True))
        mb['menu'] = menu
        mb.pack(side=tk.LEFT, padx=8)

        # 模型
        self._lbl(grid, "模型").grid(row=1, column=0, sticky='w', pady=3)
        r1 = tk.Frame(grid, bg=c['BG_MAIN'])
        r1.grid(row=1, column=1, sticky='we', pady=3)
        self.model_cb = ttk.Combobox(r1, textvariable=self.model_var, width=22)
        self.model_cb.pack(side=tk.LEFT)
        _btn(r1, "管理模型", self._manage_models).pack(side=tk.LEFT, padx=8)

        # 模式
        self._lbl(grid, "判讀模式").grid(row=2, column=0, sticky='w', pady=3)
        r2 = tk.Frame(grid, bg=c['BG_MAIN'])
        r2.grid(row=2, column=1, sticky='we', pady=3)
        for k in AI.MODES:
            tk.Radiobutton(r2, text=AI.MODE_LABELS[k], value=k, variable=self.mode_var,
                           fg=c['TEXT_PRIMARY'], bg=c['BG_MAIN'], selectcolor=c['BG_CARD'],
                           activebackground=c['BG_MAIN'], activeforeground=c['TEXT_PRIMARY'],
                           font=("Arial", 11)).pack(side=tk.LEFT, padx=(0, 12))

        # 網路查詢
        self._lbl(grid, "網路查詢").grid(row=3, column=0, sticky='w', pady=3)
        r3 = tk.Frame(grid, bg=c['BG_MAIN'])
        r3.grid(row=3, column=1, sticky='we', pady=3)
        self.web_chk = tk.Checkbutton(r3, text="允許網路查詢", variable=self.web_var, command=self._on_web_toggle,
                                      fg=c['TEXT_PRIMARY'], bg=c['BG_MAIN'], selectcolor=c['BG_CARD'],
                                      activebackground=c['BG_MAIN'], activeforeground=c['TEXT_PRIMARY'],
                                      font=("Arial", 11))
        self.web_chk.pack(side=tk.LEFT)
        self.web_note = self._lbl(r3, "", font=("Arial", 9))
        self.web_note.pack(side=tk.LEFT, padx=8)

        # 補充問題
        self._lbl(grid, "補充問題").grid(row=4, column=0, sticky='nw', pady=3)
        self.q_text = tk.Text(grid, height=2, bg=c['BG_CARD'], fg=c['TEXT_PRIMARY'], relief=tk.FLAT,
                              insertbackground=c['TEXT_PRIMARY'], font=("Arial", 11), wrap=tk.WORD)
        self.q_text.grid(row=4, column=1, sticky='we', pady=3)

        # 按鈕列
        r4 = tk.Frame(wrap, bg=c['BG_MAIN'])
        r4.pack(fill=tk.X, pady=(8, 4))
        self.start_btn = _btn(r4, "開始判讀", self.start, width=12)
        self.start_btn.pack(side=tk.LEFT)
        self.cancel_btn = _btn(r4, "取消", self.cancel, width=8)
        self.cancel_btn.pack(side=tk.LEFT, padx=6)
        self.cancel_btn.state(['disabled'])
        _btn(r4, "複製結果", self._copy_result, width=10).pack(side=tk.LEFT)
        self.run_lbl = self._lbl(r4, "", fg=c['TEXT_TITLE'], font=("Arial", 10))
        self.run_lbl.pack(side=tk.LEFT, padx=12)

        # 歷史
        r5 = tk.Frame(wrap, bg=c['BG_MAIN'])
        r5.pack(fill=tk.X, pady=(4, 4))
        self._lbl(r5, "歷史判讀").pack(side=tk.LEFT)
        self.hist_cb = ttk.Combobox(r5, textvariable=self.history_var, state='readonly', width=58)
        self.hist_cb.pack(side=tk.LEFT, padx=8, fill=tk.X, expand=True)
        self.hist_cb.bind('<<ComboboxSelected>>', lambda e: self._show_history())

        # 結果
        self.meta_lbl = self._lbl(wrap, "", font=("Arial", 9), anchor='w')
        self.meta_lbl.pack(fill=tk.X, pady=(6, 2))
        box = tk.Frame(wrap, bg=c['BORDER_COLOR'], padx=1, pady=1)
        box.pack(fill=tk.BOTH, expand=True)
        self.out = tk.Text(box, bg=c['BG_CARD'], fg=c['TEXT_PRIMARY'], relief=tk.FLAT, wrap=tk.WORD,
                           font=("PingFang TC", 12), padx=10, pady=8, spacing1=2, spacing3=2)
        sb = ttk.Scrollbar(box, orient='vertical', command=self.out.yview)
        self.out.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.out.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.out.tag_configure('err', foreground=_ERR_COLOR)
        self.out.tag_configure('src_head', foreground=c['TEXT_TITLE'])
        self.out.tag_configure('link', foreground="#5FA8E0", underline=True)
        self.out.tag_bind('link', '<Enter>', lambda e: self.out.config(cursor='hand2'))
        self.out.tag_bind('link', '<Leave>', lambda e: self.out.config(cursor=''))
        self._set_output("尚未判讀。選擇來源與模式後按「開始判讀」。", meta="")

    def _set_output(self, text, meta=None, err=False, sources=None):
        self.out.config(state=tk.NORMAL)
        self.out.delete('1.0', tk.END)
        self.out.insert('1.0', text or '', ('err',) if err else ())
        if sources:
            self.out.insert(tk.END, "\n\n來源（點擊以瀏覽器開啟）：\n", ('src_head',))
            for i, src in enumerate(sources, 1):
                tag = f"link{i}"
                label = " · ".join(x for x in (src.get('source'), src.get('date') or '日期不明') if x)
                self.out.insert(tk.END, f"{i}. {src.get('title') or src.get('url')}（{label}）\n   ")
                self.out.insert(tk.END, src.get('url', ''), ('link', tag))
                self.out.insert(tk.END, "\n")
                self.out.tag_bind(tag, '<Button-1>', lambda e, u=src.get('url', ''): webbrowser.open(u))
        self.out.config(state=tk.DISABLED)
        if meta is not None:
            self.meta_lbl.config(text=meta)

    # ── 網路查詢 ──
    def _on_web_toggle(self):
        AI.update_settings(lambda st: st.__setitem__('web_enabled', bool(self.web_var.get())))
        self._update_web_note()

    def _update_web_note(self):
        cap = self._web_cap.get(self._prov_key())
        if cap is not None and not cap[0]:
            self.web_chk.config(state=tk.DISABLED)
            self.web_note.config(text=f"此來源網路查詢已停用：{cap[1]}", fg=_ERR_COLOR)
            return
        self.web_chk.config(state=tk.NORMAL)
        if self.web_var.get():
            self.web_note.config(text="含網路查詢，約需 1～3 分鐘", fg=self.c['TEXT_SECONDARY'])
        else:
            self.web_note.config(text="")

    def _web_effective(self, key):
        cap = self._web_cap.get(key)
        return bool(self.web_var.get()) and (cap is None or cap[0])

    # ── 來源 / 模型 / 狀態 ──
    def _on_provider_change(self):
        self._refresh_models()
        self._check_status()

    def _refresh_models(self, prefer=None):
        key = self._prov_key()
        conf = AI.load_settings()['providers'].get(key, {})
        models = list(conf.get('models') or [])
        self.model_cb['values'] = models
        cur = prefer or conf.get('default_model') or (models[0] if models else '')
        self.model_var.set(cur)

    def _manage_models(self):
        d = ModelManagerDialog(self, self._prov_key(), on_change=lambda: self._refresh_models(
            prefer=self.model_var.get() or None), colors=self.c)
        self._dialogs.append(d)

    def _show_status(self, key, info):
        if key != self._prov_key():
            return
        col, txt = _STATUS_STYLE.get(info.status if info else 'checking', _STATUS_STYLE['checking'])
        self.dot.config(fg=col)
        self.status_lbl.config(text=txt)

    def _check_status(self, force=False):
        key = self._prov_key()
        self._show_status(key, None)

        def _work():
            try:
                info = AI.get_provider(key).get_status(force=force)
            except Exception as e:
                info = AI.StatusInfo(AI.NOT_LOGGED_IN, str(e))
            self._status[key] = info
            self._post(self._show_status, key, info)
            if info.status != AI.NOT_INSTALLED:
                try:
                    self._web_cap[key] = AI.get_provider(key).web_capability()
                except Exception as e:
                    self._web_cap[key] = (False, str(e))
            self._post(self._update_web_note)
        threading.Thread(target=_work, daemon=True).start()

    def _relogin(self):
        key = self._prov_key()
        prov = AI.get_provider(key)
        if not prov.find_binary():
            self._open_install(prov, lambda ok: self._check_status(force=True))
            return
        self._open_login(prov, 'relogin', lambda ok: self._check_status(force=True))

    def _logout(self):
        key = self._prov_key()
        lab = AI.PROVIDER_LABELS[key]
        cli = 'Claude Code CLI' if key == 'claude' else 'Codex CLI'
        if not messagebox.askyesno("登出", f"確定要登出 {lab}？\n（這會登出本機 {cli}，終端機中的 {cli} 也需要重新登入）",
                                   parent=self):
            return

        def _work():
            try:
                AI.get_provider(key).logout()
            except Exception as e:
                print(f"[AI] logout 失敗：{e}")
            self._post(self._check_status, True)
        threading.Thread(target=_work, daemon=True).start()

    # ── 對話框（主執行緒）──
    def _open_login(self, provider, reason, done):
        d = LoginDialog(self, provider, reason, done, colors=self.c)
        self._dialogs.append(d)
        return d

    def _open_install(self, provider, done):
        d = InstallDialog(self, provider, done, colors=self.c)
        self._dialogs.append(d)
        return d

    def _blocking_dialog(self, opener, cancel):
        """背景 thread 呼叫：在主執行緒開對話框，阻塞等待結果。"""
        ev = threading.Event()
        box = {'ok': False, 'dlg': None}

        def _done(ok):
            box['ok'] = bool(ok)
            ev.set()

        def _open():
            box['dlg'] = opener(_done)
        self._post(_open)
        while not ev.wait(0.3):
            if self._closed or (cancel is not None and cancel.cancelled):
                dlg = box.get('dlg')
                if dlg is not None and not self._closed:
                    self._post(dlg.close)
                return False
        return box['ok']

    # ── 判讀 ──
    def start(self, provider_key=None):
        if self._busy:
            return
        key = provider_key or self._prov_key()
        if provider_key:
            self.provider_var.set(AI.PROVIDER_LABELS[key])
            self._refresh_models()
        model = self.model_var.get().strip()
        mode = self.mode_var.get() if self.mode_var.get() in AI.MODES else 'full'
        question = self.q_text.get('1.0', tk.END).strip()
        want_web = self._web_effective(key)
        settings = AI.update_settings(lambda s: s.__setitem__(
            'last_used', {'provider': key, 'model': model, 'mode': mode}))
        provider = AI.get_provider(key)
        result, verdict, symbol = self.result, self.verdict, self.symbol
        a_date, is_hist = self.analysis_date, self.is_historical
        try:
            db_path = self._get_db().db_name
        except Exception:
            db_path = None
        cancel = AI.CancelToken()
        self._cancel = cancel
        self._busy = True
        self.start_btn.state(['disabled'])
        self.cancel_btn.state(['!disabled'])
        self.prov_cb.state(['disabled'])
        self._t0 = time.monotonic()
        self._tick()
        meta_ctx = {'provider': key, 'model': model, 'mode': mode, 'question': question}
        self.run_lbl.config(text="整理區間變化中…")

        ensure_install = lambda p: self._blocking_dialog(lambda done: self._open_install(p, done), cancel)
        ensure_login = lambda p, reason: self._blocking_dialog(lambda done: self._open_login(p, reason, done),
                                                               cancel)

        def _work():
            from report_formatter import build_ai_report, build_history_context
            # 區間變化（程式計算）＋上次看法；失敗不擋判讀，只少帶這兩塊
            try:
                history = build_history_context(symbol, a_date, db_path=db_path)
            except Exception as e:
                print(f"[AI] 區間變化計算失敗：{e}")
                history = None
            try:
                report_md = build_ai_report(result, verdict, history=history)
            except Exception as e:
                self._post(self._on_error, AI.AIError(AI.ERR_OTHER, f"無法組成報告內容：{e}"), meta_ctx)
                return
            web, web_note = want_web, ''
            if web:
                ok, why = provider.web_capability()
                if not ok:
                    web, web_note = False, why
            theme = ((verdict.get('evidence') or {}).get('theme') or {}).get('theme_name') or ''
            web_scope = {'symbol': symbol, 'name': verdict.get('name') or result.get('name') or '',
                         'theme': theme, 'start': (history or {}).get('start_date'), 'end': a_date}
            prompt = AI.build_prompt(report_md, mode, question, a_date, is_hist, web=web,
                                     web_scope=web_scope, has_history=bool(history))
            timeout = int((settings.get('web_timeout_sec') or AI.WEB_TIMEOUT) if web
                          else (settings.get('timeout_sec') or AI.DEFAULT_TIMEOUT))
            meta_ctx.update({'web': web, 'web_note': web_note,
                             'gap': (history or {}).get('gap_trading_days'),
                             'branch': (history or {}).get('branch'),
                             'included_previous': bool((history or {}).get('included_previous'))})
            try:
                res = AI.run_interpretation(provider, prompt, model, timeout, cancel,
                                            ensure_install=ensure_install, ensure_login=ensure_login,
                                            web=web)
            except AI.AIError as e:
                self._post(self._on_error, e, meta_ctx)
                return
            except Exception as e:
                self._post(self._on_error, AI.AIError(AI.ERR_OTHER, f"未預期錯誤：{e}"), meta_ctx)
                return
            meta_ctx['web'] = res.web_used
            if res.web_note:
                meta_ctx['web_note'] = res.web_note
            body, sources = AI.finalize_response(res.text, res.web_used, meta_ctx['gap'],
                                                 fresh=meta_ctx['branch'] == 'fresh')
            res.text = body
            meta_ctx['sources'] = sources
            saved = None
            try:
                self._get_db().save_ai_interpretation(
                    symbol, a_date, key, model, mode, question,
                    res.prompt_chars, res.text, round(res.elapsed, 2),
                    web_enabled=res.web_used, sources=sources,
                    gap_trading_days=meta_ctx['gap'], included_previous=meta_ctx['included_previous'])
                saved = True
            except Exception as e:
                print(f"[AI] 判讀結果存檔失敗：{e}")
                saved = False
            self._post(self._on_success, res, meta_ctx, saved)
        threading.Thread(target=_work, daemon=True).start()

    def _tick(self):
        if not self._busy or self._t0 is None:
            return
        self.run_lbl.config(text=f"判讀中…已等待 {int(time.monotonic() - self._t0)} 秒", fg=self.c['TEXT_TITLE'])
        self._after(1000, self._tick)

    def _end_busy(self):
        self._busy = False
        self._cancel = None
        self.start_btn.state(['!disabled'])
        self.cancel_btn.state(['disabled'])
        self.prov_cb.state(['!disabled'])
        self.prov_cb.state(['readonly'])

    def _meta_text(self, provider, model, mode, elapsed, ts, web=None, gap=None, included_previous=None):
        extra = ""
        if web is not None:
            extra += "　網路查詢：" + ("有" if web else "無")
        if gap is not None:
            extra += f"　距上次 {gap} 交易日"
        elif included_previous is not None:
            extra += "　首次／重新判讀"
        if included_previous:
            extra += "（含上次看法）"
        return (f"來源：{AI.PROVIDER_LABELS.get(provider, provider)}　模型：{model or '（CLI 預設）'}　"
                f"模式：{AI.MODE_LABELS.get(mode, mode)}　耗時：{elapsed:.1f} 秒　時間：{ts}"
                + (f"　分析日期：{self.analysis_date}" if self.is_historical else "") + extra)

    def _on_success(self, res, ctx, saved):
        self._end_busy()
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.run_lbl.config(text="完成" + ("" if saved else "（存檔失敗）"),
                            fg=self.c['TEXT_SECONDARY'] if saved else _ERR_COLOR)
        meta = self._meta_text(ctx['provider'], ctx['model'], ctx['mode'], res.elapsed, ts,
                               web=ctx.get('web'), gap=ctx.get('gap'),
                               included_previous=ctx.get('included_previous'))
        if ctx.get('web_note'):
            meta += f"\n網路查詢未啟用：{ctx['web_note']}"
        self._set_output(res.text, meta=meta, sources=ctx.get('sources'))
        self._status[ctx['provider']] = AI.StatusInfo(AI.READY)
        self._show_status(ctx['provider'], self._status[ctx['provider']])
        self._load_history()

    def _on_error(self, e: AI.AIError, ctx):
        self._end_busy()
        self.run_lbl.config(text="", fg=self.c['TEXT_SECONDARY'])
        if e.kind == AI.ERR_CANCELLED:
            self.run_lbl.config(text="已取消")
            return
        msg = e.message
        if e.kind == AI.ERR_OTHER and e.detail and e.detail not in msg:
            msg += f"\n\n{e.detail[:500]}"
        self._set_output(msg, meta="", err=True)
        self._check_status()
        if e.kind == AI.ERR_QUOTA:
            other = AI.other_provider(ctx['provider'])
            if messagebox.askyesno("額度用盡", f"{e.message}\n\n要改用 {AI.PROVIDER_LABELS[other]} 判讀嗎？",
                                   parent=self):
                self.start(provider_key=other)

    def cancel(self):
        if self._cancel is not None:
            self._cancel.cancel()
            self.run_lbl.config(text="取消中…")

    def _copy_result(self):
        txt = self.out.get('1.0', tk.END).strip()
        meta = self.meta_lbl.cget('text')
        _copy(self, (meta + "\n\n" + txt) if meta else txt)
        self.run_lbl.config(text="已複製", fg=self.c['TEXT_SECONDARY'])

    # ── 歷史 ──
    def _load_history(self):
        sym = self.symbol

        def _work():
            try:
                rows = self._get_db().get_ai_interpretations(sym, limit=50)
            except Exception as e:
                print(f"[AI] 讀取歷史判讀失敗：{e}")
                rows = []
            self._post(self._apply_history, rows)
        threading.Thread(target=_work, daemon=True).start()

    def _apply_history(self, rows):
        self._history = rows
        vals = [f"{r.get('created_at', '')} · {AI.PROVIDER_LABELS.get(r.get('provider'), r.get('provider'))}"
                f"/{r.get('model') or '預設'} · {AI.MODE_LABELS.get(r.get('mode'), r.get('mode'))}"
                f" · 分析日 {r.get('analysis_date') or '—'}" for r in rows]
        self.hist_cb['values'] = vals
        self.history_var.set(f"共 {len(rows)} 筆" if rows else "尚無歷史判讀")

    def _show_history(self):
        i = self.hist_cb.current()
        if i < 0 or i >= len(self._history):
            return
        r = self._history[i]
        meta = self._meta_text(r.get('provider'), r.get('model'), r.get('mode'),
                               float(r.get('elapsed_sec') or 0), r.get('created_at', ''),
                               web=bool(r.get('web_enabled')) if r.get('web_enabled') is not None else None,
                               gap=r.get('gap_trading_days'),
                               included_previous=bool(r.get('included_previous'))
                               if r.get('included_previous') is not None else None)
        q = (r.get('question') or '').strip()
        text = (f"補充問題：{q}\n\n" if q else "") + (r.get('response') or '')
        try:
            import json as _json
            sources = _json.loads(r.get('sources') or '[]')
        except Exception:
            sources = []
        self._set_output(text, meta="[歷史] " + meta, sources=sources)

    # ── 關閉 ──
    def shutdown(self):
        if self._closed:
            return
        if self._cancel is not None:
            self._cancel.cancel()
        for d in list(self._dialogs):
            try:
                if hasattr(d, 'close'):
                    d.close()
                elif hasattr(d, 'top'):
                    d.top.destroy()
            except Exception:
                pass
        self._dialogs.clear()
        self._closed = True
        self._cancel_afters()
