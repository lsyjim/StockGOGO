"""
test_ai_interpreter.py — AI 判讀模組單元測試（全部 mock subprocess，不呼叫真的 CLI、不耗額度）

涵蓋：成功、未安裝、未登入、登入過期後自動重新登入並重送、逾時、取消、額度用盡。
執行：python -m pytest tests/test_ai_interpreter.py -q
"""
import json
import os
import subprocess
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai_interpreter as AI  # noqa: E402


# ── 測試夾具 ──────────────────────────────────────────────────────────────
@pytest.fixture
def settings_path(tmp_path):
    p = tmp_path / 'ai_settings.json'
    AI.save_settings(json.loads(json.dumps(AI.DEFAULT_SETTINGS)), str(p))
    return str(p)


@pytest.fixture(autouse=True)
def _clear_cache():
    AI.BaseCLIProvider._status_cache.clear()
    yield
    AI.BaseCLIProvider._status_cache.clear()


@pytest.fixture
def installed(monkeypatch):
    monkeypatch.setattr(AI, 'locate_binary', lambda name, configured='': f'/fake/bin/{name}')


class FakeRunner:
    """取代 run_command：依 argv 內容回傳預先排好的 CmdResult 或丟出 AIError。"""

    def __init__(self, script):
        self.script = script          # list of (matcher(argv)->bool, result_or_callable)
        self.calls = []

    def __call__(self, argv, **kw):
        self.calls.append((list(argv), kw))
        for i, (match, res) in enumerate(self.script):
            if match(argv):
                if isinstance(res, list):
                    r = res.pop(0) if len(res) > 1 else res[0]
                else:
                    r = res
                if callable(r):
                    r = r(argv, **kw)
                if isinstance(r, Exception):
                    raise r
                return r
        raise AssertionError(f"unexpected argv {argv}")


def _ok(stdout='', stderr='', rc=0):
    return AI.CmdResult(rc, stdout, stderr, 0.1)


def is_status(argv):
    return 'auth' in argv and 'status' in argv or ('login' in argv and 'status' in argv)


def is_interpret_claude(argv):
    return '-p' in argv


def is_interpret_codex(argv):
    return 'exec' in argv


CLAUDE_LOGGED_IN = _ok(json.dumps({'loggedIn': True, 'authMethod': 'claude.ai', 'subscriptionType': 'pro'}))
CLAUDE_LOGGED_OUT = _ok(json.dumps({'loggedIn': False}), rc=1)


def claude_result(text='判讀結果', is_error=False, status=None):
    return _ok(json.dumps({'type': 'result', 'is_error': is_error, 'api_error_status': status,
                           'result': text}), rc=1 if is_error else 0)


# ── 成功 ─────────────────────────────────────────────────────────────────
def test_claude_success_uses_stdin_empty_cwd_and_no_tools(settings_path, installed):
    run = FakeRunner([(is_status, CLAUDE_LOGGED_IN),
                      (is_interpret_claude, claude_result('一句話結論：偏多'))])
    prov = AI.ClaudeCLIProvider(settings_path, runner=run)
    res = AI.run_interpretation(prov, '報告內容', 'sonnet', timeout=30)
    assert res.text == '一句話結論：偏多'
    assert res.provider == 'claude' and res.prompt_chars == len('報告內容')
    argv, kw = [c for c in run.calls if '-p' in c[0]][0]
    assert kw['stdin_text'] == '報告內容'                 # 報告走 stdin
    assert '報告內容' not in ' '.join(argv)               # 不塞在命令列
    assert argv[argv.index('--model') + 1] == 'sonnet'
    assert argv[argv.index('--tools') + 1] == ''          # 關閉所有工具
    assert '--disallowedTools' in argv
    assert os.path.basename(kw['cwd']).startswith('sg_ai_claude_')
    assert not os.path.exists(kw['cwd'])                  # 暫存目錄用完即刪
    env = kw['env']
    assert not any(k.startswith('ANTHROPIC_') for k in env)   # 不走 API key / 外部端點


