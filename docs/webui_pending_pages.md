# 新介面（科技藍）待設計／待處理清單

> 範圍：`python main_web.py` 尚未實作、或只做了一部分的畫面與功能。
> 這些在新介面導覽列以**停用項目「設計中」**顯示，點擊會提示「請暫時在舊介面（python main.py）使用」。
> 行號以 `feature/webui-cyber` 分支建立時（commit `24f2733`）的檔案為準。
> 優先序：**高** = 日常操作必經、缺了就得回舊介面；**中** = 每週會用；**低** = 偶爾用或可用其他方式替代。

---

## 一、完全沒有設計稿的畫面

### 1. 富邦登入視窗　— 優先序：高
- **用途**：登入富邦證券（行情改用富邦即時報價、下單不需再登入）。新介面目前**完全不登入**，所以下單頁永遠是「未登入」，庫存／今日委託只能在舊介面看。
- **舊介面位置**：`fubon_trading.py` `startup_login_dialog()`（L1472，Toplevel L1500）；啟動時由 `main.py` `StockAnalysisApp._fubon_startup_login()`（L4935）自動開啟，或按標題列「Fubon」按鈕（L5662，`force=True`）手動開啟。
- **欄位／按鈕**：身分證字號、登入密碼、憑證檔（選擇憑證檔／瀏覽）、憑證密碼；核取「記住身分證字號與憑證路徑（不含密碼）」、「下次啟動不再詢問（仍可從『交易』選單手動登入）」；按鈕「這次跳過」「登入」。說明文字「登入後行情改用富邦即時報價，下單功能亦無需再次登入。」
- **呼叫的函式**：`FubonTrader.login()`；成功後設定 `fubon_trading._global_trader`（L1428），`get_trader()`（L1430）回傳同一個物件。
- **資料來源**：使用者輸入＋本機記住的身分證／憑證路徑設定檔（不含密碼）。
- **設計注意**：規格要求「帳號、密碼、憑證欄位不要出現在下單頁」→ 登入必須是**獨立的登入視窗**；且兩個介面同時開時不可各自登入（同一帳號兩個 SDK 連線）。建議新介面只在偵測到舊介面未執行時才允許登入。
- **新介面現況**：`webui/order_bridge.py` 只讀取本行程既有的 `_global_trader`，永遠不建立登入。

### 2. 訊號驗證視窗　— 優先序：中
- **用途**：T-4～T-1 樣本外重放，驗證近 4 個交易日的訊號在之後的命中率。
- **舊介面位置**：`signal_recall_ui.py` `SignalRecallWindow`（L34）；由 `main.py` 工具列「訊號驗證」按鈕（L5302）→ `_open_signal_recall_window()`（L5097）→ `open_signal_recall_window()`（L349）。
- **欄位／按鈕**：「清單來源」下拉（`_list_sources()`）、「開始驗證」；提示「※ 中長期為方向追蹤中，非最終結果」「⚠️ 此驗證基於目前自選股清單（非全市場中性樣本）」。
- **卡片／表格**：四日摘要（T-4 → T-1）卡片；四日合計｜短中長期命中；逐檔明細表欄位：日期、股票、名稱、等級（label）、T 收盤、T+1 收盤、漲跌％；**雙擊開完整報告**。
- **呼叫的函式**：`signal_recall.run_recall()`（L136）、`recent_trading_days()`（L115）、`summarize_by_date()`（L280）、`summarize_totals()`（L294）；快取表由 `ensure_cache_table()`（L42）建立。
- **資料來源**：watchlist、`analysis_history`、價格（DataSourceManager）、`signal_recall` 快取表。

