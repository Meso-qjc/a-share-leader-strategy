"""Fees, legal fill prices and stock universe for paper execution."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP


class IncompleteReplayInput(ValueError):
    """Required historical evidence is missing, not a no-signal trading day."""


def is_sh_sz_a_share(code: str) -> bool:
    """Explicit RMB A-share whitelist; no BJ, B shares, indices, ETFs or OTC."""
    code = code.lower()
    return bool(re.fullmatch(r"(?:sh\.(?:60\d{4}|688\d{3})|sz\.(?:00|30)\d{4})", code))


@dataclass(frozen=True)
class ReplayPrice:
    code: str
    open: float
    close: float
    tradable: bool
    upper_limit: float | None
    lower_limit: float | None
    entry_permitted: bool = True
    status_exit_required: bool = False


@dataclass(frozen=True)
class ReplayCosts:
    """Cost assumptions in CNY."""
    commission_rate: float = 0.0003
    minimum_commission: float = 5.0
    transfer_rate: float = 0.00001
    sell_stamp_rate: float = 0.0005
    slippage_rate: float = 0.001

    def __post_init__(self):
        if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in vars(self).values()):
            raise ValueError("Costs must be finite nonnegative values")
        if self.slippage_rate >= 1:
            raise ValueError("Slippage must be below 100%")


def security(code):
    return ('sh.' if code.startswith(('60', '688')) else 'sz.') + code


def _money(value: float) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _fees(notional: float, sell: bool, costs: ReplayCosts) -> float:
    # Multiply in Decimal too: binary 49050 * .0003 falls just below 14.715,
    # incorrectly rounding a half-cent commission down by one cent.
    amount = Decimal(str(notional))
    commission = _money(max(Decimal(str(costs.minimum_commission)), amount * Decimal(str(costs.commission_rate))))
    transfer = _money(amount * Decimal(str(costs.transfer_rate)))
    stamp = _money(amount * Decimal(str(costs.sell_stamp_rate))) if sell else 0.0
    return _money(commission + transfer + stamp)


def _fill_price(bar: ReplayPrice, *, sell: bool, costs: ReplayCosts) -> float | None:
    if not bar.tradable:
        return None
    if not math.isfinite(bar.open) or bar.open <= 0:
        raise IncompleteReplayInput(f"{bar.code}: valid opening price missing")
    if bar.upper_limit is None or bar.lower_limit is None:
        raise IncompleteReplayInput(f"{bar.code}: historical price limits missing")
    if not 0 < bar.lower_limit <= bar.upper_limit:
        raise IncompleteReplayInput(f"{bar.code}: invalid price limits")
    if not bar.lower_limit - 0.00001 <= bar.open <= bar.upper_limit + 0.00001:
        raise IncompleteReplayInput(f"{bar.code}: opening price conflicts with historical price limits")
    # No auction queue evidence: opening at the limit is conservatively
    # unfillable. Never use the day's later high/low to assert an opening fill.
    if (sell and bar.open <= bar.lower_limit + 0.00001) or (not sell and bar.open >= bar.upper_limit - 0.00001):
        return None
    value = Decimal(str(bar.open)) * (Decimal(1) + Decimal(str(-costs.slippage_rate if sell else costs.slippage_rate)))
    value = float(value.quantize(Decimal("0.01"), rounding=ROUND_FLOOR if sell else ROUND_CEILING))
    return value if bar.lower_limit <= value <= bar.upper_limit else None