def test_codex_success_read_only_sandbox_and_skip_git(settings_path, installed):
    def _exec(argv, **kw):
        out = argv[argv.index('-o') + 1]
        with open(out, 'w', encoding='utf-8') as f:
            f.write('ChatGPT 判讀')
        assert os.listdir(kw['cwd']) == []             # 工作目錄是空的
        return _ok('ChatGPT 判讀')
    run = FakeRunner([(is_status, _ok('Logged in using ChatGPT')), (is_interpret_codex, _exec)])
    prov = AI.CodexCLIProvider(settings_path, runner=run)
    res = AI.run_interpretation(prov, 'R', 'gpt-6.3-astra', timeout=30)
    assert res.text == 'ChatGPT 判讀'
    argv, kw = [c for c in run.calls if 'exec' in c[0]][0]
    assert argv[argv.index('--sandbox') + 1] == 'read-only'
    assert '--skip-git-repo-check' in argv and argv[-1] == '-'
    assert 'OPENAI_API_KEY' not in kw['env']


def test_status_ready_is_cached(settings_path, installed):
    run = FakeRunner([(is_status, CLAUDE_LOGGED_IN)])
    prov = AI.ClaudeCLIProvider(settings_path, runner=run)
    assert prov.get_status().status == AI.READY
    assert prov.get_status().status == AI.READY
    assert len(run.calls) == 1                              # 第二次走快取
    prov.get_status(force=True)
    assert len(run.calls) == 2


# ── 未安裝 ───────────────────────────────────────────────────────────────
def test_not_installed_status_and_error(settings_path, monkeypatch):
    monkeypatch.setattr(AI, 'locate_binary', lambda name, configured='': None)
    prov = AI.ClaudeCLIProvider(settings_path, runner=FakeRunner([]))
    assert prov.get_status().status == AI.NOT_INSTALLED
    with pytest.raises(AI.AIError) as ei:
        AI.run_interpretation(prov, 'x', 'sonnet', ensure_install=lambda p: False)
    assert ei.value.kind == AI.ERR_NOT_INSTALLED
    assert '安裝' in ei.value.message


def test_not_installed_then_install_continues(settings_path, monkeypatch):
    state = {'installed': False}
    monkeypatch.setattr(AI, 'locate_binary',
                        lambda name, configured='': '/fake/claude' if state['installed'] else None)
    run = FakeRunner([(is_status, CLAUDE_LOGGED_IN), (is_interpret_claude, claude_result('ok'))])
    prov = AI.ClaudeCLIProvider(settings_path, runner=run)

    def _install(p):
        state['installed'] = True
        return True
    assert AI.run_interpretation(prov, 'x', 'sonnet', ensure_install=_install).text == 'ok'


def test_locate_binary_writes_back_cache(settings_path, monkeypatch):
    monkeypatch.setattr(AI, 'locate_binary', lambda name, configured='': '/opt/homebrew/bin/codex')
    AI.CodexCLIProvider(settings_path).find_binary()
    assert AI.load_settings(settings_path)['providers']['chatgpt']['bin_path'] == '/opt/homebrew/bin/codex'


# ── 未登入 ───────────────────────────────────────────────────────────────
def test_not_logged_in_prompts_login_then_runs(settings_path, installed):
    run = FakeRunner([(is_status, [CLAUDE_LOGGED_OUT, CLAUDE_LOGGED_IN]),
                      (is_interpret_claude, claude_result('登入後結果'))])
    prov = AI.ClaudeCLIProvider(settings_path, runner=run)
    reasons = []
    res = AI.run_interpretation(prov, 'x', 'sonnet',
                                ensure_login=lambda p, r: reasons.append(r) or True)
    assert reasons == ['not_logged_in']
    assert res.text == '登入後結果'


def test_not_logged_in_user_cancels_login(settings_path, installed):
    run = FakeRunner([(is_status, CLAUDE_LOGGED_OUT)])
    prov = AI.ClaudeCLIProvider(settings_path, runner=run)
    with pytest.raises(AI.AIError) as ei:
        AI.run_interpretation(prov, 'x', 'sonnet', ensure_login=lambda p, r: False)
    assert ei.value.kind == AI.ERR_NOT_LOGGED_IN
    assert not any('-p' in c[0] for c in run.calls)        # 沒登入就不送判讀


def test_codex_api_key_login_is_not_ready(settings_path, installed):
    run = FakeRunner([(is_status, _ok('Logged in using an API key - sk-***'))])
    st = AI.CodexCLIProvider(settings_path, runner=run).get_status()
    assert st.status == AI.NOT_LOGGED_IN and 'ChatGPT' in st.message