### 3. 相關性分析　— 優先序：低
- **用途**：自選股報酬相關係數矩陣與分散化程度。
- **舊介面位置**：`main.py` `CorrelationDialog`（L4796），開啟函式 `StockAnalysisApp.show_correlation_analysis()`（L7122）。
- **⚠️ 發現**：目前舊介面**沒有任何按鈕或選單呼叫** `show_correlation_analysis()`（全專案搜尋無呼叫點），屬於無入口的既有功能。建議先確認是否仍需要。
- **內容**：標題「📊 自選股相關性分析」；分析結果：平均相關性、分散化程度；相關性熱圖（matplotlib）；「關閉」。
- **呼叫的函式**：`CorrelationAnalyzer.calculate_correlation_matrix(symbols, market)`。
- **資料來源**：自選股價格歷史（yfinance）。

### 4. 歷史分析報告（指定日期重跑分析）　— 優先序：中
- **用途**：以過去某一天為基準日重跑完整分析（回顧「當時系統會怎麼判」）。
- **舊介面位置**：`main.py` 左側「Date:」區塊 Today／Custom 單選（L5735 附近）、日期選擇器 `_show_date_picker()`（L6749，Toplevel L6751：年份、月份、日期、快捷「1週前／1月前／3月前／6月前」、確認、取消）、`_toggle_date_entry()`（L6740）。選 Custom 後按「完整報告」→ `show_analysis_report()`（L6610）會帶 `analysis_date`。
- 另有 `show_historical_analysis()`（L6841）同樣用途，但**目前無呼叫點**。
- **呼叫的函式**：`QuickAnalyzer.analyze_stock(symbol, market, analysis_date=...)`、`RecommendationDialog`。
- **新介面現況**：完整報告頁只做「今天」。需要在報告頁加日期選擇；注意舊介面在歷史日期**不寫回** watchlist（新介面若實作也要遵守）。

### 5. 自動交易　— 優先序：中（安全性高風險，設計前需另外討論）
- **用途**：模擬／實單自動交易、資金與風控參數、存股名單（忽略清單）、交易紀錄。
- **舊介面位置**：`auto_trader_gui.py` `AutoTraderGUI`（L56），`open_auto_trader_gui()`（L1731）；由 `main.py` 標題列「Auto」按鈕 → `_show_auto_trader()`（L5120）。
- **區塊與欄位**：
  - 🔐 模式與連線：運作模式（🔬 模擬模式／💰 實單模式）、身分證、密碼、憑證路徑、憑證密碼（**實單模式在此視窗直接輸入憑證**）、「🔌 連線/初始化」、狀態燈（⚪ 未連線／🟢 已連線／🔴 失敗）。
  - 💰 資金設定：初始資金、可交易金額上限、單一部位上限、「重置帳戶」。
  - 交易參數：停損百分比、最低盈虧比、只買高信心度 (High)、啟用零股交易、間隔。
  - 📋 自選股清單、📡 分析結果、「🔍 手動分析」、「▶️ 開始自動／⏹️ 停止自動」。
  - 🔒 存股名單（只看不動）：➕ 新增、➖ 移除、從自選股匯入、📝 更新備註、💾 儲存；說明「在此名單中的股票不會被自動交易」。
  - 📊 庫存與損益：總資產、現金餘額、資產市值、付出成本、未實現損益、報酬率；表格欄：代碼、名稱、股數、成本均價、現價、市值、損益。
  - 📝 交易紀錄：時間、股票、動作、價格、股數、金額、原因、狀態；🗑️ 清除 LOG、💾 匯出CSV、🔄 重新載入。
- **呼叫的函式**：`auto_trader.py`（AutoTrader 類別）、`fubon_trading.FubonTrader`。
- **資料來源**：`auto_trader_settings.json`、`ignore_list.json`、`trade_log.json`、`simulation_data.json`、`trailing_stop_data.json`。

