"""
ai_interpreter.py — 完整分析報告的「AI 判讀」（透過本機官方 CLI，使用自己的訂閱帳號）

  Claude  ：Claude Code CLI 非互動模式  `claude -p`      （Claude 訂閱登入，非 API key）
  ChatGPT ：OpenAI Codex CLI 非互動模式 `codex exec`     （ChatGPT 帳號登入，非 API key）

鐵律
  1. AI 結果僅供顯示與存檔，絕不接進 decision_engine / portfolio_engine / auto_trader /
     fubon_trading。本模組不 import 任何上述模組。
  2. 不讀取、複製、解析或儲存 CLI 的憑證檔與 token；登入狀態完全交給 CLI 自己管理
     （只呼叫 `claude auth status` / `codex login status` 等 CLI 自帶指令）。
  3. 報告內容一律走 stdin；在空的暫存目錄執行；關閉工具與寫檔權限。

CLI 參數皆於 Claude Code 2.1.129、codex-cli 0.177.4 以 --help 實際確認。
"""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field

# ============================================================================
# 常數：狀態 / 錯誤種類
# ============================================================================
NOT_INSTALLED = 'NOT_INSTALLED'
NOT_LOGGED_IN = 'NOT_LOGGED_IN'
READY = 'READY'

ERR_NOT_INSTALLED = 'not_installed'
ERR_NOT_LOGGED_IN = 'not_logged_in'   # 未登入 / 登入過期
ERR_QUOTA = 'quota'
ERR_TIMEOUT = 'timeout'
ERR_CANCELLED = 'cancelled'
ERR_OTHER = 'other'

STATUS_CACHE_SEC = 600          # READY 快取 10 分鐘
DEFAULT_TIMEOUT = 180

MODES = ('full', 'risk', 'brief')
MODE_LABELS = {'full': '完整判讀', 'risk': '風險檢查', 'brief': '簡短摘要'}

# ============================================================================
# 指示文字（可依需求調整）
# ============================================================================
SYSTEM_ROLE = (
    "你是台股量化分析師，熟悉產業供應鏈與法人籌碼分析。"
    "你只做文字判讀，不使用任何工具、不讀寫檔案、不執行指令。"
)

COMMON_RULES = """\
規則：
- 只能依據下方報告內提供的數據判讀，不可自行計算新的數字，也不可捏造任何數據。
- 需要報告以外的資訊（例如產業動態、財報細節、新聞）時，明確標示「需另行查證」。
- 使用繁體中文回答。
- 不提供下單指令（不寫買幾張、掛什麼價）。
- 結尾不需要長篇免責聲明。"""

MODE_INSTRUCTIONS = {
    'full': """\
任務：完整判讀這份量化分析報告。輸出結構固定如下（使用 Markdown 小標題）：
1. 一句話結論
2. 支持的訊號 / 矛盾的訊號（分兩小段條列）
3. 主要風險
4. 評級是否合理及理由
5. 後續觀察重點""",
    'risk': """\
任務：風險檢查。只列出這份報告中的風險與反向訊號，依嚴重程度由高到低排序，
每項標註嚴重度（高／中／低）與報告中的依據。不需要列出利多。""",
    'brief': """\
任務：簡短摘要。用 5 行以內總結這份報告的重點與結論，不要超過 5 行。""",
}

QUESTION_TEMPLATE = """\

補充問題（請優先回答這一題，再依上述結構回答）：
{question}"""


def build_prompt(report_md: str, mode: str = 'full', question: str = '',
                 analysis_date: str = '', is_historical: bool = False) -> str:
    """組合送給 AI 的完整文字（由 stdin 傳入 CLI）。"""
    mode = mode if mode in MODE_INSTRUCTIONS else 'full'
    parts = [MODE_INSTRUCTIONS[mode], COMMON_RULES]
    if is_historical:
        parts.append(f"注意：這是歷史回溯分析，分析日期為 {analysis_date}。"
                     f"請以該日期當時的資訊狀態判讀，不要假設之後發生的事。")
    elif analysis_date:
        parts.append(f"分析日期：{analysis_date}")
    parts.append("===== 報告開始 =====\n" + (report_md or '').strip() + "\n===== 報告結束 =====")
    q = (question or '').strip()
    if q:
        parts.append(QUESTION_TEMPLATE.format(question=q))
    return "\n\n".join(parts)


# ============================================================================
# 設定檔 ai_settings.json（沒有任何密鑰）
# ============================================================================
SETTINGS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ai_settings.json')