# ── 登入過期 → 自動重新登入並重送同一請求 ───────────────────────────────
def test_expired_relogin_and_resend_same_prompt(settings_path, installed):
    run = FakeRunner([(is_status, CLAUDE_LOGGED_IN),
                      (is_interpret_claude, [claude_result('Failed to authenticate. API Error: 401 OAuth '
                                                           'access token is invalid.', True, 401),
                                             claude_result('重送成功')])])
    prov = AI.ClaudeCLIProvider(settings_path, runner=run)
    reasons = []
    res = AI.run_interpretation(prov, '同一份報告', 'opus',
                                ensure_login=lambda p, r: reasons.append(r) or True)
    assert reasons == ['expired']
    assert res.text == '重送成功'
    sent = [c[1]['stdin_text'] for c in run.calls if '-p' in c[0]]
    assert sent == ['同一份報告', '同一份報告']


def test_expired_codex_stderr_classified(settings_path, installed):
    run = FakeRunner([(is_status, _ok('Logged in using ChatGPT')),
                      (is_interpret_codex, [_ok('', 'ERROR: unexpected status 401 Unauthorized: '
                                                    'refresh token expired', rc=1)])])
    prov = AI.CodexCLIProvider(settings_path, runner=run)
    with pytest.raises(AI.AIError) as ei:
        AI.run_interpretation(prov, 'x', '', ensure_login=lambda p, r: False)
    assert ei.value.kind == AI.ERR_NOT_LOGGED_IN
    assert AI.BaseCLIProvider._status_cache.get('chatgpt') is None   # READY 快取已失效


def test_relogin_only_once(settings_path, installed):
    fail = claude_result('401', True, 401)
    run = FakeRunner([(is_status, CLAUDE_LOGGED_IN), (is_interpret_claude, [fail, fail, fail])])
    prov = AI.ClaudeCLIProvider(settings_path, runner=run)
    n = []
    with pytest.raises(AI.AIError) as ei:
        AI.run_interpretation(prov, 'x', 'sonnet', ensure_login=lambda p, r: n.append(r) or True)
    assert ei.value.kind == AI.ERR_NOT_LOGGED_IN and n == ['expired']


# ── 額度用盡 ─────────────────────────────────────────────────────────────
def test_quota_claude(settings_path, installed):
    run = FakeRunner([(is_status, CLAUDE_LOGGED_IN),
                      (is_interpret_claude, claude_result("You've hit your limit · resets 5pm", True, 429))])
    with pytest.raises(AI.AIError) as ei:
        AI.run_interpretation(AI.ClaudeCLIProvider(settings_path, runner=run), 'x', 'sonnet')
    assert ei.value.kind == AI.ERR_QUOTA and '額度' in ei.value.message


def test_quota_codex(settings_path, installed):
    run = FakeRunner([(is_status, _ok('Logged in using ChatGPT')),
                      (is_interpret_codex, _ok('', "ERROR: You've hit your usage limit. Try again later.", rc=1))])
    with pytest.raises(AI.AIError) as ei:
        AI.run_interpretation(AI.CodexCLIProvider(settings_path, runner=run), 'x', '')
    assert ei.value.kind == AI.ERR_QUOTA


def test_other_error_includes_stderr_head(settings_path, installed):
    run = FakeRunner([(is_status, _ok('Logged in using ChatGPT')),
                      (is_interpret_codex, _ok('', 'boom ' * 300, rc=2))])
    with pytest.raises(AI.AIError) as ei:
        AI.run_interpretation(AI.CodexCLIProvider(settings_path, runner=run), 'x', '')
    assert ei.value.kind == AI.ERR_OTHER and len(ei.value.detail) <= 500


# ── 逾時 / 取消（mock subprocess.Popen，驗證子行程確實被中止）────────────
class HangingPopen:
    instances = []

    def __init__(self, *a, **kw):
        self.pid = 999999
        self.returncode = None
        self.killed = threading.Event()
        self.stdin_seen = kw.get('stdin')
        HangingPopen.instances.append(self)

    def communicate(self, input=None, timeout=None):
        if self.killed.wait(timeout):
            return '', ''
        raise subprocess.TimeoutExpired('cli', timeout)

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def send_signal(self, sig):
        self.returncode = -sig
        self.killed.set()


