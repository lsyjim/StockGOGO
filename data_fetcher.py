"""
data_fetcher.py - Data Fetching Module
"""

import datetime
import sqlite3
import json
import threading
import time
import hashlib
import warnings
import sys
import os

warnings.filterwarnings('ignore', category=FutureWarning)

import yfinance as yf
import mplfinance as mpf
import pandas as pd
import numpy as np
from scipy.stats import linregress, percentileofscore
import twstock

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm
from matplotlib.figure import Figure

from io import StringIO
import requests
from bs4 import BeautifulSoup

from config import QuantConfig

# ============================================================================
# v4.3 新增：即時股價爬蟲（Yahoo 股市）
# ============================================================================

class RealtimePriceFetcher:
    """
    即時股價爬蟲
    
    從 Yahoo 股市爬取即時股價，支援上市和上櫃公司。
    如果爬蟲失敗，自動 fallback 到 yfinance。
    
    URL 格式：
    - 上市：https://tw.stock.yahoo.com/quote/2330
    - 上櫃：https://tw.stock.yahoo.com/quote/6547
    """
    
    # 緩存（避免頻繁請求）
    _cache = {}
    _cache_timeout = 60  # 緩存 60 秒
    
    @classmethod
    def get_realtime_price(cls, symbol, market="台股"):
        """
        取得即時股價
        
        Args:
            symbol: 股票代碼（如 2330, 6547）
            market: 市場（台股/美股）
        
        Returns:
            dict: {
                'price': 即時價格,
                'change': 漲跌,
                'change_pct': 漲跌幅(%),
                'name': 股票名稱,
                'source': 'yahoo_scrape' 或 'yfinance',
                'time': 更新時間
            }
        """
        # 檢查緩存
        cache_key = f"{symbol}_{market}"
        if cache_key in cls._cache:
            cached_data, cached_time = cls._cache[cache_key]
            if time.time() - cached_time < cls._cache_timeout:
                return cached_data
        
        result = None
        
        # 台股嘗試爬蟲
        if market == "台股":
            result = cls._scrape_yahoo_tw(symbol)
        
        # 爬蟲失敗，fallback 到 yfinance
        if result is None:
            result = cls._fallback_yfinance(symbol, market)
        
        # 更新緩存
        if result:
            cls._cache[cache_key] = (result, time.time())
        
        return result
    
    @classmethod
    def _scrape_yahoo_tw(cls, symbol):
        """從 Yahoo 股市爬取台股即時股價"""
        try:
            url = f'https://tw.stock.yahoo.com/quote/{symbol}'
            headers = {
                'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
            }
            
            response = requests.get(url, headers=headers, timeout=10)
            if response.status_code != 200:
                return None
            
            soup = BeautifulSoup(response.text, "html.parser")
            
            # 取得股票名稱（在 #main-0-QuoteHeader-Proxy 內的 h1）
            name = symbol  # 預設為代碼
            try:
                header_proxy = soup.select('#main-0-QuoteHeader-Proxy')
                if header_proxy:
                    h1_elem = header_proxy[0].find('h1')
                    if h1_elem:
                        name = h1_elem.get_text().strip()
            except:
                pass
            
            # 如果名稱還是網站標題，則設為代碼
            if 'Yahoo' in name or name == symbol:
                name = symbol
            
            # 取得即時價格（class 為 Fz(32px)）
            price_elem = soup.select('.Fz\\(32px\\)')
            if not price_elem:
                price_elem = soup.select('[class*="Fz(32px)"]')
            if not price_elem:
                return None
            
            price_text = price_elem[0].get_text().strip().replace(',', '')
            try:
                price = float(price_text)
            except:
                return None
            
            # 取得漲跌幅（class 為 Fz(20px)）
            change = 0
            change_pct = 0
            change_elem = soup.select('.Fz\\(20px\\)')
            if not change_elem:
                change_elem = soup.select('[class*="Fz(20px)"]')
            
            if change_elem:
                change_text = change_elem[0].get_text().strip()
                # 解析格式如 "10.50 (1.25%)" 或 "+10.50(+1.25%)"
                try:
                    # 移除所有非數字字符（保留小數點和負號）
                    import re
                    numbers = re.findall(r'[-+]?[\d,]+\.?\d*', change_text)
                    if len(numbers) >= 2:
                        change = float(numbers[0].replace(',', ''))
                        change_pct = float(numbers[1].replace(',', ''))
                except:
                    pass
            
            # 判斷漲跌方向
            trend = 0  # 0=平盤, 1=上漲, -1=下跌
            try:
                header_proxy = soup.select('#main-0-QuoteHeader-Proxy')
                if header_proxy:
                    # 檢查是否有下跌的 class
                    down_elems = header_proxy[0].select('[class*="trend-down"]')
                    up_elems = header_proxy[0].select('[class*="trend-up"]')
                    
                    if down_elems:
                        trend = -1
                        change = -abs(change)
                        change_pct = -abs(change_pct)
                    elif up_elems:
                        trend = 1
                        change = abs(change)
                        change_pct = abs(change_pct)
            except:
                pass
            
            # 同源昨收：用爬蟲自身的現價與漲跌推算（與現價同來源同時刻）。
            # change 解析失敗或平盤(=0)時回 None，讓呼叫端改用「日期對齊」的
            # hist 昨收，避免錯誤地把現價當昨收（顯示 0%）。
            prev_close = round(price - change, 2) if change else None
            return {
                'price': price,
                'change': change,
                'change_pct': change_pct,
                'prev_close': prev_close,
                'name': name,
                'source': 'yahoo_scrape',
                'time': datetime.datetime.now().strftime('%H:%M:%S'),
                'trend': trend
            }
            
        except Exception as e:
            print(f"Yahoo 爬蟲錯誤 {symbol}: {e}")
            return None
    
    @classmethod
    def _fallback_yfinance(cls, symbol, market):
        """Fallback 到 yfinance 取得股價"""
        try:
            if market == "台股":
                # 先嘗試上市 (.TW)
                ticker_symbol = f"{symbol}.TW"
                stock = yf.Ticker(ticker_symbol)
                hist = stock.history(period="2d")
                
                # 如果沒數據，嘗試上櫃 (.TWO)
                if hist.empty:
                    ticker_symbol = f"{symbol}.TWO"
                    stock = yf.Ticker(ticker_symbol)
                    hist = stock.history(period="2d")
            else:
                ticker_symbol = symbol
                stock = yf.Ticker(ticker_symbol)
                hist = stock.history(period="2d")
            
            if hist.empty:
                return None
            
            current_price = hist['Close'].iloc[-1]
            prev_close = hist['Close'].iloc[-2] if len(hist) > 1 else current_price
            change = current_price - prev_close
            change_pct = (change / prev_close) * 100 if prev_close > 0 else 0
            
            # 嘗試取得股票名稱
            name = symbol
            try:
                info = stock.info
                name = info.get('shortName', info.get('longName', symbol))
            except:
                pass
            
            return {
                'price': round(current_price, 2),
                'change': round(change, 2),
                'change_pct': round(change_pct, 2),
                'prev_close': round(prev_close, 2),  # 同源昨收（同一 2d fetch）
                'name': name,
                'source': 'yfinance',
                'time': datetime.datetime.now().strftime('%H:%M:%S'),
                'trend': 1 if change > 0 else (-1 if change < 0 else 0)
            }
            
        except Exception as e:
            print(f"yfinance fallback 錯誤 {symbol}: {e}")
            return None
    
    @classmethod
    def clear_cache(cls):
        """清除緩存"""
        cls._cache.clear()


