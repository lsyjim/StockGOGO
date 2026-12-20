"""backtest_v2 — 用現有評級系統（ThreeLayerEngine）做逐日回測。

模組：
  costs       成本模型（手續費×折扣雙邊、賣出證交稅、滑價；每筆交易只收一次）
  grades      逐日 as_of 評級時間序列（重用 signal_backtest 的防前視切片），可快取
  exit_rules  出場規則（固定 N 日／賣訊／分級出場／ATR 吊燈／評級下降／時間停損）
  engine      單檔日線模擬（收盤出訊號、隔日開盤成交、漲跌停順延、一檔一部位、不放空）
  metrics     以「交易」為單位的績效指標
  signal_stats  A/B/C/R/SELL 訊號統計（5/10/20 日）
  portfolio   組合回測（portfolio_engine 部位管理）
  service     給 WebUI 背景工作用的進入點

舊的 backtesting.py／signal_backtest.py／portfolio_backtest.py 完全不動。
"""