@pytest.fixture
def hanging(monkeypatch):
    HangingPopen.instances = []
    monkeypatch.setattr(AI.subprocess, 'Popen', HangingPopen)
    monkeypatch.setattr(AI.os, 'getpgid', lambda pid: (_ for _ in ()).throw(OSError()))
    return HangingPopen


def test_timeout_kills_process(hanging):
    t0 = time.monotonic()
    with pytest.raises(AI.AIError) as ei:
        AI.run_command(['claude', '-p'], stdin_text='x', timeout=1.0, label='Claude CLI')
    assert ei.value.kind == AI.ERR_TIMEOUT and '秒' in ei.value.message
    assert time.monotonic() - t0 < 5
    assert hanging.instances[0].killed.is_set()


def test_cancel_kills_process(hanging):
    tok = AI.CancelToken()
    threading.Timer(0.6, tok.cancel).start()
    t0 = time.monotonic()
    with pytest.raises(AI.AIError) as ei:
        AI.run_command(['codex', 'exec', '-'], stdin_text='x', timeout=60, cancel=tok)
    assert ei.value.kind == AI.ERR_CANCELLED
    assert time.monotonic() - t0 < 5
    assert hanging.instances[0].killed.is_set()


def test_cancel_through_run_interpretation(settings_path, installed):
    tok = AI.CancelToken()

    def _slow(argv, **kw):
        kw['cancel'].wait(5)
        raise AI.AIError(AI.ERR_CANCELLED, '已取消判讀。')
    run = FakeRunner([(is_status, CLAUDE_LOGGED_IN), (is_interpret_claude, _slow)])
    threading.Timer(0.3, tok.cancel).start()
    with pytest.raises(AI.AIError) as ei:
        AI.run_interpretation(AI.ClaudeCLIProvider(settings_path, runner=run), 'x', 'sonnet', cancel=tok)
    assert ei.value.kind == AI.ERR_CANCELLED


def test_missing_binary_in_popen(monkeypatch):
    def _raise(*a, **k):
        raise FileNotFoundError()
    monkeypatch.setattr(AI.subprocess, 'Popen', _raise)
    with pytest.raises(AI.AIError) as ei:
        AI.run_command(['/nope/claude'], label='claude')
    assert ei.value.kind == AI.ERR_NOT_INSTALLED


# ── 其他 ─────────────────────────────────────────────────────────────────
def test_build_prompt_modes_and_question():
    p = AI.build_prompt('# 2330', 'risk', question='法人在賣嗎？', analysis_date='2026-11-30',
                        is_historical=True)
    assert '風險檢查' in p and '2026-11-30' in p and '法人在賣嗎？' in p
    assert p.index('法人在賣嗎？') > p.index('===== 報告結束 =====')
    assert '需另行查證' in p
    assert '5 行以內' in AI.build_prompt('x', 'brief')
    assert '一句話結論' in AI.build_prompt('x', 'full')


def test_codex_list_models_from_cli(settings_path, installed):
    cat = {'models': [{'slug': 'b', 'visibility': 'list', 'priority': 2},
                      {'slug': 'hidden', 'visibility': 'hide', 'priority': 0},
                      {'slug': 'a', 'visibility': 'list', 'priority': 1}]}
    run = FakeRunner([(lambda a: 'debug' in a, _ok(json.dumps(cat)))])
    assert AI.CodexCLIProvider(settings_path, runner=run).list_models() == ['a', 'b']


def test_claude_list_models_from_settings(settings_path, installed):
    assert AI.ClaudeCLIProvider(settings_path).list_models() == ['sonnet', 'opus', 'haiku']


def test_ai_module_not_wired_into_trading():
    """AI 模組不得 import 決策/下單模組；決策/下單模組也不得 import AI 模組。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    banned = ('decision_engine', 'portfolio_engine', 'auto_trader', 'fubon_trading')
    for f in ('ai_interpreter.py', 'ai_panel.py'):
        src = open(os.path.join(root, f), encoding='utf-8').read()
        for b in banned:
            assert f'import {b}' not in src and f'from {b}' not in src, (f, b)
    for b in banned:
        path = os.path.join(root, f'{b}.py')
        if os.path.exists(path):
            src = open(path, encoding='utf-8').read()
            assert 'ai_interpreter' not in src and 'ai_panel' not in src, b
