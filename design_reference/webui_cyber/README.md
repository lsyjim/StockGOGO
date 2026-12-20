# StockGOGO 新版介面設計稿（科技藍賽博風）

這個資料夾只放設計參考，程式不會讀取它。

| 檔案 | 頁面 |
|---|---|
| Cyber.dc.html | 主畫面（今日總覽：K 線、KD／RSI／MACD、評級、交易計畫、法人、自選清單、AI 判讀） |
| Report.dc.html | 完整報告頁（01～08 區塊 + AI 判讀面板） |
| Backtest.dc.html | 舊版回測頁設計（已被 Backtest2-* 取代，不要再照這份做） |
| Backtest2-strategy.dc.html | 新回測：策略回測（出場規則比較、資金曲線、買賣點、交易明細、ⓘ 說明彈窗範例） |
| Backtest2-signals.dc.html | 新回測：訊號統計（各評級持有 5/10/20 日表現） |
| Order.dc.html | 下單視窗 |
| Watchlist.dc.html | 自選股管理（新增／批次匯入／批次操作；「族群」側欄依題材雷達 prompt 改為題材篩選） |
| Theme-overview.dc.html | 題材雷達：總覽熱圖 + 今日精選股 |
| Theme-detail.dc.html | 題材雷達：題材明細 |
| Theme-quadrant.dc.html | 題材雷達：動能 × 法人四象限 |
| Theme-ranking.dc.html | 題材雷達：排行與推薦 |
| Theme-stock.dc.html | 題材雷達：個股快速檢視 |

## 怎麼讀這些檔案

- 檔案是設計工具的格式：`<x-dc>` 裡面是 HTML 版面，`<helmet><style>` 是共用 CSS，`{{...}}`、`<sc-for>`、`<sc-if>` 是設計工具的樣板語法，實作時換成真的資料綁定。
- 版面、顏色、間距、字級以 inline style 為準。
- 方括號文字（例如 `[張數]`、`[AI 判讀結論]`）是要接真實資料的位置。
- 數字都是示意資料。
- K 線、指標圖在設計稿裡是靜態 SVG；實作請用 TradingView Lightweight Charts。

## 設計規格

- 底色 #030814，背景網格 rgba(56,225,255,.05) 每 32px
- 面板 rgba(7,22,48,.92)，邊框 #1B4C8A，右上與左下 18px 斜切角（clip-path），內側光暈
- 主色：青藍 #38E1FF、亮青 #5FE6FF、電光藍 #1D4ED8、深藍 #0B3A75
- 文字 #DCEBFF，次要 #B9CCE8，說明 #7F9BC2
- 台股慣例：上漲 #FF5A5A（紅）、下跌 #2FE0A0（綠），並一律搭配 ▲▼ 或正負號
- 評級：A #FF5A5A、B #FBBF24、R #9FB6D6、SELL #2FE0A0
- 字體：標題與英文標籤 Orbitron；介面 Rajdhani + Noto Sans TC；數字 JetBrains Mono
- 區塊標題格式：「中文標題 // ENGLISH TAG」
- 不使用粉紅色、不使用霓虹發光文字、不使用 emoji 當圖示