# ============================================================================
# v4.4.7 新增：富邦行情 API 整合（優先數據源）
# ============================================================================

class FubonMarketData:
    """
    富邦行情 API 數據提供者
    
    使用富邦 Neo API 取得即時和歷史行情數據。
    優先使用此數據源，失敗時才 fallback 到 yfinance。
    
    API 文檔：https://www.fbs.com.tw/TradeAPI/docs/market-data/intro
    """
    
    _sdk = None
    _rest_client = None
    _is_initialized = False
    _last_error = None      # 最近一次初始化失敗原因（供 UI 顯示，便於診斷）
    _init_lock = threading.Lock()
    _cache = {}
    _cache_ttl = 300  # 快取 5 分鐘
    
    # 統計
    _total_requests = 0
    _total_failures = 0
    
    @classmethod
    def initialize(cls, sdk=None):
        """
        初始化富邦行情 API
        
        Args:
            sdk: 已登入的 FubonSDK 實例（可選，若不提供則嘗試新建）
        
        Returns:
            bool: 是否初始化成功
        """
        with cls._init_lock:
            if cls._is_initialized:
                return True
            
            try:
                if sdk is not None:
                    # 使用傳入的 SDK
                    cls._sdk = sdk
                else:
                    # 嘗試導入並初始化
                    try:
                        from fubon_neo.sdk import FubonSDK
                        cls._sdk = FubonSDK()
                    except ImportError:
                        print("[FubonMarketData] 未安裝 fubon_neo SDK")
                        return False
                
                # 初始化行情連線。
                # init_realtime 預設 mode=Mode.Speed，需額外行情權限；
                # 一般帳號常因此失敗 → 依序退回 Normal，並保留最後錯誤供診斷。
                last_err = None
                try:
                    from fubon_neo.sdk import Mode
                    modes = [('Speed', Mode.Speed), ('Normal', Mode.Normal)]
                except Exception:
                    modes = [('預設', None)]

                ok = False
                for mode_name, mode_val in modes:
                    try:
                        if mode_val is None:
                            cls._sdk.init_realtime()
                        else:
                            cls._sdk.init_realtime(mode_val)
                        print(f"[FubonMarketData] 行情連線建立（mode={mode_name}）")
                        ok = True
                        break
                    except Exception as me:
                        last_err = me
                        print(f"[FubonMarketData] mode={mode_name} 失敗: {me}")
                if not ok:
                    cls._last_error = f"init_realtime 失敗：{last_err}"
                    print(f"[FubonMarketData] 初始化失敗（所有模式）: {last_err}")
                    return False

                cls._rest_client = cls._sdk.marketdata.rest_client.stock
                cls._is_initialized = True
                cls._last_error = None
                print("[FubonMarketData] 富邦行情 API 初始化成功")
                return True

            except Exception as e:
                cls._last_error = str(e)
                print(f"[FubonMarketData] 初始化失敗: {e}")
                import traceback
                traceback.print_exc()
                return False
    
    @classmethod
    def is_available(cls) -> bool:
        """檢查富邦 API 是否可用"""
        return cls._is_initialized and cls._rest_client is not None
    
    @classmethod
    def get_historical_candles(cls, symbol: str, start_date: str, end_date: str, timeframe: str = 'D') -> pd.DataFrame:
        """
        取得歷史 K 線數據
        
        Args:
            symbol: 股票代碼（如 '2330'）
            start_date: 開始日期（'YYYY-MM-DD'）
            end_date: 結束日期（'YYYY-MM-DD'）
            timeframe: 時間框架（'D'=日線, 'W'=週線, 'M'=月線, '1'/'5'/'15'/'30'/'60'=分鐘線）
        
        Returns:
            pd.DataFrame: OHLCV 數據，格式與 yfinance 相容
        """
        if not cls.is_available():
            print("[FubonMarketData] API 未初始化，無法取得數據")
            return None
        
        # 檢查快取
        cache_key = f"hist_{symbol}_{start_date}_{end_date}_{timeframe}"
        if cache_key in cls._cache:
            cached_data, cached_time = cls._cache[cache_key]
            if time.time() - cached_time < cls._cache_ttl:
                return cached_data.copy()
        
        try:
            cls._total_requests += 1
            
            # 呼叫富邦 API
            response = cls._rest_client.historical.candles(**{
                'symbol': symbol,
                'from': start_date,
                'to': end_date,
                'timeframe': timeframe
            })
            
            if response and 'data' in response and response['data']:
                # 轉換為 DataFrame
                df = cls._convert_to_dataframe(response['data'])
                
                # 存入快取
                cls._cache[cache_key] = (df.copy(), time.time())
                
                print(f"[FubonMarketData] {symbol} 歷史數據取得成功：{len(df)} 筆")
                return df
            else:
                print(f"[FubonMarketData] {symbol} 無歷史數據")
                return None
                
        except Exception as e:
            cls._total_failures += 1
            print(f"[FubonMarketData] {symbol} 歷史數據取得失敗: {e}")
            return None
    
    @classmethod
    def get_intraday_candles(cls, symbol: str, timeframe: str = '1') -> pd.DataFrame:
        """
        取得日內 K 線數據
        
        Args:
            symbol: 股票代碼
            timeframe: 時間框架（'1'/'5'/'10'/'15'/'30'/'60' 分鐘）
        
        Returns:
            pd.DataFrame: 日內 OHLCV 數據
        """
        if not cls.is_available():
            return None
        
        try:
            cls._total_requests += 1
            
            response = cls._rest_client.intraday.candles(symbol=symbol, timeframe=timeframe)
            
            if response and 'data' in response and response['data']:
                df = cls._convert_to_dataframe(response['data'], is_intraday=True)
                print(f"[FubonMarketData] {symbol} 日內數據取得成功：{len(df)} 筆")
                return df
            else:
                return None
                
        except Exception as e:
            cls._total_failures += 1
            print(f"[FubonMarketData] {symbol} 日內數據取得失敗: {e}")
            return None
    
    @classmethod
    def get_quote(cls, symbol: str) -> dict:
        """
        取得即時報價
        
        Args:
            symbol: 股票代碼
        
        Returns:
            dict: 即時報價資訊
        """
        if not cls.is_available():
            return None
        
        # 檢查快取（即時報價快取較短）
        cache_key = f"quote_{symbol}"
        if cache_key in cls._cache:
            cached_data, cached_time = cls._cache[cache_key]
            if time.time() - cached_time < 10:  # 10 秒快取
                return cached_data.copy()
        
        try:
            cls._total_requests += 1
            
            response = cls._rest_client.intraday.quote(symbol=symbol)
            
            if response:
                result = {
                    'symbol': symbol,
                    'price': response.get('closePrice', 0) or response.get('lastPrice', 0),
                    'open': response.get('openPrice', 0),
                    'high': response.get('highPrice', 0),
                    'low': response.get('lowPrice', 0),
                    'volume': response.get('totalVolume', 0),
                    'change': response.get('change', 0),
                    'change_pct': response.get('changePercent', 0),
                    'time': response.get('lastUpdated', ''),
                    'source': 'fubon_api'
                }
                
                # 存入快取
                cls._cache[cache_key] = (result.copy(), time.time())
                
                return result
            else:
                return None
                
        except Exception as e:
            cls._total_failures += 1
            print(f"[FubonMarketData] {symbol} 報價取得失敗: {e}")
            return None
    
    @classmethod
    def _convert_to_dataframe(cls, data: list, is_intraday: bool = False) -> pd.DataFrame:
        """
        將富邦 API 數據轉換為與 yfinance 相容的 DataFrame 格式
        
        Args:
            data: 富邦 API 返回的 K 線數據列表
            is_intraday: 是否為日內數據
        
        Returns:
            pd.DataFrame: 標準化的 OHLCV DataFrame
        """
        if not data:
            return pd.DataFrame()
        
        records = []
        for item in data:
            date_str = item.get('date', '')
            
            # 解析日期
            if 'T' in date_str:
                # 日內數據格式: '2024-04-17T09:00:00.000+08:00'
                try:
                    dt = pd.to_datetime(date_str)
                except:
                    continue
            else:
                # 日線數據格式: '2024-04-18'
                try:
                    dt = pd.to_datetime(date_str)
                except:
                    continue
            
            records.append({
                'Date': dt,
                'Open': float(item.get('open', 0) or 0),
                'High': float(item.get('high', 0) or 0),
                'Low': float(item.get('low', 0) or 0),
                'Close': float(item.get('close', 0) or 0),
                'Volume': int(item.get('volume', 0) or 0)
            })
        
        if not records:
            return pd.DataFrame()
        
        df = pd.DataFrame(records)
        df.set_index('Date', inplace=True)
        df.sort_index(inplace=True)
        
        return df
    
    @classmethod
    def clear_cache(cls):
        """清除快取"""
        cls._cache.clear()
    
    @classmethod
    def get_stats(cls) -> dict:
        """取得統計資訊"""
        return {
            'is_available': cls.is_available(),
            'total_requests': cls._total_requests,
            'total_failures': cls._total_failures,
            'cache_size': len(cls._cache)
        }


