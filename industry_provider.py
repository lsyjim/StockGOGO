"""
industry_provider.py - 產業／族群資料提供者（免費官方來源）

================================================================================
版本: v1.0.0
用途: 提供「產業分類」與「概念股／題材分群」的清單與成分股，並附帶當日行情
      （收盤價、漲跌、漲跌幅、成交量），供 trend_scanner / market_trend_manager /
      database_upgrade 使用。

================================================================================
來源優先順序（全部免費、無金鑰）
================================================================================

產業分類（個股 → 產業名稱）
  1. twstock.codes[symbol].group          離線、零網路、含中文產業名
  2. TWSE OpenAPI  上市公司基本資料        https://openapi.twse.com.tw/v1/opendata/t187ap03_L
     TPEx OpenAPI  上櫃公司基本資料        https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O
     （回傳的是「產業別代號」，以 _INDUSTRY_CODE_NAME 對照成中文名）
  3. 取不到 → 空字串／空清單

當日行情快照（成分股的價量、產業漲跌家數）
  - TWSE OpenAPI  上市個股日成交資訊      https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL
  - TPEx OpenAPI  上櫃日收盤行情          https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes

概念股／題材分群
  - 本地 theme_map.json（{"themes": {題材名: [代號, ...]}}），即概念股／題材分群來源

================================================================================
設計約束
================================================================================
- 本地快取：JSON 檔 industry_cache.json，TTL 1 天（以日期字串判定）
- 所有網路請求都有 timeout；任何失敗一律回傳空結果，絕不拋例外
- 回傳欄位與舊版第三方 API 完全一致，呼叫端無須改動資料結構：
    清單   : {'id', 'name', 'up_count', 'down_count', 'change_pct'}
    成分股 : {'symbol', 'name', 'price', 'change', 'change_pct', 'volume'}
  其中 id 直接用「產業名稱／題材名稱」（免費來源沒有數字 id，名稱本身即穩定鍵）

================================================================================
使用範例
================================================================================

```python
from industry_provider import IndustryProvider

IndustryProvider.get_industry('2330')          # '半導體業'
IndustryProvider.get_industry_list()           # [{'id': '半導體業', ...}, ...]
IndustryProvider.get_industry_stocks('半導體業', 50)
IndustryProvider.get_concept_list()            # 來自 theme_map.json
IndustryProvider.get_concept_stocks('功率元件', 50)
```
"""

import os
import json
import datetime
import threading

try:
    import requests
    REQUESTS_AVAILABLE = True
except ImportError:  # pragma: no cover - requests 是專案既有依賴
    REQUESTS_AVAILABLE = False

_ROOT = os.path.dirname(os.path.abspath(__file__))


# ============================================================================
# 公開資訊觀測站「產業別代號」→ 中文名（TWSE / TPEx 基本資料共用同一套代號）
# 僅作為 twstock 取不到時的備援對照
# ============================================================================
_INDUSTRY_CODE_NAME = {
    '01': '水泥工業', '02': '食品工業', '03': '塑膠工業', '04': '紡織纖維',
    '05': '電機機械', '06': '電器電纜', '07': '化學生技醫療', '08': '玻璃陶瓷',
    '09': '造紙工業', '10': '鋼鐵工業', '11': '橡膠工業', '12': '汽車工業',
    '13': '電子工業', '14': '建材營造', '15': '航運業', '16': '觀光餐旅',
    '17': '金融保險', '18': '貿易百貨', '19': '綜合', '20': '其他',
    '21': '化學工業', '22': '生技醫療業', '23': '油電燃氣業', '24': '半導體業',
    '25': '電腦及週邊設備業', '26': '光電業', '27': '通信網路業',
    '28': '電子零組件業', '29': '電子通路業', '30': '資訊服務業',
    '31': '其他電子業', '32': '文化創意業', '33': '農業科技業',
    '34': '電子商務', '35': '綠能環保', '36': '數位雲端', '37': '運動休閒',
    '38': '居家生活', '80': '管理股票',
}


