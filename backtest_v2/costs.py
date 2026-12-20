"""成本模型：買進收手續費、賣出收手續費＋證交稅，雙邊各加滑價。

一筆交易（含分批減碼）只在「實際成交的那一段股數」上收一次成本：
買進那天收一次買方成本，每次賣出只對賣掉的股數收賣方成本 → 合計恰好等於一個來回。
換倉、持有期間不重複收費（舊 backtesting.py 每次部位變動都收整個來回，已修正）。
"""

from __future__ import annotations

from dataclasses import dataclass, asdict

from config import QuantConfig as _QC


@dataclass
class CostModel:
    commission: float = _QC.COMMISSION_RATE    # 0.1425%
    discount: float = 1.0                      # 手續費折扣（如 0.28）
    tax: float = _QC.TAX_RATE                  # 證交稅 0.3%（只在賣出）
    slippage: float = 0.001                    # 單邊滑價（比例；0.001 = 0.1%）

    @property
    def fee(self):
        return self.commission * self.discount

    def buy_fill(self, px):
        """買進成交價（含滑價）。"""
        return px * (1 + self.slippage)

    def sell_fill(self, px):
        return px * (1 - self.slippage)

    def buy_cash(self, px, shares=1.0):
        """買進實付現金（成交價 × 股數 × (1+手續費)）。"""
        return self.buy_fill(px) * shares * (1 + self.fee)

    def sell_cash(self, px, shares=1.0):
        """賣出實收現金（成交價 × 股數 × (1−手續費−證交稅)）。"""
        return self.sell_fill(px) * shares * (1 - self.fee - self.tax)

    def round_trip_pct(self):
        """價格不變時一個來回的成本（%）。"""
        return (1 - self.sell_cash(1.0) / self.buy_cash(1.0)) * 100

    def to_dict(self):
        d = asdict(self)
        d['round_trip_pct'] = round(self.round_trip_pct(), 4)
        return d

    @classmethod
    def from_ui(cls, discount=1.0, slippage_pct=0.1):
        return cls(discount=float(discount), slippage=float(slippage_pct) / 100.0)
