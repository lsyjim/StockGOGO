"""新介面專屬設定（webui_settings.json；舊介面不讀這個檔）。

webui_live_order_enabled：新介面是否允許送出真實委託。預設 False，
只能由使用者手動把檔案中的值改成 true（介面上沒有開關）。
"""

import json
import os
import threading

from webui import PROJECT_DIR

SETTINGS_PATH = os.path.join(PROJECT_DIR, 'webui_settings.json')

DEFAULTS = {
    'webui_live_order_enabled': False,
    # AI 判讀成本估算用單價（美元／每百萬 token）。Claude CLI 會自己回報成本，不需設定；
    # ChatGPT（Codex CLI）只回報總 token 數，需在此填 blended 單價才會顯示預估成本，例如
    # {"gpt-6.3-astra": {"blended": 5.0}}；也可填 {"input": 2.5, "output": 10.0}。
    'ai_price_usd_per_1m': {},
}

_lock = threading.Lock()


def load(path: str | None = None) -> dict:
    path = path or SETTINGS_PATH
    data = dict(DEFAULTS)
    try:
        with open(path, 'r', encoding='utf-8') as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            data.update(raw)
    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"[WebUI] webui_settings.json 讀取失敗，使用預設值：{e}")
    return data


def ensure_file(path: str | None = None) -> None:
    """第一次啟動時寫出預設檔，方便使用者找到這個設定；既有檔案不覆寫。"""
    path = path or SETTINGS_PATH
    if os.path.exists(path):
        return
    with _lock:
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(DEFAULTS, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


def live_order_enabled(path: str | None = None) -> bool:
    """只有明確的 JSON true 才算啟用（字串 "true"、1 都不算）。"""
    return load(path).get('webui_live_order_enabled') is True


def ai_prices(path: str | None = None) -> dict:
    v = load(path).get('ai_price_usd_per_1m')
    return v if isinstance(v, dict) else {}