DEFAULT_SETTINGS = {
    "default_provider": "claude",
    "providers": {
        "claude": {"enabled": True, "bin_path": "", "models": ["sonnet", "opus", "haiku"],
                   "default_model": "sonnet"},
        # 依本機 codex-cli 0.177.4 `codex debug models`（visibility=list）填入
        "chatgpt": {"enabled": True, "bin_path": "",
                    "models": ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.1-terra",
                               "gpt-6.1-sol", "gpt-6-astra", "gpt-6-sol", "gpt-6-luna",
                               "gpt-5.6-luna"],
                    "default_model": "gpt-6.3-astra"},
    },
    "timeout_sec": DEFAULT_TIMEOUT,
    "last_used": {"provider": "", "model": "", "mode": ""},
}

_settings_lock = threading.RLock()


def _deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_settings(path: str | None = None) -> dict:
    path = path or SETTINGS_PATH
    with _settings_lock:
        data = {}
        try:
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"[AI] ai_settings.json 讀取失敗，使用預設值：{e}")
        merged = _deep_merge(json.loads(json.dumps(DEFAULT_SETTINGS)), data)
        if not os.path.exists(path):
            save_settings(merged, path)
        return merged


def save_settings(settings: dict, path: str | None = None) -> None:
    path = path or SETTINGS_PATH
    with _settings_lock:
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


def update_settings(mutator, path: str | None = None) -> dict:
    """讀 → 修改 → 寫回（原子）。mutator(settings) 直接就地修改。"""
    with _settings_lock:
        s = load_settings(path)
        mutator(s)
        save_settings(s, path)
        return s


# ============================================================================
# 錯誤
# ============================================================================
class AIError(Exception):
    def __init__(self, kind: str, message: str, detail: str = ''):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.detail = detail

    def __str__(self):
        return self.message


def _stderr_head(text: str, n: int = 500) -> str:
    return (text or '').strip()[:n]


_AUTH_PATTERNS = re.compile(
    r"(401|403|unauthori[sz]ed|not logged in|please (log|sign) ?in|login required|"
    r"invalid[_ ]grant|token (is )?(invalid|expired)|expired token|refresh token|"
    r"oauth access token|authentication|failed to authenticate|re-?authenticate|"
    r"run `?(claude|codex) (auth )?login)", re.I)
_QUOTA_PATTERNS = re.compile(
    r"(429|usage limit|rate limit|rate_limit|quota|limit reached|hit your limit|"
    r"insufficient_quota|too many requests|credit balance|out of credits|"
    r"weekly limit|5-hour limit|usage cap)", re.I)


def classify_failure(provider_label: str, text: str) -> AIError:
    """依 CLI 輸出文字判斷錯誤種類，回傳中文訊息。"""
    if _QUOTA_PATTERNS.search(text or ''):
        return AIError(ERR_QUOTA, f"{provider_label} 的使用額度已用盡或達到速率上限，請稍後再試，或改用另一家來源。",
                       _stderr_head(text))
    if _AUTH_PATTERNS.search(text or ''):
        return AIError(ERR_NOT_LOGGED_IN, f"{provider_label} 尚未登入或登入已過期，需要重新授權。",
                       _stderr_head(text))
    return AIError(ERR_OTHER, f"{provider_label} 判讀失敗：{_stderr_head(text) or '（無錯誤輸出）'}",
                   _stderr_head(text))


# ============================================================================
# 取消權杖 + 子行程執行
# ============================================================================
class CancelToken:
    """跨執行緒取消。cancel() 會立即終止已登記的子行程。"""

    def __init__(self):
        self._ev = threading.Event()
        self._procs: list = []
        self._lock = threading.Lock()

    @property
    def cancelled(self) -> bool:
        return self._ev.is_set()

    def cancel(self):
        self._ev.set()
        with self._lock:
            procs = list(self._procs)
        for p in procs:
            kill_process(p)

    def wait(self, timeout: float) -> bool:
        return self._ev.wait(timeout)

    def register(self, proc):
        with self._lock:
            self._procs.append(proc)
        if self.cancelled:
            kill_process(proc)

    def unregister(self, proc):
        with self._lock:
            if proc in self._procs:
                self._procs.remove(proc)


def kill_process(proc, grace: float = 2.0):
    """終止子行程（含其行程群組，避免 node 子孫殘留）。"""
    if proc is None or proc.poll() is not None:
        return
    try:
        pgid = os.getpgid(proc.pid)
    except Exception:
        pgid = None
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            if pgid is not None and pgid != os.getpgid(0):
                os.killpg(pgid, sig)
            else:
                proc.send_signal(sig)
        except Exception:
            pass
        try:
            proc.wait(timeout=grace)
            return
        except Exception:
            continue


@dataclass
class CmdResult:
    returncode: int
    stdout: str
    stderr: str
    elapsed: float


