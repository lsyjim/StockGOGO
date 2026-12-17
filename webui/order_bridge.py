"""下單橋接（安全優先）。

- 新介面不登入富邦（登入視窗尚未設計），也不建立第二個 SDK 連線：get_trader() 只在本行程
  已有登入的 trader 時才使用；因此預設狀態一定是「未登入」，與舊介面互不干擾。
- 送出委託分兩步：preview()（驗證、算預估金額、發一次性 token）→ 前端確認視窗 → submit(token)。
  submit 會再檢查 webui_live_order_enabled（預設 false）與登入狀態，任何一項不符就拒絕。
- 不回傳、不印出任何帳號、密碼、憑證、token 內容（token 只是本機一次性隨機碼，與券商無關）。
- 欄位與選項取自 fubon_trading.FubonTrader.place_order 支援的值。
"""

import datetime
import secrets
import threading
import time

from webui import settings

SIDES = {'buy': '買進', 'sell': '賣出'}
PRICE_TYPES = ['限價', '市價', '平盤價']
TIME_IN_FORCE = ['當日有效', '立即成交否則取消', '全部成交否則取消']
MARKET_TYPES = ['一般', '盤中零股', '定盤']
LOT = 1000
TOKEN_TTL = 90

_pending = {}
_lock = threading.Lock()


def _ft():
    try:
        import fubon_trading as ft
        return ft
    except Exception:
        return None


def _trader_if_logged_in():
    """只讀取本行程既有的全域 trader；不建立登入、不觸發任何連線。"""
    ft = _ft()
    if not ft:
        return None
    tr = getattr(ft, '_global_trader', None)
    return tr if (tr is not None and getattr(tr, 'is_logged_in', False)) else None


def status():
    ft = _ft()
    tr = _trader_if_logged_in()
    return {
        'sdk_available': bool(ft and getattr(ft, 'FUBON_SDK_AVAILABLE', False)),
        'logged_in': tr is not None,
        'live_enabled': settings.live_order_enabled(),
        'options': {'sides': SIDES, 'price_types': PRICE_TYPES, 'time_in_force': TIME_IN_FORCE,
                    'market_types': MARKET_TYPES, 'lot': LOT},
        'login_note': ("新介面不登入富邦（富邦登入視窗尚未設計），報價改用公開行情；"
                       "庫存、委託與下單請在舊介面操作。") if tr is None else '',
    }


def quote(symbol):
    symbol = str(symbol or '').strip()
    if not symbol:
        raise ValueError("請輸入股票代號")
    tr = _trader_if_logged_in()
    if tr is not None:
        r = tr.get_quote(symbol)
        if r.get('success'):
            d = r['data']
            return {'source': '富邦即時', 'symbol': symbol, 'name': d.get('name', ''),
                    'price': d.get('close'), 'change': d.get('change'), 'change_pct': d.get('change_percent'),
                    'bid': d.get('bid_price'), 'ask': d.get('ask_price'), 'limit_up': None, 'limit_down': None}
    from data_fetcher import RealtimePriceFetcher
    d = RealtimePriceFetcher.get_realtime_price(symbol, '台股')
    if not d or not d.get('price'):
        raise ValueError(f"取不到 {symbol} 的報價")
    return {'source': '公開行情（' + str(d.get('source', '')) + '）', 'symbol': symbol, 'name': d.get('name', ''),
            'price': d.get('price'), 'change': d.get('change'), 'change_pct': d.get('change_pct'),
            'prev_close': d.get('prev_close'), 'time': d.get('time'),
            'bid': None, 'ask': None, 'limit_up': None, 'limit_down': None}


def inventory():
    tr = _trader_if_logged_in()
    if tr is None:
        return {'logged_in': False, 'rows': [], 'total_pnl': None}
    r = tr.get_inventories()
    rows = r.get('data', []) if r.get('success') else []
    total = None
    try:
        total = sum(float(x.get('pnl') or x.get('unrealized_pnl') or 0) for x in rows)
    except Exception:
        pass
    return {'logged_in': True, 'rows': rows, 'total_pnl': total, 'message': r.get('message', '')}


