# 題材雷達 · 指標定義

本文件定義題材雷達（THEME RADAR）各頁面上每個數字的算法。程式依本文件**重新撰寫**
（`webui/theme_scan.py`、`webui/themes.py`），沒有複製或引用任何外部專案程式碼。

> **核心原則**
> 1. 題材層的動能、法人、背離、強勢比例等聚合數字**只供顯示，不參與任何評分**。
> 2. 個股的評級、分數、訊號、建議一律讀**共用分析報告快照**（`webui/snapshot_service.py`），
>    與自選清單、完整報告頁、AI 判讀、個股彈窗是同一份資料，不另算。
> 3. 法人資料一律來自 `chip_data_manager`（DB 既有籌碼表，單位：張），題材雷達不另抓 API。
> 4. 遵守 `finmind_budget` 與既有 rate limiter；額度不足時停止並說明原因。

---

## 1. 資料表（新增於 watchlist_v4.db，不改既有資料表）

| 資料表 | 用途 | 主鍵 / 唯一 |
|---|---|---|
| `theme` | 題材（名稱、排序、是否自訂） | id；key UNIQUE |
| `theme_sub` | 子題材 | id；(theme_id, key) UNIQUE |
| `theme_member` | 成分股（代號、名稱、是否在股票主檔 in_master、排序） | id；(theme_id, IFNULL(sub_id,0), symbol) UNIQUE |
| `analysis_snapshot` | 共用分析報告快照（每檔一筆最新） | symbol |
| `ai_interp_snapshot` | AI 判讀使用的快照版本 | interp_id |
| `theme_scan_cache` | 題材掃描當日輕量指標快取 | symbol |
| `theme_scan_run` | 每次掃描的紀錄（進度、沿用數、失敗數、停止原因） | id |

題材與自選清單完全分開：`watchlist`、`watchlist.industry`、`theme_map.json` 都不讀不寫；
舊的 `watchlist_groups` 表保留但新介面不再使用。

## 2. 個股輕量指標（題材掃描 a 段，存 `theme_scan_cache`）

| 欄位 | 定義 | 來源 |
|---|---|---|
| `price` | 最新收盤（含盤中最新價） | `DataSourceManager.get_history(period='3mo')` |
| `chg1` / `chg5` / `chg20` | 該股收盤相對 1／5／20 個交易日前的漲跌幅 %：`close[-1] / close[-1-n] − 1` | 同上 |
| `rs` | 相對強弱分數 0–100 | 快照 summary `rs_score`（`relative_strength.rs_score`） |
| `vol_ratio` | 量比：今日量 ÷ 5 日均量 | 快照 summary（`volume_price.vol_ratio`） |
| `bias` | 20 日乖離 % | 快照 summary（`bias.bias_20`） |
| `inst` | 近 5 個交易日三大法人合計淨買賣（張） | `chip_data_manager.get_daily_detail(days=5)` 的 `total_net` 加總 |
| `foreign_5d` / `trust_5d` / `dealer_5d` | 同上，外資／投信／自營分別加總 | 同上 |
| `inst_ok` | 5 日內至少有一日籌碼資料 | 同上（`is_missing`） |
| `fcons` / `tcons` | 外資／投信連續買（正）賣（負）天數 | `get_consecutive_days('foreign'/'trust')` |
| `cons_buy` | `max(外資連買, 投信連買, 0)` | 同上 |
| `diverge` | 個股背離：`inst_ok` 且 (`chg5 > 0` 且 `inst < 0`) 或 (`chg5 < 0` 且 `inst > 0`) | — |

**與參考定義的差異（刻意調整，已告知使用者）**

* 動能採用**個股自身收盤漲跌幅**（1／5／20 日口徑一致），而非「超額報酬（相對大盤）」；
  因此 1／5／20 日切換時數字口徑一致，也與看盤軟體的漲跌幅相同。RS 另以快照的 `rs_score` 呈現相對強弱。
* 量比為「÷ 5 日均量」（沿用本專案 `volume_price` 既有口徑），非 20 日均量。

## 3. 題材聚合（只供顯示）

對一個題材（或子題材）內**已掃描**的成分股：

| 數字 | 定義 |
|---|---|
| 動能 `momentum` | 所選回看天數（1／5／20 日）漲跌幅的平均 |
| 今日 `today` | `chg1` 平均；`up` / `down` 為今日上漲／下跌家數 |
| 法人淨買指標 `inst_net` | 在有法人資料的成分股中，`inst > 0` 的比例 `r`，換算 `(2r − 1) × 100`（−100～+100）；皆無資料時為 0 |
| 法人淨買家數 | `inst_buy / inst_avail` |
| 強勢比例 `strong_ratio` | 今日快照評級 A／B 的家數 ÷ 已掃描家數 |
| 題材背離 `diverge` | (`momentum > 0` 且 `inst_net < −20`) 或 (`momentum < 0` 且 `inst_net > 20`) |
| 今日報告覆蓋 | 題材內有「今日有效快照」的家數 ÷ 家數 |

