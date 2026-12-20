# 已知問題：check_sell_signal 的移動停利永遠不會觸發

## 問題
`decision_engine.ThreeLayerEngine.check_sell_signal`（2b 段）會讀 `trailing_stop_data.json` 的 `peak_price`、`entry_price`。
但這個檔案實際的欄位是 `highest_price`、`trailing_stop_price`、`activated`，兩邊名稱對不上，
所以 `_peak`、`_entry` 永遠是 0，`if _peak > 0 and _entry > 0` 永遠不成立。另外，這個檔案從 1 月起就沒有再更新。

## 影響
- 正式系統的「移動停利觸發」賣訊（PROFIT_TAKE，warning）從未出現。設定裡的 TRAILING_STOP_ACTIVATION_PCT 10% 和 DISTANCE_PCT 5% 實際上都沒有作用。
- 例外會被 `except Exception: pass` 吞掉，所以不會報錯。
- 回測 v2 的「現行賣訊」出場規則照現況重現這個行為，不修正。另外，回測讀這個即時檔案本身也有前視的疑慮。
- 舊版 tkinter 介面與正式分析的結果都不受本次改動影響：**本次沒有修改正式邏輯。**

## 建議修法（待你同意後再做）
不要依賴手動維護的 JSON。改由呼叫端從持倉資料傳入進場價，以及持有期間的最高收盤價，例如
`check_sell_signal(result, position={'entry_price': ..., 'high_close': ...})`。
沒有持倉時跳過移動停利。之後再把 `trailing_stop_data.json` 標記為廢棄。
修改前後，用 signal_backtest 與 backtest_v2 比較 SELL 的分布變化。
