"""
config.py - Configuration Module (v4.4 升級版)
"""

import os as _os


# build_prompt_11：A/B 驗證用環境變數覆寫（未設環境變數時一律用預設值，
# 生產行為不變）。讓 run_ab_bp11 orchestrator 能以單一變數逐輪切換而不改原始碼。
def _env_bool(name, default):
    v = _os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() not in ('', '0', 'false', 'no', 'off')


def _env_int(name, default):
    v = _os.environ.get(name)
    try:
        return int(v) if v is not None else default
    except (TypeError, ValueError):
        return default


# ============================================================================
# v4.0 新增：全域配置參數
# ============================================================================

class QuantConfig:
    """量化系統配置參數"""
    
    # 風險計算參數
    RISK_DATA_YEARS = 2  # 風險指標計算使用的歷史數據年數
    VAR_CONFIDENCE = 0.95  # VaR 信心水準
    
    # 無風險利率（年化，可動態更新）
    RISK_FREE_RATE = 0.045  # 預設 4.5%（2024年美國10年期公債收益率約水準）
    RISK_FREE_RATE_TW = 0.016  # 回測 v2 用：台灣無風險利率（約一年期定存），不連網
    
    # PE Band 計算參數
    PE_HISTORY_YEARS = 5  # PE 歷史區間計算年數
    
    # 成交量異常判斷
    VOLUME_SPIKE_THRESHOLD = 2.0  # 爆量定義：大於 20 日均量的倍數
    VOLUME_MA_PERIOD = 20  # 成交量移動平均期數
    
    # ADX 趨勢判斷
    ADX_TREND_THRESHOLD = 25  # ADX > 25 視為趨勢盤
    ADX_STRONG_TREND = 40  # ADX > 40 視為強趨勢
    
    # 策略評分權重（v4.0修正：降低回測績效權重，增加穩定性權重）
    WEIGHT_APPLICABILITY = 0.30  # 當前適用性權重
    WEIGHT_PERFORMANCE = 0.35  # 歷史績效權重（從 0.6 降低）
    WEIGHT_STABILITY = 0.35  # 穩定性權重（新增：使用 Sharpe Ratio）
    
    # 籌碼面緩存設定
    CHIP_CACHE_HOURS = 8  # 籌碼數據緩存小時數（同一天內有效）

    # build_prompt_09：FinMind 額度守門 + 官方備援
    FINMIND_COOLDOWN_SEC = 3600     # 偵測 402/429 後的冷卻秒數（冷卻中一律走官方備援）
    FINMIND_HOURLY_BUDGET = 550     # 每小時 FinMind 請求上限（<600 免費額度，留安全邊際）
    CHIP_BULK_PREFER_GOV = True     # 單次補洞 symbol 數 ≥ 此門檻 → 官方 per-date 為主源
    CHIP_BULK_GOV_THRESHOLD = 10    # 「大量」門檻

    # build_prompt_11：歷史資料窗口擴充（COVID-2020-03/2022/2023-10/2025-04 四次空頭）
    # 起點 2019-06：預留 ~68 交易日暖機，讓第一個 as_of 落在 2020-01 前，
    # 捕捉 2020-02~03 COVID 崩盤的空頭訊號與 V 型反彈（否則暖機期會吃掉 COVID）。
    HISTORY_START_DATE = "2019-06-01"   # 價格與回測起點
    CHIP_DEEP_START_DATE = "2019-06-01" # 籌碼深度回補起點（FinMind 法人可回溯至 2012）

    # build_prompt_11 任務1：盤整 M-Lite 路徑（預設關閉）
    MLITE_RANGE_ENABLED = _env_bool('BP11_MLITE', False)   # 僅盤整授予 B 級；空頭嚴禁、多頭不啟用（A/B 用 BP11_MLITE 覆寫）
    MLITE_RS_MIN = 80             # rs_score 門檻
    MLITE_CHIP_MIN = 3            # chip_buy_days 門檻

    # build_prompt_11 任務2：RSI 安全閥動能豁免
    SAFETY_VALVE_RSI = 85       # 非動能 / 一般情況
    # 任務2 A/B 否決（放行高位股使 A 級 20 日期望 3.360→3.318 劣化，見 bp11_ab_rounds.md）
    # → 預設還原為 85（＝無豁免、等同 pre-bp11）。BP11_RSI_MOM=92 可一行再啟用機制。
    SAFETY_VALVE_RSI_MOM = _env_int('BP11_RSI_MOM', 85)

    # build_prompt_11 任務3：題材強度進 grade（新輸入，預設關閉）— 見計畫 Spec Deviations
    THEME_GRADE_ENABLED = _env_bool('BP11_THEME', False)
    THEME_WEIGHT = 1            # C→B 升級所需的題材強度檔位（0=舊行為/不進grade）

    # build_prompt_12：R 軌（超跌反彈獨立軌，見 research_r_signal.md §7）
    R_TRACK_ENABLED = _env_bool('R_TRACK', True)   # BP12 驗收全過 → 預設開（見下方 commit 驗收摘要）；R_TRACK=0 可關
    R_HOLD_DAYS = 10                # 出場：as_of 起第 10 個交易日（時間出場，無停損）
    R_POSITION_CAP = 0.15           # 單筆倉位上限
    R_TRADE_REGIMES = ['盤整']       # 僅盤整可交易（R-TRADE）；其餘 regime 僅 R-WATCH 參考

    # 大盤代碼
    MARKET_INDEX_TW = "^TWII"  # 台股加權指數
    MARKET_INDEX_US = "^GSPC"  # S&P 500
    
    # v4.1 新增：波段分析參數
    WAVE_MA_PERIOD = 55  # 波段判斷用均線週期
    THREE_BAR_LOOKBACK = 2  # 三盤突破/跌破回看天數
    VOLUME_SPIKE_WAVE = 2.0  # 波段爆量判斷倍數
    
    # v4.2 新增：均值回歸與乖離模組參數 (Mean Reversion & Bias Module)
    # 左側買進訊號參數
    BIAS_OVERSOLD_THRESHOLD = -10.0  # 負乖離閾值（%），低於此值視為超跌
    RSI_OVERSOLD_LEVEL = 25  # RSI 超賣水準
    LOWER_SHADOW_RATIO = 2.0  # 長下影線判斷（下影線 > 實體 * 此倍數）
    VOLUME_REVERSAL_RATIO = 1.5  # 止跌爆量判斷（> 5日均量的倍數）
    
    # 左側賣出訊號參數
    BIAS_OVERBOUGHT_THRESHOLD = 15.0  # 正乖離閾值（%），高於此值視為過熱
    RSI_OVERBOUGHT_LEVEL = 75  # RSI 超買水準（用於背離判斷）
    HIGH_VOL_NO_RISE_RATIO = 2.0  # 高檔爆量不漲判斷（> 5日均量的倍數）
    UPPER_SHADOW_RATIO = 2.0  # 長上影線判斷（上影線 > 實體 * 此倍數）
    
    # 雙軌出場參數
    TREND_EXIT_MA = 20  # 趨勢出場參考均線
    TARGET_RR_RATIO = 3.0  # 積極停利的風險回報比閾值
    
    # v4.3 新增：多因子決策矩陣參數 (Multi-Factor Decision Matrix)
    # 乖離位置判斷閾值
    BIAS_HIGH_THRESHOLD = 15.0  # 高位乖離（過熱）
    BIAS_NEUTRAL_HIGH = 5.0  # 中性偏高
    BIAS_NEUTRAL_LOW = -5.0  # 中性偏低
    BIAS_LOW_THRESHOLD = -10.0  # 低位乖離（超跌）
    BIAS_DEEP_LOW = -15.0  # 深度超跌
    
    # 黃金買點條件
    GOLDEN_BUY_BIAS_MAX = 2.0  # 黃金買點乖離上限
    GOLDEN_BUY_BIAS_MIN = -5.0  # 黃金買點乖離下限
    GOLDEN_BUY_RSI_MAX = 60  # 黃金買點 RSI 上限（v4.4.3 放寬：55→60，適應強勢股回檔）
    
    # 濾網參數
    MIN_RR_RATIO = 1.5  # 最低可接受風險回報比
    VOLUME_SHRINK_RATIO = 0.7  # 量縮判斷（< 5日均量 * 此值）
    ADX_RANGE_THRESHOLD = 20  # 盤整判斷 ADX 閾值

    # ============================================================================
    # v4.4 新增：回測成本模型參數
    # ============================================================================
    ENABLE_COST_MODEL = True  # 啟用成本模型
    COMMISSION_RATE = 0.001425  # 手續費率（雙邊，台股約 0.1425%）
    TAX_RATE = 0.003  # 交易稅率（台股賣出 0.3%）
    SLIPPAGE_MODEL = "vol_liq"  # 滑價模型：fixed / vol_liq
    SLIPPAGE_BASE = 0.001  # 固定滑價基礎 (0.1%)
    SLIPPAGE_K1 = 0.5  # ATR 連動係數
    SLIPPAGE_K2 = 0.1  # 流動性連動係數
    
    # ============================================================================
    # v4.4 新增：風險管理模組參數
    # ============================================================================
    ENABLE_RISK_MANAGER = True  # 啟用風險管理模組
    RISK_PER_TRADE = 0.01  # 每筆交易最大風險（佔資金比例，1%）
    ATR_PERIOD = 14  # ATR 計算週期
    ATR_K_STOP = 2.0  # ATR 止損倍數
    R_MULTIPLE_TARGET = 2.0  # 預設 R 倍數目標（停利）
    SWING_LOOKBACK = 20  # 波段高低點回看天數

    # ============================================================================
    # build_prompt_19：Portfolio Engine 參數（portfolio_engine.py 專用）
    # 定位：regime 風控從「訊號層降 grade」改為「曝險層限總量」，
    #       任務0 已移除 decision_engine 的大盤濾網降級，風控改由此處表達。
    # ============================================================================
    # 1a 部位大小：以 RISK_PER_TRADE=0.01 為 B 級基準，A/C 按比例調整
    RISK_PCT_BY_GRADE = {'A': 0.015, 'B': 0.01, 'C': 0.005}
    # 安全上限：低波動股即使風險預算法算出更大部位，單筆也不超過此比例
    MAX_SINGLE_POSITION_PCT = 0.20

    # 1b regime 總曝險上限（未知/不可用 regime 一律 fallback 到「盤整」）
    GROSS_EXPOSURE_BY_REGIME = {'多頭': 1.00, '盤整': 0.70, '空頭': 0.40}
    GROSS_EXPOSURE_FALLBACK_REGIME = '盤整'

    # 1c 題材集中度（依 theme_map.json 分類）
    MAX_THEME_EXPOSURE_PCT = 0.30

    # 1d 相關性集中度
    CORR_THRESHOLD = 0.7              # 判定「高相關」的報酬相關係數門檻
    MAX_CORRELATED_EXPOSURE_PCT = 0.30  # 高相關集群總曝險上限
    CORR_WINDOW_DAYS = 60             # 報酬相關係數窗口（與 RS 等既有 60 日一致）

    # 整合判定：final_pct 低於此值視為實質不該進場（rejected）
    MIN_EFFECTIVE_POSITION_PCT = 0.005

    # build_prompt_20：**單檔試算用的模擬資金，不是真實帳戶總額**。
    # 報告 03 區「建議部位」目前以單檔視角試算（current_positions 一律空清單），
    # 因此這個數字只影響「換算成幾股」，不影響部位百分比。
    # 多帳戶/真實持倉整合是下一輪任務，屆時應改讀實際帳戶資料。
    SIMULATED_CAPITAL = 1_000_000


    # ============================================================================
    # v4.4 新增：量價分析模組參數
    # ============================================================================
    ENABLE_VOLUME_PRICE_ANALYSIS = True  # 啟用量價分析
    VP_VOLUME_UP_THRESHOLD = 1.2  # 量增判斷（> 20日均量的倍數）
    VP_VOLUME_DOWN_THRESHOLD = 0.9  # 量縮判斷（< 20日均量的倍數）
    VP_BREAKOUT_VOLUME_THRESHOLD = 1.5  # 突破放量判斷
    VP_LARGE_VOLUME_THRESHOLD = 2.0  # 爆量判斷
    VP_PRICE_UP_DAYS = 3  # 價格上漲判斷天數
    VP_PRICE_DOWN_DAYS = 3  # 價格下跌判斷天數
    
    # ============================================================================
    # v4.4 新增：流動性過濾（Gate）參數
    # ============================================================================
    ENABLE_LIQUIDITY_GATE = True  # 啟用流動性過濾
    MIN_AVG_VOLUME_20 = 500  # 最低 20 日均量（張）
    MIN_TURNOVER_20 = 5000000  # 最低 20 日均成交金額（元）
    
    # ============================================================================
    # v4.4 新增：動態閾值參數
    # ============================================================================
    DYNAMIC_THRESHOLD_WINDOW = 60  # 滾動窗口（用於 z-score/percentile 計算）
    BIAS_PERCENTILE_HIGH = 90  # BIAS 高位百分位
    BIAS_PERCENTILE_LOW = 10  # BIAS 低位百分位
    
    # ============================================================================
    # v4.4.3 新增：動態成交量閾值參數 (Z-Score 方式)
    # ============================================================================
    VOLUME_ZSCORE_SPIKE = 2.5  # 成交量 Z-Score 爆量閾值（標準差倍數）
    VOLUME_ZSCORE_HEAVY = 3.0  # 成交量 Z-Score 大爆量閾值
    VOLUME_ZSCORE_WINDOW = 60  # Z-Score 計算滾動窗口
    
    # ============================================================================
    # v4.4.3 新增：布林通道帶寬參數 (Bollinger Bandwidth)
    # ============================================================================
    BB_SQUEEZE_PERCENTILE = 20  # 帶寬處於歷史低檔（壓縮）的百分位閾值
    BB_SQUEEZE_LOOKBACK = 120  # 帶寬歷史回顧天數
    
    # ============================================================================
    # v4.4.3 新增：時間停損參數
    # ============================================================================
    TIME_STOP_DAYS = 5  # 時間停損天數（進場後 N 天未獲利則提醒）
    TIME_STOP_THRESHOLD = 0.0  # 成本區定義（獲利 < 此百分比視為未脫離成本區）
    
    # ============================================================================
    # v4.4.6 新增：形態分析模組參數 (Pattern Analysis)
    # ============================================================================
    ENABLE_PATTERN_ANALYSIS = True  # 啟用形態分析
    PATTERN_LOOKBACK_DAYS = 60  # 形態回看天數
    PATTERN_PEAK_WINDOW = 5  # 高低點識別窗口
    PATTERN_TOLERANCE = 0.03  # 高低點誤差容許度（3%）
    PATTERN_VOLUME_CONFIRM = 1.0  # 形態確認量能倍數（需 >= 5日均量）
    
    # 形態權重配置（加權評分制）
    WEIGHT_PATTERN = 0.40  # 形態學權重（最高優先級）
    WEIGHT_WAVE = 0.30  # 波段策略權重
    WEIGHT_VOLUME = 0.20  # 量價分析權重
    WEIGHT_INDICATOR = 0.10  # 輔助指標權重
    
    # 形態分數影響
    PATTERN_CONFIRMED_SCORE = 40  # 形態確立對總分的影響（±40分）
    PATTERN_FORMING_SCORE = 15  # 形態形成中對總分的影響（±15分）
    
    # 做空設定（台股限制多，預設關閉）
    ENABLE_SHORT_SELLING = False  # 是否啟用做空訊號
    
    # ============================================================================
    # v4.4.7 新增：交易風控強化參數
    # ============================================================================
    
    # 1. 數據源驗證
    REQUIRE_REALTIME_DATA = True  # 是否要求即時數據（False 允許延遲數據）
    MAX_DATA_DELAY_MINUTES = 15  # 最大可接受的數據延遲（分鐘）
    WARN_ON_DELAYED_DATA = True  # 延遲數據時是否警告
    
    # 2. 盤整盤過濾（避免雙巴）
    RANGE_MARKET_ADX_THRESHOLD = 20  # ADX < 此值視為盤整盤（auto_trader 使用）
    
    # 4. 移動停利（Trailing Stop）
    TRAILING_STOP_ENABLED = True  # 是否啟用移動停利
    TRAILING_STOP_ACTIVATION_PCT = 0.10  # 啟動移動停利的獲利百分比（10%）
    TRAILING_STOP_DISTANCE_PCT = 0.05  # 移動停利回撤百分比（從最高點回落 5%）
    TRAILING_STOP_USE_MA5 = True  # 是否使用跌破 5 日線作為停利訊號
    TRAILING_STOP_USE_MA10 = False  # 是否使用跌破 10 日線作為停利訊號
    
    # 5. 目標價動態調整
    DYNAMIC_TARGET_ENABLED = True  # 是否啟用動態目標價
    DYNAMIC_TARGET_STEP_PCT = 0.08  # 目標價向上調整步幅（8%）
    DYNAMIC_TARGET_MAX_EXTENSIONS = 3  # 最大向上調整次數


# ============================================================================
# v4.3 新增：即時股價爬蟲（Yahoo 股市）
# ============================================================================