### 6. 忽略清單管理　— 優先序：中
- **用途**：維護 `ignore_list.json`（自動交易「存股黑名單」：只看不動）。
- **舊介面位置**：`auto_trader_gui.py` 存股名單區塊：`_load_ignore_list()`（L1244）、`_save_ignore_list()`（L1260）、`_add_to_ignore`、`_remove_from_ignore`、`_update_ignore_note`、`_import_from_watchlist`。
- **欄位**：股票代碼、備註；勾選清單「勾選要加入存股名單的股票：」。
- **新介面現況**：自選清單頁可「加入忽略清單」（批次）並顯示數量；**移除與備註編輯**尚未做（「管理忽略清單 · 設計中」停用）。
- **注意**：設計稿的說明「掃描時略過，不會出現在排行」與實際用途不同——現有程式中忽略清單只影響**自動交易**，掃描與排行不會略過。新介面已依實際用途改寫說明。

### 7. AI 判讀設定（模型清單管理、登入狀態）　— 優先序：中
- **舊介面位置**：`ai_panel.py`
  - `ModelManagerDialog`（L464）：由 AI 面板「管理模型」開啟（L796）。內容：模型清單（存於 `ai_settings.json`；預設模型標示 *）、從 CLI 讀取模型、增刪、設預設。
  - `LoginDialog`（L112）：AI 面板偵測未登入時開啟（L852）。開始登入、「改用驗證碼方式（瀏覽器無法自動回呼時使用）」、授權碼輸入、等待狀態（最長 5 分鐘）。
  - `InstallDialog`（L336）：缺少 CLI 時開啟（L857），背景以官方方式安裝。
- **呼叫的函式**：`ai_interpreter` 的 `ensure_install`、`login`、模型清單相關函式。
- **新介面現況**：AI 面板可選來源／模型／模式並判讀；遇到未安裝或未登入時只顯示訊息與提示「請在舊介面完成登入」。

### 8. 系統設定　— 優先序：低
- **舊介面現況**：沒有單一的設定視窗；設定分散在 `config.py`（常數）、`ai_settings.json`、`auto_trader_settings.json`、富邦登入記住的設定、`theme.py`。
- **新介面**：`webui_settings.json` 目前只有 `webui_live_order_enabled`（預設 false），介面上**刻意不提供開關**，只能手動改檔。
- **建議**：設計時決定哪些設定要開放在 UI；`webui_live_order_enabled` 建議維持只能改檔，或加上二次確認。

### 9. R 軌持倉登記　— 優先序：中
- **用途**：登記／移除 R 軌持倉（`r_positions.json`），儀表板顯示「R 持倉倒數」。
- **舊介面位置**：`main.py` `_show_r_positions_dialog()`（L7745）；點儀表板「R 持倉倒數」卡片開啟（L5832）。
- **欄位**：表格欄：代碼、進場日、第 N/10 天、出場日；輸入：代碼、進場日；按鈕：新增/更新、移除選取、關閉。
- **呼叫的函式**：`load_r_positions()`（L692）、`_trading_calendar_days()`（L7674）、`r_track` 模組。
- **新介面現況**：導覽列「R 軌持倉 · 設計中」。

### 10. 錯誤、確認與提示對話框　— 優先序：高（樣式）
- **舊介面**：`messagebox` 共約 93 處：`main.py` 47、`auto_trader_gui.py` 23、`fubon_trading.py` 18、`signal_recall_ui.py` 3、`ai_panel.py` 2。種類：警告（showwarning「警告／提示」）、錯誤（showerror「錯誤」）、資訊（showinfo「成功／刷新完成／登入成功」）、確認（askyesno「確認」，例如移除自選股）。另有載入中小視窗（`show_analysis_report` L6648、`show_historical_analysis` L6866）、滑鼠提示 tooltip（`_tip` L5212、清單 L7995）。
- **新介面現況**：已有統一的 toast（資訊／成功／警告／錯誤）、modal 確認框、頁內 busy 指示，但**樣式未經設計稿確認**（自行依科技藍元件延伸）。需要正式的錯誤／確認／載入樣式規範。

---

## 二、有設計稿但部分功能尚無資料來源或現有功能