def run_command(argv, *, stdin_text: str | None = None, timeout: float = DEFAULT_TIMEOUT,
                cancel: CancelToken | None = None, cwd: str | None = None,
                env: dict | None = None, label: str = 'CLI') -> CmdResult:
    """執行子行程；逾時 / 取消時確實中止（整個行程群組）。"""
    t0 = time.monotonic()
    try:
        proc = subprocess.Popen(
            argv, cwd=cwd, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf-8', errors='replace',
            start_new_session=True)
    except FileNotFoundError:
        raise AIError(ERR_NOT_INSTALLED, f"找不到 {label} 執行檔，請先安裝。")
    except OSError as e:
        raise AIError(ERR_OTHER, f"無法啟動 {label}：{e}")
    if cancel is not None:
        cancel.register(proc)
    deadline = t0 + timeout
    out, err = '', ''
    first = True
    try:
        while True:
            if cancel is not None and cancel.cancelled:
                kill_process(proc)
                raise AIError(ERR_CANCELLED, "已取消判讀。")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                kill_process(proc)
                raise AIError(ERR_TIMEOUT, f"{label} 超過 {int(timeout)} 秒未回應，已中止。"
                                           f"可在設定中調高 timeout_sec 後重試。")
            try:
                out, err = proc.communicate(input=stdin_text if first else None,
                                            timeout=min(0.5, max(remaining, 0.05)))
                break
            except subprocess.TimeoutExpired:
                first = False
                continue
    finally:
        if cancel is not None:
            cancel.unregister(proc)
    if cancel is not None and cancel.cancelled:
        raise AIError(ERR_CANCELLED, "已取消判讀。")
    return CmdResult(proc.returncode, out or '', err or '', time.monotonic() - t0)


# ============================================================================
# 執行檔定位（Finder / 捷徑啟動時 PATH 不完整）
# ============================================================================
def _nvm_bins() -> list:
    home = os.path.expanduser('~')
    out = []
    if os.environ.get('NVM_BIN'):
        out.append(os.environ['NVM_BIN'])
    nvm_dir = os.environ.get('NVM_DIR') or os.path.join(home, '.nvm')
    alias = os.path.join(nvm_dir, 'alias', 'default')
    try:
        with open(alias, encoding='utf-8') as f:
            ver = f.read().strip()
        if ver:
            cands = sorted(glob.glob(os.path.join(nvm_dir, 'versions', 'node', f'v{ver.lstrip("v")}*', 'bin')))
            out.extend(reversed(cands))
    except Exception:
        pass
    allv = glob.glob(os.path.join(nvm_dir, 'versions', 'node', '*', 'bin'))

    def _vkey(p):
        m = re.search(r'v(\d+)\.(\d+)\.(\d+)', p)
        return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)
    out.extend(sorted(allv, key=_vkey, reverse=True))
    return out


def common_bin_dirs() -> list:
    home = os.path.expanduser('~')
    dirs = [os.path.join(home, '.local', 'bin'),
            os.path.join(home, '.claude', 'local'),
            '/opt/homebrew/bin', '/usr/local/bin',
            os.path.join(home, '.npm-global', 'bin')]
    dirs.extend(_nvm_bins())
    seen, uniq = set(), []
    for d in dirs:
        if d and d not in seen:
            seen.add(d)
            uniq.append(d)
    return uniq


def _is_exec(p: str) -> bool:
    return bool(p) and os.path.isfile(p) and os.access(p, os.X_OK)


def locate_binary(name: str, configured: str = '') -> str | None:
    """設定檔路徑 → shutil.which → 常見路徑。"""
    if configured and _is_exec(os.path.expanduser(configured)):
        return os.path.expanduser(configured)
    w = shutil.which(name)
    if w and _is_exec(w):
        return w
    for d in common_bin_dirs():
        p = os.path.join(d, name)
        if _is_exec(p):
            return p
    return None


def augmented_path() -> str:
    """子行程 PATH：原 PATH + 常見路徑（npm 安裝的 CLI 需要找得到 node）。"""
    parts = [p for p in os.environ.get('PATH', '').split(os.pathsep) if p]
    for d in common_bin_dirs() + ['/usr/bin', '/bin', '/usr/sbin', '/sbin']:
        if d not in parts and os.path.isdir(d):
            parts.append(d)
    return os.pathsep.join(parts)


# ============================================================================
# Provider 抽象
# ============================================================================
@dataclass
class StatusInfo:
    status: str
    message: str = ''
    checked_at: float = field(default_factory=time.time)


@dataclass
class LoginSpec:
    argv: list
    needs_tty: bool
    device_argv: list | None = None   # 備援：device code 流程
    note: str = ''


@dataclass
class InstallOption:
    manager: str           # brew / npm / script
    argv: list
    display: str
    needs_sudo: bool = False


