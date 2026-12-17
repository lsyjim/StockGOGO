"""兩個介面同時開啟的偵測。

- 新介面：啟動時寫 .webui.lock（內含 PID），結束時刪除；殘留的 lock 以 PID 是否存活判斷。
- 舊介面：main.py 不能改，因此不靠 lock 檔，而是掃描行程：
  命令列最後一個 .py 參數是本專案的 main.py 的 Python 行程。
"""

import json
import os
import time

from webui import PROJECT_DIR

LOCK_PATH = os.path.join(PROJECT_DIR, '.webui.lock')

OLD_UI_WARNING = "舊版介面也在執行中，建議只開一個，避免重複登入富邦與重複排程"
OTHER_WEB_WARNING = "另一個新版介面已在執行中，建議只開一個"


def _pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return False


def _script_of(cmdline, cwd):
    """回傳命令列中被執行的 .py 腳本絕對路徑（找不到回 None）。"""
    for arg in (cmdline or [])[1:]:
        if arg.startswith('-'):
            continue
        if arg.endswith('.py'):
            p = arg if os.path.isabs(arg) else os.path.join(cwd or '', arg)
            return os.path.realpath(p)
        break
    return None


def find_old_ui_processes(process_iter=None, self_pid=None, project_dir=PROJECT_DIR):
    """回傳正在執行本專案 main.py 的 PID 清單。psutil 不可用時回傳 []（不阻擋啟動）。"""
    self_pid = self_pid or os.getpid()
    target = os.path.realpath(os.path.join(project_dir, 'main.py'))
    if process_iter is None:
        try:
            import psutil
        except ImportError:
            return []

        def process_iter():
            for p in psutil.process_iter(['pid', 'cmdline', 'cwd']):
                try:
                    yield p.info.get('pid'), p.info.get('cmdline'), p.info.get('cwd')
                except Exception:
                    continue
    found = []
    for pid, cmdline, cwd in process_iter():
        if pid == self_pid or not cmdline:
            continue
        exe = os.path.basename(cmdline[0]).lower()
        if 'python' not in exe:
            continue
        if _script_of(cmdline, cwd) == target:
            found.append(pid)
    return found


def read_lock(path: str = LOCK_PATH):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def acquire(path: str = LOCK_PATH) -> dict:
    """寫入 lock，回傳 {'other_web': bool, 'old_ui_pids': [...], 'warnings': [...]}。"""
    warnings = []
    other = read_lock(path)
    other_web = bool(other and other.get('pid') != os.getpid() and _pid_alive(int(other.get('pid') or 0)))
    if other_web:
        warnings.append(OTHER_WEB_WARNING)
    old = find_old_ui_processes()
    if old:
        warnings.append(OLD_UI_WARNING)
    if not other_web:
        try:
            tmp = path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump({'pid': os.getpid(), 'started_at': time.strftime('%Y-%m-%d %H:%M:%S')}, f)
            os.replace(tmp, path)
        except Exception as e:
            print(f"[WebUI] lock 檔寫入失敗（不影響使用）：{e}")
    return {'other_web': other_web, 'old_ui_pids': old, 'warnings': warnings}


def release(path: str = LOCK_PATH) -> None:
    info = read_lock(path)
    if info and info.get('pid') == os.getpid():
        try:
            os.remove(path)
        except FileNotFoundError:
            pass


def current_warnings() -> list:
    """執行中定期呼叫：偵測之後才啟動的舊介面。"""
    return [OLD_UI_WARNING] if find_old_ui_processes() else []