# ============================================================================
# v4.4.7 新增：統一數據源管理器
# ============================================================================

class DataSourceManager:
    """
    統一數據源管理器
    
    優先順序：
    1. 富邦 API（即時、無延遲）
    2. yfinance（備用，可能有延遲）
    
    特點：
    - 自動切換數據源
    - 統一的數據格式輸出
    - 失敗自動重試
    """
    
    # 數據源優先級
    SOURCE_FUBON = 'fubon'
    SOURCE_YFINANCE = 'yfinance'
    
    _current_source = None
    _fubon_failed_count = 0
    _fubon_disabled_until = 0
    _fubon_disable_duration = 300  # 富邦失敗後暫停 5 分鐘

    # 富邦(Fugle)歷史 K 線單次請求上限：「Date range must be less than one year」。
    # 用 360 天留安全邊際（365 會剛好卡邊界被回 400）。
    # 超過此天數的請求由 get_history 直接交給 yfinance，且「不計為富邦失敗」，
    # 以免正常的能力限制觸發 300 秒熔斷、連帶讓可用的即時報價一起停擺。
    FUBON_MAX_RANGE_DAYS = 360

    @classmethod
    def _exceeds_fubon_range(cls, start_date, end_date, period) -> bool:
        """
        此請求是否「實質」超過富邦單次可服務區間（超過 → 交 yfinance，不算失敗）。

        注意：'1y'(365天) 只比上限多 5 天，_get_history_fubon 會夾成 360 天照走富邦
        （仍足夠計算 MA240），不視為超限——這是掃描熱路徑，不應整批放棄富邦。
        只有 2y/5y 這種「夾了會嚴重截斷」的長區間才交給 yfinance。
        """
        try:
            if period:
                days = {'5d': 5, '1mo': 30, '3mo': 90, '6mo': 180,
                        '1y': 365, '2y': 730, '5y': 1825}.get(str(period))
                if days is None:
                    return False   # 未知 period 交由下游處理
                return days > 365   # 1y 可夾；2y/5y 不可
            if start_date and end_date:
                def _d(x):
                    if isinstance(x, datetime.datetime):
                        return x.date()
                    if isinstance(x, datetime.date):
                        return x
                    return datetime.datetime.strptime(str(x)[:10], '%Y-%m-%d').date()
                return (_d(end_date) - _d(start_date)).days > cls.FUBON_MAX_RANGE_DAYS
        except Exception:
            return False
        return False

    # ── B2 #1：批次 history 快取（掃描題材前一次抓完，逐檔 get_history 命中快取）──
    # 結構：{ "{SYMBOL}|{MARKET}": (date_str, DataFrame_long) }
    _batch_hist_cache = {}

    # ── B2 #2：即時報價併發預抓快取（短 TTL，掃描期間有效）──
    _realtime_cache = {}          # { "{SYMBOL}|{MARKET}": (timestamp, dict) }
    _realtime_cache_ttl = 90      # 秒（即時報價需新鮮，僅供一次掃描內共用）

    @classmethod
    def prefetch_realtime(cls, symbols, market="台股", max_workers=10):
        """
        B2 #2：併發預抓多檔即時報價（逐檔 Yahoo 爬蟲不受 yfinance 限速器序列化，
        可安全併發）。結果存入 _realtime_cache，get_realtime_price 命中即回。
        Returns: int 成功快取的檔數
        """
        import time as _t
        from concurrent.futures import ThreadPoolExecutor, as_completed
        if not symbols or (market == "台股" and cls.is_fubon_available()):
            return 0
        now = _t.time()
        want = [s for s in symbols
                if not (cls._realtime_cache.get(f"{s}|{market}")
                        and now - cls._realtime_cache[f"{s}|{market}"][0] < cls._realtime_cache_ttl)]
        if not want:
            return 0

        def _fetch(sym):
            try:
                return sym, RealtimePriceFetcher.get_realtime_price(sym, market)
            except Exception:
                return sym, None

        cached = 0
        try:
            with ThreadPoolExecutor(max_workers=min(max_workers, len(want))) as ex:
                for fut in as_completed([ex.submit(_fetch, s) for s in want]):
                    sym, data = fut.result()
                    if data and data.get('price', 0):
                        cls._realtime_cache[f"{sym}|{market}"] = (_t.time(), data)
                        cached += 1
        except Exception as e:
            print(f"[DataSourceManager] 即時報價併發預抓略過: {e}")
        if cached:
            print(f"[DataSourceManager] 即時報價併發預抓：{cached}/{len(want)} 檔")
        return cached

    @classmethod
    def prefetch_histories(cls, symbols, market="台股", period="2y"):
        """
        B2 #1：批次預抓多檔歷史數據（單次 yf.download，threads 併發）。
        把整個題材的 history 一次抓完並灌進 _batch_hist_cache，之後逐檔
        get_history 直接命中快取、切片回傳，省下逐檔 yfinance 呼叫與限速 sleep。
        Returns: int 成功快取的檔數
        """
        import datetime as _dt
        if not symbols:
            return 0
        if market == "台股" and cls.is_fubon_available():
            return 0  # 富邦可用時維持原逐檔路徑

        today = _dt.date.today().isoformat()
        want = [s for s in symbols
                if not (cls._batch_hist_cache.get(f"{s}|{market}")
                        and cls._batch_hist_cache[f"{s}|{market}"][0] == today)]
        if not want:
            return 0

        # 每檔依市場別給正確後綴：上市 .TW、上櫃 .TWO（否則 OTC 批次抓不到、
        # 落回逐檔），美股原樣。
        def _suffix(sym):
            if market != "台股":
                return ''
            try:
                import twstock as _tw
                info = _tw.codes.get(str(sym))
                return '.TWO' if (info and getattr(info, 'market', '') == '上櫃') else '.TW'
            except Exception:
                return '.TW'
        tickers = [f"{s}{_suffix(s)}" for s in want]
        try:
            data = yf.download(tickers, period=period, group_by='ticker',
                               threads=True, progress=False, auto_adjust=False)
        except Exception as e:
            print(f"[DataSourceManager] 批次預抓失敗，回退逐檔: {e}")
            return 0

        cached = 0
        for s, tk in zip(want, tickers):
            try:
                df = data if len(tickers) == 1 else (
                    data[tk] if tk in data.columns.get_level_values(0) else None)
                if df is None:
                    continue
                df = df.dropna(how='all')
                if df is None or df.empty or 'Close' not in df.columns:
                    continue
                cls._batch_hist_cache[f"{s}|{market}"] = (today, df.copy())
                cached += 1
            except Exception:
                continue
        if cached:
            print(f"[DataSourceManager] 批次預抓完成：{cached}/{len(want)} 檔")
        return cached

    @classmethod
    def _serve_from_batch(cls, symbol, market, start_date, end_date, period):
        """從批次快取切片回傳；無快取/過期則回 None。"""
        import datetime as _dt
        c = cls._batch_hist_cache.get(f"{symbol}|{market}")
        if not c or c[0] != _dt.date.today().isoformat():
            return None
        df = c[1]
        try:
            if period:
                days_map = {'5d': 7, '1mo': 31, '3mo': 95, '6mo': 190,
                            '1y': 370, '2y': 740}
                n_days = days_map.get(period)
                if n_days is None:
                    return df.copy()
                cutoff = df.index[-1] - _dt.timedelta(days=n_days)
                return df[df.index >= cutoff].copy()
            out = df
            idx_naive = out.index.tz_localize(None) if out.index.tz is not None else out.index
            # 字串 start_date 一律 coerce 成 datetime 再比較；否則字串請求會整份回傳、
            # 靜默截斷（批次快取只有 period 覆蓋，例如 prefetch 的 2y）。
            sd = start_date
            if isinstance(sd, str):
                try:
                    sd = _dt.datetime.fromisoformat(sd)
                except ValueError:
                    sd = pd.to_datetime(sd).to_pydatetime()
            if isinstance(sd, _dt.datetime):
                # 快取最早日期晚於要求 start → 這只是被截斷的超集，回 None 逼真正的
                # 帶日期抓取，而非拿 2y 快取冒充回溯到更早的請求。
                if len(idx_naive) and pd.Timestamp(idx_naive.min()) > pd.Timestamp(sd):
                    return None
                out = out[idx_naive >= sd]
                idx_naive = out.index.tz_localize(None) if out.index.tz is not None else out.index
            if isinstance(end_date, _dt.datetime):
                out = out[idx_naive <= end_date]
            return out.copy()
        except Exception:
            return None

    @classmethod
    def initialize(cls, fubon_sdk=None):
        """
        初始化數據源管理器
        
        Args:
            fubon_sdk: 已登入的 FubonSDK 實例
        """
        # 嘗試初始化富邦 API
        if FubonMarketData.initialize(fubon_sdk):
            cls._current_source = cls.SOURCE_FUBON
            print("[DataSourceManager] 主數據源：富邦 API")
        else:
            cls._current_source = cls.SOURCE_YFINANCE
            print("[DataSourceManager] 主數據源：yfinance（富邦 API 不可用）")
    
    @classmethod
    def is_fubon_available(cls) -> bool:
        """檢查富邦 API 是否可用"""
        # 檢查是否被暫時停用
        if time.time() < cls._fubon_disabled_until:
            return False
        
        return FubonMarketData.is_available()
    
    @classmethod
    def _disable_fubon_temporarily(cls):
        """暫時停用富邦 API"""
        cls._fubon_failed_count += 1
        if cls._fubon_failed_count >= 3:
            cls._fubon_disabled_until = time.time() + cls._fubon_disable_duration
            cls._fubon_failed_count = 0
            print(f"[DataSourceManager] 富邦 API 連續失敗，暫停 {cls._fubon_disable_duration} 秒")
    
    @classmethod
    def _reset_fubon_failure(cls):
        """重置富邦失敗計數"""
        cls._fubon_failed_count = 0
    
    @classmethod
    def get_history(cls, symbol: str, market: str = "台股", 
                    start_date=None, end_date=None, period: str = None) -> pd.DataFrame:
        """
        取得歷史數據（統一介面）
        
        優先使用富邦 API，失敗時 fallback 到 yfinance
        
        Args:
            symbol: 股票代碼
            market: 市場（台股/美股）
            start_date: 開始日期（datetime 或字串）
            end_date: 結束日期（datetime 或字串）
            period: 期間（如 '6mo', '1y'），與 start_date/end_date 互斥
        
        Returns:
            pd.DataFrame: OHLCV 數據
        """
        result = None
        source_used = None

        # B2 #1：優先命中批次預抓快取（掃描題材時最大加速來源）
        _batch = cls._serve_from_batch(symbol, market, start_date, end_date, period)
        if _batch is not None and not _batch.empty:
            return _batch

        # 台股優先使用富邦 API（超過單次上限的長區間直接交給 yfinance，不計失敗）
        if market == "台股" and cls.is_fubon_available() and \
                not cls._exceeds_fubon_range(start_date, end_date, period):
            result = cls._get_history_fubon(symbol, start_date, end_date, period)
            if result is not None and not result.empty:
                source_used = cls.SOURCE_FUBON
                cls._reset_fubon_failure()
            else:
                cls._disable_fubon_temporarily()
        
        # Fallback 到 yfinance
        if result is None or result.empty:
            result = cls._get_history_yfinance(symbol, market, start_date, end_date, period)
            if result is not None and not result.empty:
                source_used = cls.SOURCE_YFINANCE
        
        if source_used:
            print(f"[DataSourceManager] {symbol} 數據來源：{source_used}")
        
        return result
    
    @classmethod
    def _get_history_fubon(cls, symbol: str, start_date, end_date, period: str) -> pd.DataFrame:
        """從富邦 API 取得歷史數據"""
        try:
            # 處理日期
            if period:
                # 將 period 轉換為日期範圍
                end_dt = datetime.datetime.now()
                if period == '5d':
                    start_dt = end_dt - datetime.timedelta(days=5)
                elif period == '1mo':
                    start_dt = end_dt - datetime.timedelta(days=30)
                elif period == '3mo':
                    start_dt = end_dt - datetime.timedelta(days=90)
                elif period == '6mo':
                    start_dt = end_dt - datetime.timedelta(days=180)
                elif period == '1y':
                    # Fugle 限制「Date range must be less than one year」，365 天剛好卡邊界 → 400
                    start_dt = end_dt - datetime.timedelta(days=cls.FUBON_MAX_RANGE_DAYS)
                elif period in ('2y', '5y'):
                    # 超過一年：富邦單次請求無法服務（見 get_history 的前置判斷，
                    # 正常情況不會走到這裡；保底夾成上限避免 400）
                    start_dt = end_dt - datetime.timedelta(days=cls.FUBON_MAX_RANGE_DAYS)
                else:
                    start_dt = end_dt - datetime.timedelta(days=180)  # 預設 6 個月
                
                start_str = start_dt.strftime('%Y-%m-%d')
                end_str = end_dt.strftime('%Y-%m-%d')
            else:
                # 使用傳入的日期
                if isinstance(start_date, datetime.datetime):
                    start_str = start_date.strftime('%Y-%m-%d')
                else:
                    start_str = str(start_date)
                
                if isinstance(end_date, datetime.datetime):
                    end_str = end_date.strftime('%Y-%m-%d')
                else:
                    end_str = str(end_date) if end_date else datetime.datetime.now().strftime('%Y-%m-%d')
            
            return FubonMarketData.get_historical_candles(symbol, start_str, end_str, 'D')
            
        except Exception as e:
            print(f"[DataSourceManager] 富邦 API 取得 {symbol} 失敗: {e}")
            return None
    
    @classmethod
    def _get_history_yfinance(cls, symbol: str, market: str, start_date, end_date, period: str) -> pd.DataFrame:
        """從 yfinance 取得歷史數據（帶熔斷保護）"""
        try:
            # 導入 YFinanceRateLimiter（避免循環導入）
            from main import YFinanceRateLimiter
            
            # 檢查熔斷
            if YFinanceRateLimiter.is_circuit_breaker_active():
                remaining = YFinanceRateLimiter.get_circuit_breaker_remaining()
                print(f"[DataSourceManager] yfinance 熔斷中，剩餘 {remaining} 秒")
                return None
            
            # 預先算日期字串（start/end 模式共用）
            start_str = end_str = None
            if not period:
                if isinstance(start_date, datetime.datetime):
                    start_str = start_date.strftime('%Y-%m-%d')
                else:
                    start_str = str(start_date)
                if isinstance(end_date, datetime.datetime):
                    end_str = end_date.strftime('%Y-%m-%d')
                else:
                    end_str = str(end_date) if end_date else datetime.datetime.now().strftime('%Y-%m-%d')

            def _fetch(tsym):
                tk = YFinanceRateLimiter.get_ticker_safe(tsym)
                if period:
                    return YFinanceRateLimiter.get_history(tk, period=period)
                return YFinanceRateLimiter.get_history(tk, start=start_str, end=end_str)

            # 構建 ticker：上櫃股先試 .TWO（proactive，省去 .TW 404 噪音與重試延遲）。
            # 順序由 twstock 市場別決定；查不到市場別者沿用 .TW→.TWO 舊 fallback。
            if market == "台股":
                try:
                    import twstock as _tw
                    _info = _tw.codes.get(str(symbol))
                    _is_otc = bool(_info and getattr(_info, 'market', '') == '上櫃')
                except Exception:
                    _is_otc = False
                suffixes = ['.TWO', '.TW'] if _is_otc else ['.TW', '.TWO']
            else:
                suffixes = ['']

            result = None
            for suf in suffixes:
                result = _fetch(f"{symbol}{suf}")
                if result is not None and not result.empty:
                    break

            return result
            
        except Exception as e:
            print(f"[DataSourceManager] yfinance 取得 {symbol} 失敗: {e}")
            return None
    
    @classmethod
    def get_realtime_price(cls, symbol: str, market: str = "台股") -> dict:
        """
        取得即時價格
        
        優先使用富邦 API，失敗時 fallback 到其他來源
        """
        import time as _t
        result = None

        # B2 #2：命中併發預抓快取（短 TTL）即回
        _rc = cls._realtime_cache.get(f"{symbol}|{market}")
        if _rc and _t.time() - _rc[0] < cls._realtime_cache_ttl:
            return _rc[1]

        # 台股優先使用富邦 API
        if market == "台股" and cls.is_fubon_available():
            result = FubonMarketData.get_quote(symbol)
            if result and result.get('price', 0) > 0:
                cls._reset_fubon_failure()
                return result
            else:
                cls._disable_fubon_temporarily()
        
        # Fallback 到 RealtimePriceFetcher
        result = RealtimePriceFetcher.get_realtime_price(symbol, market)
        
        return result
    
    @classmethod
    def get_current_source(cls) -> str:
        """取得目前使用的數據源"""
        if cls.is_fubon_available():
            return cls.SOURCE_FUBON
        return cls.SOURCE_YFINANCE
    
    @classmethod
    def get_stats(cls) -> dict:
        """取得統計資訊"""
        return {
            'current_source': cls.get_current_source(),
            'fubon_available': cls.is_fubon_available(),
            'fubon_stats': FubonMarketData.get_stats(),
            'fubon_disabled_until': cls._fubon_disabled_until,
            'fubon_failed_count': cls._fubon_failed_count
        }


# ============================================================================
# v4.3 新增：市場排行彈跳視窗
# ============================================================================