class BaseCLIProvider:
    key = ''
    label = ''
    bin_name = ''
    # 清除會干擾 CLI 自身登入的環境變數（例如被別的程式注入的 API key / proxy）
    env_drop_prefixes: tuple = ()
    env_drop_keys: tuple = ()

    _status_cache: dict = {}
    _status_lock = threading.Lock()

    def __init__(self, settings_path: str | None = None, runner=None):
        self.settings_path = settings_path
        self._run = runner or run_command

    # ── 設定 ──
    def _pconf(self) -> dict:
        return load_settings(self.settings_path)['providers'].get(self.key, {})

    # ── 執行檔 ──
    def find_binary(self) -> str | None:
        conf = self._pconf()
        p = locate_binary(self.bin_name, conf.get('bin_path', ''))
        if p and p != conf.get('bin_path'):
            try:
                update_settings(lambda s: s['providers'].setdefault(self.key, {}).__setitem__('bin_path', p),
                                self.settings_path)
            except Exception:
                pass
        return p

    def _bin_or_raise(self) -> str:
        p = self.find_binary()
        if not p:
            raise AIError(ERR_NOT_INSTALLED, f"尚未安裝 {self.label} 所需的 {self.bin_name} CLI。")
        return p

    def child_env(self) -> dict:
        env = {k: v for k, v in os.environ.items()
               if not any(k.startswith(px) for px in self.env_drop_prefixes)
               and k not in self.env_drop_keys}
        env['PATH'] = augmented_path()
        env.setdefault('HOME', os.path.expanduser('~'))
        env['NO_COLOR'] = '1'
        return env

    # ── 狀態 ──
    def get_status(self, force: bool = False) -> StatusInfo:
        now = time.time()
        if not force:
            with self._status_lock:
                c = self._status_cache.get(self.key)
            if c and c.status == READY and now - c.checked_at < STATUS_CACHE_SEC:
                return c
        if not self.find_binary():
            info = StatusInfo(NOT_INSTALLED, f"未安裝 {self.bin_name} CLI")
        else:
            try:
                info = self._check_login()
            except AIError as e:
                info = StatusInfo(NOT_INSTALLED if e.kind == ERR_NOT_INSTALLED else NOT_LOGGED_IN, e.message)
        with self._status_lock:
            if info.status == READY:
                self._status_cache[self.key] = info
            else:
                self._status_cache.pop(self.key, None)
        return info

    def invalidate_status(self):
        with self._status_lock:
            self._status_cache.pop(self.key, None)

    def _check_login(self) -> StatusInfo:
        raise NotImplementedError

    def verify_session(self, timeout: float = 60) -> bool:
        """送一次極短測試請求（僅在狀態指令不可靠時使用，會耗用少量額度）。"""
        try:
            out = self.interpret("只回覆 OK 兩個字母。", self.test_model(), timeout)
            return bool(out.strip())
        except AIError as e:
            if e.kind == ERR_NOT_LOGGED_IN:
                return False
            raise

    def test_model(self) -> str:
        return self._pconf().get('default_model', '')

    # ── 登入 / 登出 ──
    def login_command(self) -> LoginSpec:
        raise NotImplementedError

    def logout(self) -> str:
        raise NotImplementedError

    # ── 模型 ──
    def list_models(self) -> list:
        return list(self._pconf().get('models') or [])

    # ── 判讀 ──
    def interpret(self, prompt: str, model: str, timeout: int = DEFAULT_TIMEOUT,
                  cancel: CancelToken | None = None) -> str:
        raise NotImplementedError

    # ── 安裝 ──
    def install_options(self) -> list:
        raise NotImplementedError


def _empty_workdir(prefix: str) -> str:
    return tempfile.mkdtemp(prefix=prefix)


_SHARED_DIR = None
_shared_lock = threading.Lock()


def _shared_empty_dir() -> str:
    """狀態 / 登入 / 登出等短指令共用的空白工作目錄（避免每次都建新暫存目錄）。"""
    global _SHARED_DIR
    with _shared_lock:
        if not _SHARED_DIR or not os.path.isdir(_SHARED_DIR):
            _SHARED_DIR = tempfile.mkdtemp(prefix='sg_ai_')
        return _SHARED_DIR


