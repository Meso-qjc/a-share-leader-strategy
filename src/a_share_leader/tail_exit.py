"""Close-confirmed tail exit with dated, same-pool breadth evidence."""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass
from decimal import Decimal

from .execution import _money


TAIL_EXIT_REASON = 'theme_weakness_breaks_prior_low'


def reaches_first_target(close, entry, rate):
    return Decimal(str(close)) >= Decimal(str(entry)) * (1 + Decimal(str(rate)))


@dataclass(frozen=True)
class Breadth:
    pool: str
    up: int
    valid: int
    previous_session: str | None = None

    @property
    def weak(self):
        return self.valid > 0 and 2 * self.up < self.valid


def observe_tail(position, day, row, breadth, watch):
    """Consume the previous watch or start one using the current completed bar."""
    if not position['sold'] or position['exit_pending']:
        return None, None

    observation = {'code': position['code'].split('.')[-1], 'entry_date': position['entry_date'], 'date': day}
    opening, high, low, close, volume = (row.get(key) for key in ('open', 'high', 'low', 'close', 'volume'))
    if (not row['tradable'] or not all(value and math.isfinite(value) and value > 0
                                     for value in (opening, high, low, close, volume))
            or not low <= min(opening, close) <= max(opening, close) <= high):
        return None, {**observation, 'state': 'missing_bar'}

    net = _money(position['proceeds'] + position['remaining'] * close - position['outlay'])
    if net <= 0:
        return None, {**observation, 'state': 'not_profitable'}
    if breadth is None:
        return None, {**observation, 'state': 'missing_breadth'}

    observation.update(pool=breadth.pool, up=breadth.up, valid=breadth.valid, close=close, marked_net_pnl=net)
    previous = dt.date.fromisoformat(day) - dt.timedelta(days=1)
    while previous.weekday() >= 5:
        previous -= dt.timedelta(days=1)
    expected = breadth.previous_session or previous.isoformat()
    if watch is not None and watch['pool'] == breadth.pool and watch['date'] == expected:
        trigger = breadth.weak and close < watch['low']
        return None, {**observation, 'state': 'confirmed' if trigger else 'watch_ended',
                      'watch_date': watch['date'], 'watch_low': watch['low'],
                      'watch_up': watch['up'], 'watch_valid': watch['valid']}
    if not breadth.weak:
        return None, {**observation, 'state': 'healthy_breadth'}
    return {'date': day, 'low': low, 'pool': breadth.pool, 'up': breadth.up, 'valid': breadth.valid}, {
        **observation, 'state': 'watch_started', 'low': low}