| 項目 | 狀況 | 建議 |
|---|---|---|
| 總覽：櫃買指數 | yfinance `^TWOII` 無資料，現有模組無其他來源 → 顯示「—」並附說明 | 找 TPEx 官方來源後新增 |
| 總覽：外資買賣超（全市場） | 現有模組只有個股法人資料，沒有全市場合計 → 顯示「— 億」 | 由 TWSE 三大法人買賣金額統計新增 |
| 完整報告：04「技術／籌碼／基本／量價」四條分數 | `build_verdict` 沒有這四個分數；改用實際的方向／位置／時機三層分數與裁決軌跡 | 若要四條，需在 report_formatter 新增（會牽動評分，需另評估） |
| 完整報告：05 價位分布圖（POC） | `build_verdict.volume_profile` 只有量能數值，沒有價位分布 → 以數值列表呈現 | 需新增價量分布計算（僅顯示） |
| 完整報告：09 R 軌區塊 | 舊報告有、設計稿沒有 → 新介面未呈現 | 需補設計 |
| 回測：交易明細 | `BacktestEngine` 四個策略只回傳指標與淨值，不回傳逐筆交易 → 表格顯示說明 | 引擎需回傳 trades（不影響指標計算） |
| 回測：匯出交易明細 CSV、組合回測 | 舊介面回測沒有這兩個功能 → 依規格隱藏 | `portfolio_backtest.py` 有組合回測引擎但無 UI，可評估接上 |
| 下單：漲停／跌停 | 公開行情來源不含漲跌停價 → 顯示「— / —」 | 登入富邦後可從 SDK 報價取得 |
| 下單：買一／賣一 | 只有登入富邦時才有 | 同上 |
| 總覽 K 線：3Y 區間 | 設計稿只有 3M/6M/1Y；新增 3Y 以對應舊介面 Period 選項 | 確認是否保留 |
| 舊介面「Market: TW/US」 | 新介面只做台股 | 確認美股是否仍需要 |
| 自選清單：自訂排序（上移／下移／移到頂端／底端） | 舊介面 `move_watchlist_up` 等（L7833～L7859）；新介面只能「依自訂順序」排序顯示，不能調整 | 需設計拖曳排序 |
| 題材雷達：分頁切換列 | 設計稿各題材頁之間沒有切換方式；新介面在標題下加「總覽／四象限／排行與推薦」分頁 | 確認位置與樣式 |
| 題材雷達：自選清單頁的「族群」 | Watchlist 設計稿仍是「族群」；依題材雷達規格改為「題材篩選」與「所屬題材」標籤，移除族群新增／移動 | 更新 Watchlist 設計稿 |
| 題材雷達：concept_map.json 匯出／匯入 | 後端與 API 已完成（`themes.export_concept_map`／`import_concept_map`），畫面尚未放按鈕（規格列為最低優先） | 補在題材總覽工具列 |
| 題材雷達：題材排序（拖曳） | 後端 `reorder_themes` 已有；畫面只有子題材上移／下移 | 需設計題材拖曳排序 |
| 自選清單「乖離」欄位寫回 | 舊介面寫回 `watchlist.bias_20` 取自不存在的 `result['bias']`，恆為 0（既有行為，未改）；題材雷達改讀 `mean_reversion.bias_analysis.bias_20` | 若要修正舊介面寫回需改 main.py（另案） |
| 總覽工具列：ADX、籌碼新鮮度圓點、上次掃描 | 舊介面 `_refresh_top_indices`（L5356）、`_refresh_chip_freshness`（L5423） | 可加到總覽標題列 |

---

## 二之一、題材雷達（feature/theme-radar）已完成範圍

- 頁面：題材總覽（熱圖＋KPI＋今日精選股＋差一項）、題材明細（子題材收合、成分股增刪、改名、刪除、子題材排序、報告欄、★加入自選）、四象限、排行與推薦、個股彈窗。
- 共用分析報告快照：`analysis_snapshot`；自選清單、完整報告、總覽評級卡、AI 判讀、題材各頁、個股彈窗都讀同一份；重新分析推送 `snapshot_updated`。
- 定義文件：`docs/theme_radar_definitions.md`。資料匯入：`scripts/import_theme_radar.py`（先備份、唯讀開來源、`--dry-run`、可重跑）。

