# 新版「科技藍」介面：安裝與使用

新介面與舊介面並存，共用同一個資料庫（`watchlist_v4.db`）與所有運算模組。
**舊介面 `python main.py` 完全不受影響**（沒有修改 main.py、theme.py 或任何 *_dialog / *_ui / *_gui 檔案）。

## 1. 安裝（只需一次）

```bash
pip install -r requirements-webui.txt
```

會安裝：
- `pywebview`：原生視窗（macOS 使用系統內建 WebKit，不需另外安裝瀏覽器）
- `psutil`：偵測舊介面是否同時執行

字型（Orbitron、Rajdhani、Noto Sans TC、JetBrains Mono）與圖表函式庫（TradingView Lightweight Charts v4.2.3）都已放在 `webui/static/` 內，不需連網下載。授權檔：`webui/static/fonts/OFL-*.txt`、`webui/static/vendor/lightweight-charts/LICENSE`。

## 2. 啟動

- 終端機：在專案資料夾執行 `python main_web.py`（加 `--debug` 可開啟網頁開發者工具）
- Finder：雙擊專案資料夾中的 `StockGOGO_WebUI.command`
  - 第一次可能需要「右鍵 → 打開」以通過 macOS 安全性提示
  - 會自動尋找已安裝 pywebview 的 Python（優先 `/opt/anaconda3/bin/python`）；也可設定環境變數 `STOCKGOGO_PYTHON` 指定
  - 沒有終端機時，輸出寫到 `log/webui_YYYYMMDD.log`
- 想放到 Dock／桌面：對 `StockGOGO_WebUI.command` 製作替身即可

## 3. 與舊介面同時開啟

可以同時開，但**建議只開一個**。新介面會偵測舊介面（每 30 秒檢查一次），偵測到時頂端顯示：

> 舊版介面也在執行中，建議只開一個，避免重複登入富邦與重複排程

安全設計：
- 新介面**不登入富邦**、**不執行 16:30 籌碼排程**，所以不會和舊介面重複登入或重複排程。
- 所有資料庫存取都有 15 秒 busy timeout，寫入遇到鎖定會退避重試 5 次；仍失敗會提示「資料庫忙碌…資料未寫入」，不會寫入一半。
- 不切換資料庫 journal 模式，資料庫檔格式與舊介面完全相同。

## 4. 新介面專屬檔案

| 檔案 | 說明 |
|---|---|
| `webui_settings.json` | 新介面設定（第一次啟動自動建立，已加入 .gitignore） |
| `.webui.lock` | 新介面執行中標記（含 PID，結束時自動刪除；殘留不影響下次啟動） |
| 資料表 `watchlist_groups`、`watchlist_group_members` | 自選股「族群」功能，啟動時自動建立（`CREATE TABLE IF NOT EXISTS`），不更動既有資料表與資料；舊介面不讀取 |

## 5. 下單安全設定

`webui_settings.json`：

```json
{ "webui_live_order_enabled": false }
```

- 預設 `false`：下單頁只能看報價、庫存與委託，送出按鈕停用並顯示「新介面下單尚未啟用」。
- 只有手動改成 JSON 的 `true`（不是字串 `"true"`）才會啟用；介面上沒有開關。
- 啟用後每一筆委託都會先顯示確認視窗（股票、買賣、價格、張數、預估金額），確認後才送出；確認碼 90 秒內有效且只能用一次，送出當下會再次檢查設定與登入狀態。
- 下單頁不顯示、不輸入任何帳號、密碼、憑證；登入沿用舊介面既有流程。**目前新介面不提供富邦登入**（登入視窗尚待設計，見 `docs/webui_pending_pages.md`），所以即使啟用也會顯示「尚未登入富邦」。

## 5-1. AI 判讀的 Token 與成本

- 每次判讀完成後，結果上方會顯示 Token 用量（輸入／快取讀取／快取寫入／輸出／合計）與預估成本（美元）。
- **Claude**：用量與成本由 Claude CLI 自己回報（`total_cost_usd`，依 API 牌價換算）。用訂閱帳號時不會另外按 token 扣款，這個數字是「等值成本」參考。
- **ChatGPT（Codex CLI）**：CLI 只回報總 token 數。要顯示成本，請在 `webui_settings.json` 填入該模型單價（美元／每百萬 token），例如：

  ```json
  { "ai_price_usd_per_1m": { "gpt-6.3-astra": { "blended": 5.0 } } }
  ```

  也可以填 `{"input": 2.5, "output": 10.0}`（僅在 CLI 有回報輸入／輸出拆分時使用）。沒填就只顯示 token 數。
- 用量只顯示在當次結果；歷史判讀（舊介面資料表）沒有存 token 用量。
- 為了取得用量，`ai_interpreter.py` 多了「把 CLI 已輸出的用量帶回來」的紀錄（`InterpretResult.usage`），判讀流程、提示詞、回傳文字都沒變，舊介面不受影響。

## 6. 測試

```bash
python -m pytest tests -q
```

新介面的單元測試在 `tests/test_webui_api.py`（不連網、不連富邦、不動真實資料庫）。