class ClaudeCLIProvider(BaseCLIProvider):
    key = 'claude'
    label = 'Claude'
    bin_name = 'claude'
    # ANTHROPIC_BASE_URL / ANTHROPIC_API_KEY / CLAUDE_CODE_* 等若被外部注入，
    # 會讓 CLI 改走 API key 或別的端點；一律清除，只用 CLI 自己的訂閱登入。
    env_drop_prefixes = ('ANTHROPIC_', 'CLAUDE_CODE_', 'CLAUDE_AGENT_SDK')
    env_drop_keys = ('CLAUDECODE', 'CLAUDE_PID', 'CLAUDE_EFFORT')

    DISALLOWED_TOOLS = ('Bash,Edit,Write,MultiEdit,NotebookEdit,Read,Glob,Grep,'
                        'WebFetch,WebSearch,Task,Agent,TodoWrite,Skill')

    def _check_login(self) -> StatusInfo:
        exe = self._bin_or_raise()
        r = self._run([exe, 'auth', 'status', '--json'], timeout=30,
                      cwd=_shared_empty_dir(), env=self.child_env(), label='claude')
        try:
            data = json.loads(r.stdout.strip() or '{}')
        except Exception:
            data = None
        if isinstance(data, dict) and 'loggedIn' in data:
            if not data.get('loggedIn'):
                return StatusInfo(NOT_LOGGED_IN, "尚未登入 Claude")
            if data.get('authMethod') and data.get('authMethod') != 'claude.ai':
                return StatusInfo(NOT_LOGGED_IN, "目前不是用 Claude 訂閱帳號登入，請重新登入")
            return StatusInfo(READY, f"已就緒（{data.get('subscriptionType') or 'claude.ai'}）")
        # 狀態指令不可用 → 送一次極短測試請求
        return StatusInfo(READY, "已就緒") if self.verify_session() else StatusInfo(NOT_LOGGED_IN, "尚未登入 Claude")

    def test_model(self) -> str:
        return 'haiku'

    def login_command(self) -> LoginSpec:
        exe = self._bin_or_raise()
        # 不需 TTY：會自動開瀏覽器（localhost 回呼）並印出備援網址；
        # 若瀏覽器頁面顯示授權碼，可經 stdin 貼回。
        return LoginSpec([exe, 'auth', 'login', '--claudeai'], needs_tty=False,
                         note="將開啟瀏覽器進行 Claude 訂閱授權")

    def logout(self) -> str:
        exe = self._bin_or_raise()
        r = self._run([exe, 'auth', 'logout'], timeout=30, cwd=_shared_empty_dir(),
                      env=self.child_env(), label='claude')
        self.invalidate_status()
        return (r.stdout + r.stderr).strip()

    def build_interpret_argv(self, exe: str, model: str) -> list:
        argv = [exe, '-p',
                '--tools', '',
                '--disallowedTools', self.DISALLOWED_TOOLS,
                '--permission-mode', 'dontAsk',
                '--no-session-persistence',
                '--setting-sources', '',
                '--strict-mcp-config',
                '--system-prompt', SYSTEM_ROLE,
                '--output-format', 'json']
        if model:
            argv[2:2] = ['--model', model]
        return argv

    def interpret(self, prompt, model, timeout=DEFAULT_TIMEOUT, cancel=None) -> str:
        exe = self._bin_or_raise()
        wd = _empty_workdir('sg_ai_claude_')
        try:
            r = self._run(self.build_interpret_argv(exe, model), stdin_text=prompt, timeout=timeout,
                          cancel=cancel, cwd=wd, env=self.child_env(), label='Claude CLI')
        finally:
            shutil.rmtree(wd, ignore_errors=True)
        data = None
        try:
            data = json.loads(r.stdout.strip().splitlines()[-1]) if r.stdout.strip() else None
        except Exception:
            data = None
        if isinstance(data, dict):
            text = str(data.get('result') or '')
            status = data.get('api_error_status')
            if data.get('is_error') or r.returncode != 0:
                if status in (401, 403):
                    self.invalidate_status()
                    raise AIError(ERR_NOT_LOGGED_IN, "Claude 尚未登入或登入已過期，需要重新授權。", text[:500])
                if status == 429:
                    raise AIError(ERR_QUOTA, "Claude 的使用額度已用盡或達到速率上限，請稍後再試，或改用 ChatGPT。",
                                  text[:500])
                err = classify_failure('Claude', f"{text}\n{r.stderr}")
                if err.kind == ERR_NOT_LOGGED_IN:
                    self.invalidate_status()
                raise err
            if not text.strip():
                raise AIError(ERR_OTHER, "Claude 回傳空白結果。", _stderr_head(r.stderr))
            return text.strip()
        if r.returncode != 0:
            err = classify_failure('Claude', f"{r.stdout}\n{r.stderr}")
            if err.kind == ERR_NOT_LOGGED_IN:
                self.invalidate_status()
            raise err
        if not r.stdout.strip():
            raise AIError(ERR_OTHER, "Claude 回傳空白結果。", _stderr_head(r.stderr))
        return r.stdout.strip()

    def install_options(self) -> list:
        opts = []
        if locate_binary('brew'):
            opts.append(InstallOption('brew', [locate_binary('brew'), 'install', '--cask', 'claude-code'],
                                      'brew install --cask claude-code'))
        if locate_binary('npm'):
            opts.append(InstallOption('npm', [locate_binary('npm'), 'install', '-g', '@anthropic-ai/claude-code'],
                                      'npm install -g @anthropic-ai/claude-code',
                                      needs_sudo=not _npm_prefix_writable()))
        opts.append(InstallOption('script', ['/bin/bash', '-c', 'curl -fsSL https://claude.ai/install.sh | bash'],
                                  'curl -fsSL https://claude.ai/install.sh | bash'))
        return opts


