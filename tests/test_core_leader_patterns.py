from __future__ import annotations

import datetime as dt
import unittest
from dataclasses import replace

from a_share_leader.leader_patterns import detect_leader_patterns
from a_share_leader.models import Bar


AS_OF = dt.date(2026, 10, 13)


def sample_bars() -> list[Bar]:
    return [Bar(date=AS_OF-dt.timedelta(days=160-index), open=10+index*0.025,
                close=10.02+index*0.025, high=10.08+index*0.025,
                low=9.97+index*0.025, volume=100_000) for index in range(160)]


def dual_bars(*, limit=False, code="000001") -> list[Bar]:
    bars = sample_bars()
    previous = bars[-6].close
    gain = 0.20 if code.startswith(("30", "688")) else 0.10
    gain = gain if limit else gain*0.6
    first = previous*(1+gain)
    bars[-5] = replace(bars[-5], open=previous*1.002, close=first, high=first*1.001,
                        low=previous*0.999, volume=200_000)
    for offset, fraction in [(4, 0.995), (3, 0.993)]:
        close = first*fraction
        bars[-offset] = replace(bars[-offset], open=first*0.998, close=close,
                                high=first, low=first*0.990, volume=80_000)
    second = bars[-3].close*(1+gain)
    bars[-2] = replace(bars[-2], open=bars[-3].close*1.002, close=second,
                        high=second*1.001, low=bars[-3].close*0.999, volume=200_000)
    bars[-1] = replace(bars[-1], open=second*0.999, close=second,
                        high=second*1.002, low=second*0.995, volume=100_000)
    return bars


