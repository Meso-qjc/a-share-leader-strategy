"""Experimental completed-close take-profit. No ordinary price/trend stop."""
from decimal import Decimal

REASON = "hold30_full_take_profit"
DETAIL = "收盘相对模拟买入成交价严格超过30%，下一可卖开盘全部止盈"


def reaches_hold30(close: float, entry_price: float) -> bool:
    return Decimal(str(close)) > Decimal(str(entry_price)) * Decimal("1.30")