class CodexCLIProvider(BaseCLIProvider):
    key = 'chatgpt'
    label = 'ChatGPT'
    bin_name = 'codex'
    # OPENAI_API_KEY 存在時可能改走 API key 計費；一律清除，只用 ChatGPT 帳號登入。
    env_drop_prefixes = ()
    env_drop_keys = ('OPENAI_API_KEY', 'CODEX_API_KEY', 'OPENAI_BASE_URL')

    def _check_login(self) -> StatusInfo:
        exe = self._bin_or_raise()
        r = self._run([exe, 'login', 'status'], timeout=30, cwd=_shared_empty_dir(),
                      env=self.child_env(), label='codex')
        txt = f"{r.stdout}\n{r.stderr}"
        low = txt.lower()
        if 'not logged in' in low:
            return StatusInfo(NOT_LOGGED_IN, "尚未登入 ChatGPT")
        if r.returncode == 0 and 'logged in' in low:
            if 'chatgpt' in low:
                return StatusInfo(READY, "已就緒（ChatGPT 帳號）")
            return StatusInfo(NOT_LOGGED_IN, "目前是用 API key 登入，請改用 ChatGPT 帳號登入")
        if r.returncode != 0:
            return StatusInfo(NOT_LOGGED_IN, "尚未登入 ChatGPT")
        return StatusInfo(READY, "已就緒") if self.verify_session() else StatusInfo(NOT_LOGGED_IN, "尚未登入 ChatGPT")

    def login_command(self) -> LoginSpec:
        exe = self._bin_or_raise()
        # 預設即「用 ChatGPT 帳號登入」：開瀏覽器 OAuth（本機 localhost 回呼），不需 TTY。
        # 備援：--device-auth（顯示驗證碼與網址）。
        return LoginSpec([exe, 'login'], needs_tty=False, device_argv=[exe, 'login', '--device-auth'],
                         note="將開啟瀏覽器，請選擇「用 ChatGPT 帳號登入」")

    def logout(self) -> str:
        exe = self._bin_or_raise()
        r = self._run([exe, 'logout'], timeout=30, cwd=_shared_empty_dir(),
                      env=self.child_env(), label='codex')
        self.invalidate_status()
        return (r.stdout + r.stderr).strip()

    def list_models(self) -> list:
        exe = self.find_binary()
        if exe:
            try:
                r = self._run([exe, 'debug', 'models'], timeout=30, cwd=_shared_empty_dir(),
                              env=self.child_env(), label='codex')
                data = json.loads(r.stdout)
                ms = data.get('models', []) if isinstance(data, dict) else data
                ms = [m for m in ms if isinstance(m, dict) and m.get('slug')
                      and m.get('visibility', 'list') == 'list']
                ms.sort(key=lambda m: m.get('priority', 999))
                slugs = [m['slug'] for m in ms]
                if slugs:
                    return slugs
            except Exception:
                pass
        return super().list_models()

    def build_interpret_argv(self, exe: str, model: str, workdir: str, outfile: str) -> list:
        argv = [exe, 'exec',
                '--sandbox', 'read-only',
                '--skip-git-repo-check',
                '--ephemeral',
                '--ignore-user-config',
                '--ignore-rules',
                '--color', 'never',
                '-C', workdir,
                '-o', outfile]
        if model:
            argv += ['--model', model]
        argv.append('-')   # prompt 從 stdin 讀
        return argv

    def interpret(self, prompt, model, timeout=DEFAULT_TIMEOUT, cancel=None) -> str:
        exe = self._bin_or_raise()
        wd = _empty_workdir('sg_ai_codex_')
        outdir = _empty_workdir('sg_ai_codex_out_')   # 輸出檔放工作目錄外，工作目錄保持空白
        outfile = os.path.join(outdir, 'last_message.txt')
        try:
            full = f"{SYSTEM_ROLE}\n\n{prompt}"
            r = self._run(self.build_interpret_argv(exe, model, wd, outfile), stdin_text=full,
                          timeout=timeout, cancel=cancel, cwd=wd, env=self.child_env(), label='Codex CLI')
            text = ''
            try:
                with open(outfile, encoding='utf-8', errors='replace') as f:
                    text = f.read().strip()
            except FileNotFoundError:
                text = ''
        finally:
            shutil.rmtree(wd, ignore_errors=True)
            shutil.rmtree(outdir, ignore_errors=True)
        if r.returncode != 0:
            err = classify_failure('ChatGPT', f"{r.stderr}\n{r.stdout}")
            if err.kind == ERR_NOT_LOGGED_IN:
                self.invalidate_status()
            raise err
        if not text:
            text = r.stdout.strip()
        if not text:
            err = classify_failure('ChatGPT', r.stderr)
            if err.kind != ERR_OTHER:
                raise err
            raise AIError(ERR_OTHER, "ChatGPT 回傳空白結果。", _stderr_head(r.stderr))
        return text

    def install_options(self) -> list:
        opts = []
        if locate_binary('brew'):
            opts.append(InstallOption('brew', [locate_binary('brew'), 'install', '--cask', 'codex'],
                                      'brew install --cask codex'))
        if locate_binary('npm'):
            opts.append(InstallOption('npm', [locate_binary('npm'), 'install', '-g', '@openai/codex'],
                                      'npm install -g @openai/codex',
                                      needs_sudo=not _npm_prefix_writable()))
        return opts