題材明細頁的傾向標籤：`偏多`／`偏空`（動能正負）＋ `分歧`（題材背離）／`法人同步`（inst_net > 20）／`法人反向`（< −20）／`法人中性`。

## 4. 總覽頁

* **KPI**：動能最強（動能最大題材）、法人最買超（`inst_net` 最大，同分比 `inst` 合計）、加權指數（既有指數來源）、背離警示（題材背離個數）。
* **熱圖**：
  - 填色＝動能，正為紅 `rgba(255,90,90,α)`、負為綠 `rgba(16,150,110,α)`，`α = min(0.62, 0.14 + 0.044 × |動能|)`；
  - 底條（5px）寬度＝法人淨買家數比；淨買為琥珀實線、淨賣為綠色虛線；
  - △＝題材背離；
  - 塊大小 `flex-grow = min(√家數, 5.83)`。
* 排序：動能／法人／今日漲幅／成分股數；回看：1／5／20 日；熱圖／列表切換。

## 5. 今日精選股（五因子）

候選：題材成分股中**有今日有效快照**者（評級讀快照）。

| 因子 | 條件 |
|---|---|
| 評級 | 快照評級為 A 或 B |
| RS | `rs ≥ 80` |
| 法人 | `inst > 0` 且 `cons_buy ≥ 2` |
| 量能 | `vol_ratio ≥ 1.2` |
| 乖離 | `|bias| ≤ 15` 且非個股背離 |

* 五項全中 → 依綜合分排序取前 10：
  `rs × 0.4 + min(inst / 2000, 100) × 0.2 + min(vol_ratio × 30, 100) × 0.2 + max(chg5, 0) × 4 × 0.2`
  （綜合分只用於精選股排序，不寫回、不影響任何評分）。
* 恰中 4 項 → 「差一項候選（4/5）・觀察名單」，標出缺項：評級未達 A/B、RS 未達 80、法人買超不足、量能未增、乖離過大或背離。
* 標籤：`X 級`、`RS n`、`法人連買 n 日`（≥ 2）、`量增 n%`（量比 ≥ 1.2）、`乖離 n%`。

## 6. 四象限

橫軸＝所選回看天數的題材動能，縱軸＝`inst_net`；泡泡大小＝成分股數，顏色＝動能方向。

| 象限 | 條件 |
|---|---|
| 量價籌俱揚 | 動能 ≥ 0、inst_net > 0 |
| 漲但法人賣 △ | 動能 ≥ 0、inst_net ≤ 0 |
| 跌但法人買 △ | 動能 < 0、inst_net > 0 |
| 弱勢續跌 | 動能 < 0、inst_net ≤ 0 |

## 7. 排行與推薦

* 題材排行：所選區間（今日／5 日／20 日）成分股平均漲幅，讀當日掃描快取。
* 個股排行：同區間個股漲幅前 30（同一檔多題材只列一次，題材取第一個）。
* 推薦名單：題材成分股中快照評級 A／B，A 優先，再依 RS 由高到低；顯示報告時間・來源。

## 8. 共用分析報告快照（摘要）

* `ensure_snapshot(symbol, force, source)`：今日（依 `trading_calendar`）已有有效快照且 `force=False` → 直接回傳；否則以與自選清單分析相同流程重跑（`QuickAnalyzer.analyze_stock` → `build_verdict` → 寫回 watchlist 摘要欄位與 `analysis_history`），版本 +1，推送 `snapshot_updated(symbol, version, generated_at)`。
* 同一檔同時觸發只跑一次，其餘等待同一結果（single-flight）；前端以版本號守門，舊版本不覆蓋新版本。
* 批次（自選清單掃描、題材掃描、個股檢視）用掃描模式；完整報告頁、手動重新分析用完整模式（含基本面、風險、策略）。兩者評級與分數相同。
* 舊介面較新（`analysis_history` 或 `watchlist.last_analyzed` 晚於快照）→ 標示過期，顯示「舊介面有較新的分析，按此更新」。
* AI 判讀記錄使用的快照版本；報告更新後，舊判讀顯示「根據舊版報告」。
* 每處顯示「產生時間 · 來源」，例如「14:30 · 題材掃描」。

## 9. 題材掃描流程

1. 批次預抓價格、補齊籌碼（`finmind_budget` 冷卻中則跳過並提示）。
2. 每檔：`ensure_snapshot(source='theme_scan')`——今日已有就沿用；再算輕量指標寫入 `theme_scan_cache`。
3. 進度：「n / N · 其中 M 檔沿用今日已產生的分析報告」；可取消，已完成的保留；Yahoo 鎖定時停止並說明。