class LeaderPatternTests(unittest.TestCase):
    def test_dual_strong_yang_is_not_automatically_two_limit_ups(self):
        result = detect_leader_patterns(dual_bars(), "000001", as_of=AS_OF)
        self.assertTrue(result["dual_yang"]["confirmed"])
        self.assertFalse(result["dual_yang"]["two_limit_up_subtype"])
        self.assertIn("双阳开泰（双强阳研究版）", result["matches"])
        self.assertNotIn("二龙戏珠（双涨停子型）", result["matches"])

    def test_two_limit_up_subtype_uses_the_stock_limit_group(self):
        for code in ["000001", "688001", "302132"]:
            result = detect_leader_patterns(dual_bars(limit=True, code=code), code, as_of=AS_OF)
            self.assertTrue(result["dual_yang"]["two_limit_up_subtype"], code)
            self.assertTrue(result["limit_new_high"]["confirmed"], code)

    def test_uncontrolled_pullback_invalidates_dual_shape(self):
        bars = dual_bars()
        bars[-4] = replace(bars[-4], low=bars[-5].low*0.95)
        result = detect_leader_patterns(bars, "000001", as_of=AS_OF)
        self.assertFalse(result["dual_yang"]["confirmed"])

    def test_heavy_pullback_volume_is_not_a_controlled_pause(self):
        bars = dual_bars()
        bars[-4] = replace(bars[-4], volume=500_000)
        bars[-3] = replace(bars[-3], volume=500_000)
        self.assertFalse(detect_leader_patterns(bars, "000001", as_of=AS_OF)["dual_yang"]["confirmed"])

    def test_current_day_candle_cannot_confirm_a_pattern(self):
        bars = dual_bars()
        bars[-2] = replace(bars[-2], date=AS_OF)
        bars[-1] = replace(bars[-1], date=AS_OF+dt.timedelta(days=1))
        result = detect_leader_patterns(bars, "000001", as_of=AS_OF)
        self.assertFalse(result["dual_yang"]["confirmed"])
        self.assertLess(result["as_of_date"], AS_OF.isoformat())

    def test_violence_requires_recovery_not_only_a_large_drop(self):
        bars = [replace(bar, open=10*1.006**i*0.998, close=10*1.006**i,
                        high=10*1.006**i*1.003, low=10*1.006**i*0.997)
                for i, bar in enumerate(sample_bars())]
        previous = bars[-4].close
        bars[-3] = replace(bars[-3], open=previous, high=previous*1.01,
                           low=previous*0.97, close=previous*1.005, volume=200_000)
        shock_high = bars[-3].high
        bars[-2] = replace(bars[-2], open=shock_high, low=previous*0.999,
                           high=shock_high*1.02, close=shock_high*1.015, volume=150_000)
        bars[-1] = replace(bars[-1], open=shock_high*1.01, low=shock_high*1.005,
                           high=shock_high*1.025, close=shock_high*1.02, volume=120_000)
        result = detect_leader_patterns(bars, "000001", as_of=AS_OF)
        self.assertTrue(result["violent_washout"]["confirmed"])
        bars[-1] = replace(bars[-1], close=previous*0.95, low=previous*0.94)
        self.assertFalse(detect_leader_patterns(bars, "000001", as_of=AS_OF)["violent_washout"]["confirmed"])

    def test_continuous_large_volume_does_not_require_daily_increase(self):
        bars = sample_bars()
        bars[-2] = replace(bars[-2], volume=170_000)
        bars[-1] = replace(bars[-1], volume=150_000)
        self.assertTrue(detect_leader_patterns(bars, "000001", as_of=AS_OF)["continuous_volume"]["confirmed"])

    def test_one_close_below_ma10_is_a_watch_not_mechanical_exit(self):
        bars = sample_bars()
        bars[-1] = replace(bars[-1], close=13.83, low=13.81)
        result = detect_leader_patterns(bars, "000001", as_of=AS_OF, sector_up_ratio=0.7)
        self.assertEqual(result["ma10_break"]["level"], "watch")

    def test_two_completed_closes_below_ma10_confirm_the_break(self):
        bars = sample_bars()
        bars[-2] = replace(bars[-2], close=13.6, low=13.58)
        bars[-1] = replace(bars[-1], close=13.5, low=13.48)
        result = detect_leader_patterns(bars, "000001", as_of=AS_OF)
        self.assertEqual(result["ma10_break"]["level"], "confirmed")
        self.assertIsNone(result["ma10_break"]["sector_weak"])

    def test_ma10_pullback_requires_prior_two_board_history(self):
        bars = sample_bars()
        bars[-1] = replace(bars[-1], low=13.82)
        result = detect_leader_patterns(bars, "000001", as_of=AS_OF)
        self.assertFalse(result["ma10_pullback"]["confirmed"])

    def test_two_board_leader_can_reclaim_a_rising_ma10(self):
        bars = sample_bars()
        previous = bars[-14].close
        for offset, gain in [(13, 1.10), (12, 1.21)]:
            close = previous*gain
            bars[-offset] = replace(bars[-offset], open=close/1.10, close=close,
                                   high=close*1.002, low=close/1.10*0.998, volume=200_000)
        for index in range(149, 160):
            close = previous*1.21*1.004**(index-148)
            bars[index] = replace(bars[index], open=close*0.997, close=close,
                                  high=close*1.003, low=close*0.993)
        ma10 = sum(bar.close for bar in bars[-10:])/10
        bars[-1] = replace(bars[-1], low=ma10*0.999)
        result = detect_leader_patterns(bars, "000001", as_of=AS_OF)
        self.assertTrue(result["ma10_pullback"]["confirmed"])
        self.assertEqual(result["ma10_pullback"]["max_streak_20"], 2)

    def test_panic_drop_without_close_reclaim_is_not_washout(self):
        bars = dual_bars()
        previous = bars[-2].close
        bars[-1] = replace(bars[-1], open=previous, high=previous*1.01,
                           low=previous*0.90, close=previous*0.91, volume=500_000)
        self.assertFalse(detect_leader_patterns(bars, "000001", as_of=AS_OF)["violent_washout"]["confirmed"])

    def test_missing_history_and_invalid_ohlc_remain_unknown(self):
        self.assertFalse(detect_leader_patterns(sample_bars()[-40:], "000001", as_of=AS_OF)["complete"])
        bars = sample_bars()
        bars[-1] = replace(bars[-1], high=1)
        result = detect_leader_patterns(bars, "000001", as_of=AS_OF)
        self.assertFalse(result["complete"])
        self.assertEqual(result["ma10_break"]["level"], "unable_to_confirm")


if __name__ == "__main__":
    unittest.main()