def _npm_prefix_writable() -> bool:
    npm = locate_binary('npm')
    if not npm:
        return False
    try:
        env = dict(os.environ, PATH=augmented_path())
        r = subprocess.run([npm, 'prefix', '-g'], capture_output=True, text=True, timeout=20, env=env)
        prefix = r.stdout.strip()
        lib = os.path.join(prefix, 'lib', 'node_modules')
        target = lib if os.path.isdir(lib) else prefix
        return bool(prefix) and os.access(target, os.W_OK)
    except Exception:
        return False


PROVIDERS = {'claude': ClaudeCLIProvider, 'chatgpt': CodexCLIProvider}
PROVIDER_LABELS = {'claude': 'Claude', 'chatgpt': 'ChatGPT'}


def get_provider(key: str, settings_path: str | None = None, runner=None) -> BaseCLIProvider:
    return PROVIDERS[key](settings_path=settings_path, runner=runner)


def other_provider(key: str) -> str:
    return 'chatgpt' if key == 'claude' else 'claude'


# ============================================================================
# 安裝
# ============================================================================
def pick_auto_install(provider: BaseCLIProvider):
    """回傳 (可自動安裝的 InstallOption 或 None, 全部選項)。需要 sudo / 無套件管理工具 → None。"""
    opts = provider.install_options()
    for o in opts:
        if o.manager in ('brew', 'npm') and not o.needs_sudo:
            return o, opts
    return None, opts


def run_install(option: InstallOption, on_line, cancel: CancelToken | None = None,
                timeout: float = 900) -> bool:
    """背景執行安裝，逐行回報 log。回傳是否成功。"""
    env = dict(os.environ, PATH=augmented_path(), HOMEBREW_NO_AUTO_UPDATE='1', NONINTERACTIVE='1')
    try:
        proc = subprocess.Popen(option.argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
                                env=env, start_new_session=True, cwd=os.path.expanduser('~'))
    except OSError as e:
        on_line(f"無法啟動安裝：{e}")
        return False
    if cancel:
        cancel.register(proc)
    t0 = time.monotonic()

    def _watchdog():
        while proc.poll() is None:
            if (cancel and cancel.cancelled) or time.monotonic() - t0 > timeout:
                kill_process(proc)
                return
            time.sleep(0.5)
    threading.Thread(target=_watchdog, daemon=True).start()
    try:
        for line in proc.stdout:
            on_line(line.rstrip())
        proc.wait()
    finally:
        if cancel:
            cancel.unregister(proc)
    return proc.returncode == 0


# ============================================================================
# 登入工作階段（非 TTY 子行程；必要時改用 Terminal）
# ============================================================================
_URL_RE = re.compile(r'https?://[^\s\'"<>]+')
_DEVICE_CODE_RE = re.compile(r'\b([A-Z0-9]{4}-[A-Z0-9]{4,5})\b')
_TTY_ERR_RE = re.compile(r'(raw mode|not a tty|isatty|requires? (an )?(interactive )?terminal|'
                         r'inappropriate ioctl|stdin is not)', re.I)