class IndustryProvider:
    """產業／族群資料提供者（免費來源 + 本地 1 天 TTL 快取）"""

    # --- 資料來源 ---------------------------------------------------------
    TWSE_QUOTE_URL = "https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"
    TWSE_BASIC_URL = "https://openapi.twse.com.tw/v1/opendata/t187ap03_L"
    TPEX_QUOTE_URL = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes"
    TPEX_BASIC_URL = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O"

    TIMEOUT = 12
    CACHE_FILE = os.path.join(_ROOT, 'industry_cache.json')
    THEME_MAP_FILE = os.path.join(_ROOT, 'theme_map.json')

    # --- 記憶體快取（行程內）---------------------------------------------
    _lock = threading.Lock()
    _industry_map = None        # {symbol: industry_name}
    _quotes = None              # {symbol: quote dict}
    _themes = None              # {theme_name: [symbol, ...]}
    _cache_date = None          # 'YYYY-MM-DD'
    _disk_loaded = False

    # ========================================================================
    # 公開 API
    # ========================================================================

    @classmethod
    def get_industry(cls, symbol):
        """
        取得單一個股的產業名稱。

        優先 twstock（離線），其次 TWSE/TPEx OpenAPI 基本資料；取不到回傳 ''。
        """
        symbol = str(symbol or '').strip()
        if not symbol:
            return ''

        # 1) twstock（離線、最快）
        name = cls._industry_from_twstock(symbol)
        if name:
            return name

        # 2) OpenAPI 基本資料（含快取）
        try:
            return cls._get_industry_map().get(symbol, '')
        except Exception:
            return ''

    @classmethod
    def get_industry_list(cls):
        """
        取得產業清單（含當日漲跌家數與家數比）。

        回傳 [{'id', 'name', 'up_count', 'down_count', 'change_pct'}]；失敗回傳 []。
        change_pct 沿用舊語意：(漲家數 - 跌家數) / (漲+跌) * 100。
        """
        try:
            groups = cls._group_symbols_by_industry()
            if not groups:
                return []
            quotes = cls._get_quotes()
            return cls._build_category_list(groups, quotes)
        except Exception as e:
            print(f"[IndustryProvider] 取得產業清單失敗: {e}")
            return []

    @classmethod
    def get_industry_stocks(cls, industry_id, top_n=50):
        """
        取得某產業的成分股（依成交量遞減）。

        industry_id 為產業名稱；失敗或查無資料回傳 []。
        """
        try:
            groups = cls._group_symbols_by_industry()
            symbols = groups.get(str(industry_id or '').strip(), [])
            if not symbols:
                return []
            return cls._build_stock_list(symbols, top_n)
        except Exception as e:
            print(f"[IndustryProvider] 取得產業成分股失敗 {industry_id}: {e}")
            return []

    @classmethod
    def get_concept_list(cls):
        """
        取得概念股／題材清單（來源：本地 theme_map.json）。

        回傳格式同 get_industry_list；theme_map.json 不存在或毀損回傳 []。
        """
        try:
            themes = cls._get_themes()
            if not themes:
                return []
            quotes = cls._get_quotes()
            return cls._build_category_list(themes, quotes)
        except Exception as e:
            print(f"[IndustryProvider] 取得題材清單失敗: {e}")
            return []

    @classmethod
    def get_concept_stocks(cls, concept_id, top_n=50):
        """
        取得某題材的成分股（依成交量遞減）。

        concept_id 為 theme_map.json 中的題材名稱；查無資料回傳 []。
        """
        try:
            themes = cls._get_themes()
            symbols = themes.get(str(concept_id or '').strip(), [])
            if not symbols:
                return []
            return cls._build_stock_list(symbols, top_n)
        except Exception as e:
            print(f"[IndustryProvider] 取得題材成分股失敗 {concept_id}: {e}")
            return []

    @classmethod
    def clear_cache(cls):
        """清除記憶體與磁碟快取（下次呼叫重新抓取）"""
        with cls._lock:
            cls._industry_map = None
            cls._quotes = None
            cls._themes = None
            cls._cache_date = None
            cls._disk_loaded = False
        try:
            if os.path.exists(cls.CACHE_FILE):
                os.remove(cls.CACHE_FILE)
        except Exception:
            pass

    # ========================================================================
    # 內部：快取
    # ========================================================================

    @classmethod
    def _today(cls):
        return datetime.datetime.now().strftime('%Y-%m-%d')

    @classmethod
    def _load_disk_cache(cls):
        """載入磁碟快取（TTL 1 天；過期或毀損視為沒有快取）"""
        if cls._disk_loaded:
            return
        cls._disk_loaded = True
        try:
            if not os.path.exists(cls.CACHE_FILE):
                return
            with open(cls.CACHE_FILE, 'r', encoding='utf-8') as f:
                blob = json.load(f)
            if not isinstance(blob, dict) or blob.get('date') != cls._today():
                return
            im = blob.get('industry_map')
            qt = blob.get('quotes')
            if isinstance(im, dict) and im:
                cls._industry_map = im
            if isinstance(qt, dict) and qt:
                cls._quotes = qt
            cls._cache_date = blob.get('date')
        except Exception:
            # 毀損的快取檔不應讓任何功能失敗
            pass

    @classmethod
    def _save_disk_cache(cls):
        """寫出磁碟快取（失敗靜默忽略）"""
        try:
            blob = {
                'date': cls._today(),
                'industry_map': cls._industry_map or {},
                'quotes': cls._quotes or {},
            }
            tmp = cls.CACHE_FILE + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(blob, f, ensure_ascii=False)
            os.replace(tmp, cls.CACHE_FILE)
        except Exception:
            pass

    # ========================================================================
    # 內部：HTTP
    # ========================================================================

    @classmethod
    def _fetch_json(cls, url):
        """GET JSON；任何失敗回傳 None（不拋例外）"""
        if not REQUESTS_AVAILABLE:
            return None
        headers = {
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
                          'AppleWebKit/537.36',
            'Accept': 'application/json',
        }
        try:
            resp = requests.get(url, headers=headers, timeout=cls.TIMEOUT)
            if resp.status_code == 200:
                return resp.json()
            print(f"[IndustryProvider] HTTP {resp.status_code}: {url}")
        except Exception as e:
            print(f"[IndustryProvider] 請求失敗 {url}: {e}")
        return None

    # ========================================================================
    # 內部：產業對照表
    # ========================================================================

    @staticmethod
    def _industry_from_twstock(symbol):
        """twstock 離線產業分類；取不到回傳 ''"""
        try:
            import twstock
            info = twstock.codes.get(symbol)
            if info is not None:
                return (getattr(info, 'group', '') or '').strip()
        except Exception:
            pass
        return ''

    @classmethod
    def _get_industry_map(cls):
        """
        {symbol: industry_name}；來源：TWSE + TPEx 上市櫃公司基本資料（1 天 TTL）。

        僅在 twstock 查不到時才需要，所以是懶載入。
        """
        with cls._lock:
            cls._load_disk_cache()
            if cls._industry_map is not None and cls._cache_date == cls._today():
                return cls._industry_map

            mapping = {}

            twse = cls._fetch_json(cls.TWSE_BASIC_URL) or []
            if isinstance(twse, list):
                for row in twse:
                    if not isinstance(row, dict):
                        continue
                    code = str(row.get('公司代號', '') or '').strip()
                    ind = _INDUSTRY_CODE_NAME.get(
                        str(row.get('產業別', '') or '').strip())
                    if code and ind:
                        mapping[code] = ind

            tpex = cls._fetch_json(cls.TPEX_BASIC_URL) or []
            if isinstance(tpex, list):
                for row in tpex:
                    if not isinstance(row, dict):
                        continue
                    code = str(row.get('SecuritiesCompanyCode', '') or '').strip()
                    ind = _INDUSTRY_CODE_NAME.get(
                        str(row.get('SecuritiesIndustryCode', '') or '').strip())
                    if code and ind:
                        mapping.setdefault(code, ind)

            cls._industry_map = mapping
            cls._cache_date = cls._today()
            if mapping:
                cls._save_disk_cache()
            return mapping

    @classmethod
    def _group_symbols_by_industry(cls):
        """
        {industry_name: [symbol, ...]}

        以當日行情快照的個股為母體（確保成分股都有價量），產業名稱優先取 twstock，
        twstock 無資料者才回退 OpenAPI 基本資料。行情快照抓不到時回傳 {}。
        """
        quotes = cls._get_quotes()
        if not quotes:
            return {}

        groups = {}
        fallback_needed = []

        for sym in quotes:
            ind = cls._industry_from_twstock(sym)
            if ind:
                groups.setdefault(ind, []).append(sym)
            else:
                fallback_needed.append(sym)

        if fallback_needed:
            api_map = cls._get_industry_map()
            if api_map:
                for sym in fallback_needed:
                    ind = api_map.get(sym)
                    if ind:
                        # 對齊 twstock 的命名（OpenAPI 代號名少/多一個「業」字），
                        # 否則會生出「金融保險」與「金融保險業」兩個近重複分群
                        ind = cls._align_group_name(ind, groups)
                        groups.setdefault(ind, []).append(sym)

        return groups

    @staticmethod
    def _align_group_name(name, groups):
        """把備援來源的產業名對齊到已存在的分群名（處理尾字「業」的差異）"""
        if name in groups:
            return name
        if name + '業' in groups:
            return name + '業'
        if name.endswith('業') and name[:-1] in groups:
            return name[:-1]
        return name

    # ========================================================================
    # 內部：題材分群（theme_map.json）
    # ========================================================================

    @classmethod
    def _get_themes(cls):
        """{theme_name: [symbol, ...]}；檔案不存在或毀損回傳 {}"""
        if cls._themes is not None:
            return cls._themes

        themes = {}
        try:
            with open(cls.THEME_MAP_FILE, 'r', encoding='utf-8') as f:
                blob = json.load(f)
            raw = blob.get('themes') if isinstance(blob, dict) else None
            if isinstance(raw, dict):
                for name, syms in raw.items():
                    if not isinstance(syms, (list, tuple)):
                        continue
                    clean = [str(s).strip() for s in syms if str(s).strip()]
                    if clean:
                        themes[str(name).strip()] = clean
        except FileNotFoundError:
            print("[IndustryProvider] 找不到 theme_map.json，題材分群停用")
        except Exception as e:
            print(f"[IndustryProvider] 讀取 theme_map.json 失敗: {e}")

        cls._themes = themes
        return themes

    # ========================================================================
    # 內部：當日行情快照
    # ========================================================================

    @classmethod
    def _get_quotes(cls):
        """
        {symbol: {'symbol','name','price','change','change_pct','volume'}}

        上市（TWSE STOCK_DAY_ALL）+ 上櫃（TPEx 日收盤行情），只保留 4 位數字代號
        （排除 ETF／權證／存託憑證）。TTL 1 天；兩邊都失敗回傳 {}。
        """
        with cls._lock:
            cls._load_disk_cache()
            if cls._quotes is not None and cls._cache_date == cls._today():
                return cls._quotes

            quotes = {}

            twse = cls._fetch_json(cls.TWSE_QUOTE_URL) or []
            if isinstance(twse, list):
                for row in twse:
                    q = cls._parse_twse_quote(row)
                    if q:
                        quotes[q['symbol']] = q

            tpex = cls._fetch_json(cls.TPEX_QUOTE_URL) or []
            if isinstance(tpex, list):
                for row in tpex:
                    q = cls._parse_tpex_quote(row)
                    if q and q['symbol'] not in quotes:
                        quotes[q['symbol']] = q

            cls._quotes = quotes
            cls._cache_date = cls._today()
            if quotes:
                cls._save_disk_cache()
            return quotes

    @staticmethod
    def _is_common_stock(code):
        """只收 4 位純數字的普通股代號（'00' 開頭為 ETF，排除）"""
        return len(code) == 4 and code.isdigit() and not code.startswith('00')

    @staticmethod
    def _to_float(value):
        """寬鬆數字解析（處理 '', '--', 'X', '+1.20', '1,234'）"""
        try:
            s = str(value).strip().replace(',', '').replace('+', '')
            if not s or s in ('--', '---', 'X', 'x', 'null', 'None'):
                return 0.0
            return float(s)
        except (TypeError, ValueError):
            return 0.0

    @classmethod
    def _make_quote(cls, code, name, close, change, shares):
        """組裝統一格式的行情 dict（成交量單位：張）"""
        prev_close = close - change
        change_pct = (change / prev_close * 100) if prev_close > 0 else 0.0
        return {
            'symbol': code,
            'name': name,
            'price': round(close, 2),
            'change': round(change, 2),
            'change_pct': round(change_pct, 2),
            'volume': int(shares / 1000),
        }

    @classmethod
    def _parse_twse_quote(cls, row):
        """解析 TWSE STOCK_DAY_ALL 單列；非普通股或無收盤價回傳 None"""
        if not isinstance(row, dict):
            return None
        code = str(row.get('Code', '') or '').strip()
        if not cls._is_common_stock(code):
            return None
        close = cls._to_float(row.get('ClosingPrice'))
        if close <= 0:
            return None
        return cls._make_quote(
            code,
            str(row.get('Name', '') or '').strip(),
            close,
            cls._to_float(row.get('Change')),
            cls._to_float(row.get('TradeVolume')),
        )

    @classmethod
    def _parse_tpex_quote(cls, row):
        """解析 TPEx 日收盤行情單列；非普通股或無收盤價回傳 None"""
        if not isinstance(row, dict):
            return None
        code = str(row.get('SecuritiesCompanyCode', '') or '').strip()
        if not cls._is_common_stock(code):
            return None
        close = cls._to_float(row.get('Close'))
        if close <= 0:
            return None
        return cls._make_quote(
            code,
            str(row.get('CompanyName', '') or '').strip(),
            close,
            cls._to_float(row.get('Change')),
            cls._to_float(row.get('TradingShares')),
        )

    # ========================================================================
    # 內部：組裝回傳結構（與舊版第三方 API 欄位一致）
    # ========================================================================

    @classmethod
    def _build_category_list(cls, groups, quotes):
        """
        groups: {name: [symbol, ...]} → [{'id','name','up_count','down_count','change_pct'}]

        無行情快照時仍回傳清單（家數與 change_pct 為 0），讓呼叫端至少拿到分群名稱。
        """
        result = []
        for name, symbols in groups.items():
            up = down = 0
            for sym in symbols:
                q = quotes.get(sym)
                if not q:
                    continue
                if q['change'] > 0:
                    up += 1
                elif q['change'] < 0:
                    down += 1
            total = up + down
            change_pct = ((up - down) / total * 100) if total > 0 else 0.0
            result.append({
                'id': name,
                'name': name,
                'up_count': up,
                'down_count': down,
                'change_pct': round(change_pct, 1),
            })
        result.sort(key=lambda x: x['change_pct'], reverse=True)
        return result

    @classmethod
    def _build_stock_list(cls, symbols, top_n):
        """
        symbols → [{'symbol','name','price','change','change_pct','volume'}]，依成交量遞減。

        沒有行情的代號會被略過（而非給 0 價，避免污染下游動能計算）。
        """
        quotes = cls._get_quotes()
        if not quotes:
            return []
        rows = [quotes[s] for s in symbols if s in quotes]
        rows.sort(key=lambda x: x.get('volume', 0), reverse=True)
        try:
            n = int(top_n)
        except (TypeError, ValueError):
            n = 50
        if n > 0:
            rows = rows[:n]
        # 回傳淺拷貝，避免呼叫端就地修改汙染快取
        return [dict(r) for r in rows]