---

## 三、只存在於 main.py tkinter 類別、新介面無法直接呼叫的邏輯（建議抽出，本次未改）

> 本次依規定**沒有修改 main.py**。下列邏輯新介面目前以「照舊介面流程呼叫同一批函式」的方式複製了**流程編排**（不含任何計算），長期建議抽成服務函式，兩個介面共用，避免日後兩邊不一致。

| # | 邏輯 | 位置 | 新介面現況 | 建議抽出方式 |
|---|---|---|---|---|
| 1 | 完整報告寫回（組 recommendation、scan vs report 差異說明、save_analysis、update_recommendation、update_quant_data） | `StockAnalysisApp.show_analysis_report()` L6610 內 | `webui/analysis.py::write_back`（經 `snapshot_service.ensure_snapshot`）照同順序呼叫 `_compose_recommendation`（L779）、`_scan_vs_report_note`（L812）與 `WatchlistDatabase` 方法 | 抽成 `report_service.write_back(db, symbol, result)` |
| 2 | 全清單掃描編排（批次預抓、籌碼 daily_update、題材暖機、8 執行緒、persist_r_signal、橫斷面 RS 排名） | `refresh_all_watchlist_analysis()` L6891 | `webui/analysis.py::scan_watchlist` 照同順序呼叫 | 抽成 `scan_service.scan(symbols, progress_cb, cancel_cb)` |
| 3 | 自選股分類與篩選（verdict、grade、is_sell/is_skip、A/B/◆R/賣出） | `_classify_stock()` L7393、`_verdict_from_text()` L7441（staticmethod）、`_row_matches()` L7472 | 分類直接呼叫 `_stored_verdict`、`StockAnalysisApp._verdict_from_text`；篩選條件在前端照抄 | 抽成模組層級 `classify_row()`、`passes_filter()` |
| 4 | 啟動時籌碼補洞、每日 16:30 籌碼排程 | `_chip_startup_init()` L4986、`_schedule_daily_chip_update()` L5054 | **新介面刻意不執行**（避免與舊介面重複排程）；只在「全部重新分析」時照舊介面做 daily_update | 抽成 `chip_scheduler` 單例＋跨行程鎖，讓任一介面執行、另一個自動略過 |
| 5 | 富邦登入流程 | `_fubon_startup_login()` L4935 → `startup_login_dialog()` | 不支援 | 把 tk 對話框與登入邏輯分離（`fubon_trading.login_with_saved_profile()`）＋跨行程「已登入」旗標 |
| 6 | 新增自選股驗證（上限 100、名稱查詢） | `add_to_watchlist()` L7255 | `webui/watchlist.py::add_stocks` 依同規則實作 | 抽成 `watchlist_service.add()` |
| 7 | 自選順序調整 | `move_watchlist_up/down/to_top/...` L7833～ | 未實作 | 抽成 `watchlist_service.move(symbol, where)` |
| 8 | 交易日曆、R 持倉倒數 | `_trading_calendar_days()` L7674、`_show_r_positions_dialog()` L7745 | 未實作 | 抽成 `r_track` 的模組函式 |
| 9 | K 線資料讀取（Period → yfinance） | `plot_chart()` L5946 | `webui/market.py::get_chart` 以相同 yfinance 呼叫實作 | 抽成 `chart_data(symbol, period)` |
| 10 | 大盤／ADX 工具列數值 | `_refresh_top_indices()` L5356 | 只做加權指數 | 抽成 `market_service.top_indices()` |

---

## 四、建議設計順序

1. 富邦登入視窗（高）＋錯誤／確認對話框規範（高）
2. 歷史分析報告（在完整報告加日期）、訊號驗證、R 軌持倉、忽略清單管理、AI 判讀設定（中）
3. 自動交易（中，需先討論實單安全設計）
4. 相關性分析、系統設定（低）