class LoginSession:
    """啟動 CLI 的登入指令，解析輸出中的網址與驗證碼。

    on_event(kind, payload)：kind ∈ {'line','url','code','exit','tty_required'}（背景執行緒呼叫）。
    """

    def __init__(self, provider: BaseCLIProvider, on_event, use_device: bool = False):
        self.provider = provider
        self.on_event = on_event
        self.use_device = use_device
        self.proc = None
        self.urls: list = []
        self.device_code = ''
        self.exit_code = None
        self.opened_terminal = False

    def start(self):
        spec = self.provider.login_command()
        argv = spec.device_argv if (self.use_device and spec.device_argv) else spec.argv
        if spec.needs_tty:
            self.open_in_terminal(argv)
            return
        self.proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding='utf-8', errors='replace', bufsize=1,
            env=self.provider.child_env(), cwd=_shared_empty_dir(),
            start_new_session=True)
        threading.Thread(target=self._reader, args=(argv,), daemon=True).start()

    def _reader(self, argv):
        buf = []
        try:
            for raw in iter(self.proc.stdout.readline, ''):
                line = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', raw).rstrip()
                buf.append(line)
                self.on_event('line', line)
                for u in _URL_RE.findall(line):
                    u = u.rstrip('.,)')
                    if u not in self.urls:
                        self.urls.append(u)
                        self.on_event('url', u)
                m = _DEVICE_CODE_RE.search(line)
                if m and not self.device_code and 'http' not in m.group(1).lower():
                    self.device_code = m.group(1)
                    self.on_event('code', self.device_code)
        except Exception:
            pass
        rc = self.proc.wait()
        self.exit_code = rc
        if rc != 0 and _TTY_ERR_RE.search("\n".join(buf)):
            self.on_event('tty_required', argv)
            self.open_in_terminal(argv)
            return
        self.on_event('exit', rc)

    def send_input(self, text: str):
        """把瀏覽器頁面顯示的授權碼送回 CLI（若 CLI 要求貼上）。"""
        if self.proc and self.proc.poll() is None and self.proc.stdin:
            try:
                self.proc.stdin.write(text.strip() + "\n")
                self.proc.stdin.flush()
            except Exception:
                pass

    def open_in_terminal(self, argv):
        """登入指令一定要 TTY 時：用 osascript 開 Terminal 視窗自動執行。"""
        import shlex
        cmd = " ".join(shlex.quote(a) for a in argv)
        env_unset = " ".join(f"-u {k}" for k in os.environ
                             if any(k.startswith(p) for p in self.provider.env_drop_prefixes)
                             or k in self.provider.env_drop_keys)
        full = f"env {env_unset} PATH={shlex.quote(augmented_path())} {cmd}"
        script_cmd = full.replace('\\', '\\\\').replace('"', '\\"')
        subprocess.Popen(['osascript',
                          '-e', f'tell application "Terminal" to do script "{script_cmd}"',
                          '-e', 'tell application "Terminal" to activate'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.opened_terminal = True

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        if self.proc is not None:
            kill_process(self.proc, grace=1.0)


# ============================================================================
# 判讀流程（含：未安裝 / 未登入 / 登入過期 → 自動重新登入後重送）
# ============================================================================
@dataclass
class InterpretResult:
    provider: str
    model: str
    text: str
    elapsed: float
    prompt_chars: int


def run_interpretation(provider: BaseCLIProvider, prompt: str, model: str,
                       timeout: int = DEFAULT_TIMEOUT, cancel: CancelToken | None = None,
                       ensure_install=None, ensure_login=None, max_relogin: int = 1) -> InterpretResult:
    """
    ensure_install(provider) -> bool、ensure_login(provider, reason) -> bool：
      由 UI 提供的阻塞式回呼（顯示對話框並等候結果）。reason ∈ {'not_logged_in','expired'}。
    """
    cancel = cancel or CancelToken()
    st = provider.get_status()
    if st.status == NOT_INSTALLED:
        if not ensure_install or not ensure_install(provider):
            raise AIError(ERR_NOT_INSTALLED, f"尚未安裝 {provider.label} 所需的 {provider.bin_name} CLI。")
        st = provider.get_status(force=True)
        if st.status == NOT_INSTALLED:
            raise AIError(ERR_NOT_INSTALLED, f"安裝後仍找不到 {provider.bin_name}，請確認安裝是否成功。")
    if cancel.cancelled:
        raise AIError(ERR_CANCELLED, "已取消判讀。")
    if st.status == NOT_LOGGED_IN:
        if not ensure_login or not ensure_login(provider, 'not_logged_in'):
            raise AIError(ERR_NOT_LOGGED_IN, f"{provider.label} 尚未登入，已取消判讀。")
    relogins = 0
    while True:
        if cancel.cancelled:
            raise AIError(ERR_CANCELLED, "已取消判讀。")
        t0 = time.monotonic()
        try:
            text = provider.interpret(prompt, model, timeout, cancel)
            return InterpretResult(provider.key, model, text, time.monotonic() - t0, len(prompt))
        except AIError as e:
            if e.kind == ERR_NOT_LOGGED_IN and relogins < max_relogin and ensure_login:
                relogins += 1
                provider.invalidate_status()
                if ensure_login(provider, 'expired'):
                    continue
            raise