# ============================================================================
# 便捷函數
# ============================================================================

def get_industry(symbol):
    """取得個股產業名稱（取不到回傳 ''）"""
    return IndustryProvider.get_industry(symbol)


def get_industry_list():
    """取得產業清單"""
    return IndustryProvider.get_industry_list()


def get_concept_list():
    """取得題材／概念股清單（theme_map.json）"""
    return IndustryProvider.get_concept_list()


# ============================================================================
# 主程式（測試用）
# ============================================================================

if __name__ == '__main__':
    print("=" * 70)
    print("  IndustryProvider 測試")
    print("=" * 70)

    print(f"\n2330 產業: {IndustryProvider.get_industry('2330')}")
    print(f"6488 產業: {IndustryProvider.get_industry('6488')}")

    inds = IndustryProvider.get_industry_list()
    print(f"\n產業清單 {len(inds)} 類（前 5 強）:")
    for row in inds[:5]:
        print(f"  {row['name']:<14} 漲{row['up_count']:>3} 跌{row['down_count']:>3} "
              f"家數比 {row['change_pct']:>6.1f}")

    if inds:
        top = inds[0]['id']
        stocks = IndustryProvider.get_industry_stocks(top, 5)
        print(f"\n{top} 成交量前 5:")
        for s in stocks:
            print(f"  {s['symbol']} {s['name']:<8} {s['price']:>8.2f} "
                  f"{s['change_pct']:>+6.2f}%  {s['volume']:>10,} 張")

    cons = IndustryProvider.get_concept_list()
    print(f"\n題材清單 {len(cons)} 類（前 5 強）:")
    for row in cons[:5]:
        print(f"  {row['name']:<16} 漲{row['up_count']:>3} 跌{row['down_count']:>3} "
              f"家數比 {row['change_pct']:>6.1f}")
