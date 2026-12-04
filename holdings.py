"""由交易重播出持有股數與成本。純函式，不碰資料庫，也不匯入 app。

沒有持有表：每次都把一個標的的有效交易依 (traded_on, id) 排序後從頭算。

規則：
- buy、drip：股數增加；總成本加上 數量 × 價格（只算價格與數量，不含手續費與稅）。
- sell、capital_reduction：股數減少；總成本依平均成本等比例減少。
- stock_dividend：股數增加，總成本不變。
- split、merge：股數 × ratio，總成本不變。ratio 是「新股數 ÷ 舊股數」：
  一拆二填 2，二併一填 0.5。
- cash_dividend：不影響股數與成本。
平均成本 = 總成本 ÷ 股數；股數為 0 時沒有平均成本，總成本歸零。
"""

from dataclasses import dataclass
from decimal import Decimal

ZERO = Decimal(0)
QUANTITY_QUANT = Decimal("0.000001")  # 與 trades.quantity 的 numeric(20,6) 一致

ADDS_WITH_COST = ("buy", "drip")
REDUCES = ("sell", "capital_reduction")
RATIO_TYPES = ("split", "merge")


class NegativeHolding(Exception):
    """重播到某一筆交易時，持有會小於 0。"""

    def __init__(self, trade, quantity_before):
        super().__init__("持有不足")
        self.trade = trade
        self.quantity_before = quantity_before


@dataclass
class Holding:
    quantity: Decimal = ZERO
    total_cost: Decimal = ZERO

    @property
    def average_cost(self):
        if self.quantity <= 0:
            return None
        return self.total_cost / self.quantity


def sort_key(trade):
    # 新交易還沒有 id，排在同一天既有交易之後。
    return (trade.traded_on, trade.id if trade.id is not None else float("inf"))


def apply_trade(holding: Holding, trade):
    kind = trade.trade_type
    if kind in ADDS_WITH_COST:
        holding.quantity += trade.quantity
        holding.total_cost += trade.quantity * trade.price
    elif kind == "stock_dividend":
        holding.quantity += trade.quantity
    elif kind in REDUCES:
        if trade.quantity > holding.quantity:
            raise NegativeHolding(trade, holding.quantity)
        remaining = holding.quantity - trade.quantity
        if remaining == 0:
            holding.total_cost = ZERO
        else:
            holding.total_cost = holding.total_cost * remaining / holding.quantity
        holding.quantity = remaining
    elif kind in RATIO_TYPES:
        holding.quantity = holding.quantity * trade.ratio
    # cash_dividend：不影響股數與成本。


def replay(trades):
    """依序套用所有交易（呼叫端須已排除作廢的）。持有會小於 0 時拋 NegativeHolding。"""
    holding = Holding()
    for trade in sorted(trades, key=sort_key):
        apply_trade(holding, trade)
    return holding