def orders():
    tr = _trader_if_logged_in()
    if tr is None:
        return {'logged_in': False, 'rows': []}
    r = tr.get_order_results()
    return {'logged_in': True, 'rows': r.get('data', []), 'message': r.get('message', '')}


def _validate(o):
    symbol = str(o.get('symbol') or '').strip()
    if not symbol or not symbol.isalnum():
        raise ValueError("股票代號格式錯誤")
    side = o.get('side')
    if side not in SIDES:
        raise ValueError("買賣別錯誤")
    pt = o.get('price_type') if o.get('price_type') in PRICE_TYPES else None
    tif = o.get('time_in_force') if o.get('time_in_force') in TIME_IN_FORCE else None
    mt = o.get('market_type') if o.get('market_type') in MARKET_TYPES else None
    if not (pt and tif and mt):
        raise ValueError("委託條件錯誤")
    price = None
    if pt == '限價':
        try:
            price = float(o.get('price'))
        except (TypeError, ValueError):
            raise ValueError("限價單需要委託價格")
        if price <= 0:
            raise ValueError("委託價格必須大於 0")
    try:
        qty = int(o.get('quantity'))
    except (TypeError, ValueError):
        raise ValueError("數量格式錯誤")
    if qty <= 0:
        raise ValueError("數量必須大於 0")
    # 一般／定盤以「張」輸入；盤中零股以「股」輸入（1 張 = 1000 股）
    shares = qty if mt == '盤中零股' else qty * LOT
    if mt == '盤中零股' and shares >= LOT:
        raise ValueError("盤中零股數量需小於 1,000 股")
    ref_price = price if price else _float(o.get('ref_price'))
    est = round(ref_price * shares) if ref_price else None
    return {'symbol': symbol, 'side': side, 'side_label': SIDES[side], 'price_type': pt,
            'price': price, 'quantity_input': qty, 'shares': shares,
            'unit': '股' if mt == '盤中零股' else '張', 'time_in_force': tif, 'market_type': mt,
            'est_amount': est, 'name': str(o.get('name') or '')}


def _float(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def preview(order):
    o = _validate(order or {})
    st = status()
    o['live_enabled'] = st['live_enabled']
    o['logged_in'] = st['logged_in']
    if not st['live_enabled']:
        o['blocked'] = "新介面下單尚未啟用"
        return o
    if not st['logged_in']:
        o['blocked'] = "尚未登入富邦"
        return o
    token = secrets.token_hex(16)
    with _lock:
        _gc()
        _pending[token] = (time.time(), o)
    o['token'] = token
    return o


def submit(token):
    with _lock:
        _gc()
        item = _pending.pop(str(token or ''), None)
    if not item:
        return {'success': False, 'message': '確認已逾時或無效，請重新送出'}
    _, o = item
    if not settings.live_order_enabled():
        return {'success': False, 'message': '新介面下單尚未啟用'}
    tr = _trader_if_logged_in()
    if tr is None:
        return {'success': False, 'message': '尚未登入富邦'}
    r = tr.place_order(symbol=o['symbol'], action=o['side'], price=o['price'], quantity=o['shares'],
                       price_type=o['price_type'], market_type=o['market_type'], time_in_force=o['time_in_force'])
    print(f"[WebUI 下單] {datetime.datetime.now():%H:%M:%S} {o['side_label']} {o['symbol']} "
          f"{o['shares']} 股 @ {o['price'] or o['price_type']} → {'成功' if r.get('success') else '失敗'}")
    return {'success': bool(r.get('success')), 'message': r.get('message', ''), 'order_no': r.get('order_no', '')}


def cancel(order_no):
    if not settings.live_order_enabled():
        return {'success': False, 'message': '新介面下單尚未啟用'}
    tr = _trader_if_logged_in()
    if tr is None:
        return {'success': False, 'message': '尚未登入富邦'}
    return tr.cancel_order(str(order_no))


def _gc():
    now = time.time()
    for k in [k for k, (t, _) in _pending.items() if now - t > TOKEN_TTL]:
        _pending.pop(k, None)
