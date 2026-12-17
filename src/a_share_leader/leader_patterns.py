from __future__ import annotations

import datetime as dt
import math
import statistics
from dataclasses import asdict, dataclass
from typing import Any

from .indicators import atr_series, rolling_sma
from .models import Bar


@dataclass(frozen=True)
class LeaderPatternConfig:
    min_history: int = 41
    lookback: int = 20
    recent_signal_sessions: int = 3
    strong_move_limit_fraction: float = 0.50
    strong_body_fraction: float = 0.55
    strong_close_location: float = 0.75
    strong_volume_ratio: float = 1.20
    dual_min_gap: int = 1
    dual_max_gap: int = 5
    pullback_volume_fraction: float = 0.75
    pullback_max_atr: float = 1.50
    breakout_buffer_pct: float = 0.10
    violent_range_atr: float = 1.50
    violent_volume_ratio: float = 1.50
    violent_close_location: float = 0.65
    ma10_touch_atr: float = 0.50
    ma10_break_buffer_pct: float = 0.50
    continuous_volume_sessions: int = 2


def _limit(code: str) -> float:
    return 20.0 if code.startswith(("30", "688")) else 10.0


def detect_leader_patterns(
    bars: list[Bar], code: str, *, as_of: dt.date,
    sector_up_ratio: float | None = None, config: LeaderPatternConfig | None = None,
) -> dict[str, Any]:
    """Completed-bar research shapes; never infer a trader's intent or execute an order."""
    settings = config or LeaderPatternConfig()
    completed = sorted((bar for bar in bars if bar.date < as_of), key=lambda bar: bar.date)
    result: dict[str, Any] = {
        "version": 2,
        "threshold_status": "可复现的研究参数",
        "config": asdict(settings), "complete": False, "matches": [],
        "dual_yang": {"confirmed": False}, "violent_washout": {"confirmed": False},
        "continuous_volume": {"confirmed": False}, "limit_new_high": {"confirmed": False},
        "ma10_pullback": {"confirmed": False}, "ma10_break": {"level": "unable_to_confirm"},
    }
    if len(completed) < settings.min_history or len({bar.date for bar in completed}) != len(completed):
        result["missing_reason"] = f"不足{settings.min_history}根已完成日线或存在重复日期"
        return result
    if any(not all(math.isfinite(value) for value in (bar.open, bar.high, bar.low, bar.close, bar.volume))
           or min(bar.open, bar.low, bar.close) <= 0 or bar.volume <= 0
           or bar.high < max(bar.open, bar.close) or bar.low > min(bar.open, bar.close)
           for bar in completed):
        result["missing_reason"] = "日线OHLC或成交量无效"
        return result
    result["complete"] = True
    result["as_of_date"] = completed[-1].date.isoformat()
    closes = [bar.close for bar in completed]
    ma10 = rolling_sma(closes, 10)
    atr14 = atr_series(completed, 14)
    limit = _limit(code)
    count = len(completed)
    start = max(21, count - settings.lookback)
    recent = max(start, count - settings.recent_signal_sessions)
    volume_ratios = [None] * count
    strong = [False] * count
    at_limit = [False] * count
    for i in range(20, count):
        bar = completed[i]
        previous_volume = statistics.mean(b.volume for b in completed[i-20:i])
        volume_ratios[i] = bar.volume / previous_volume if previous_volume > 0 else None
        move = (bar.close / completed[i-1].close - 1) * 100
        width = bar.high - bar.low
        at_limit[i] = move >= limit - 0.25
        strong[i] = (width > 0 and move >= limit * settings.strong_move_limit_fraction
                     and (bar.close - bar.open) / width >= settings.strong_body_fraction
                     and (bar.close - bar.low) / width >= settings.strong_close_location
                     and volume_ratios[i] is not None and volume_ratios[i] >= settings.strong_volume_ratio)

    for second in range(count - 1, recent - 1, -1):
        if not strong[second]:
            continue
        for gap in range(settings.dual_min_gap, settings.dual_max_gap + 1):
            first = second - gap - 1
            if first < start or not strong[first] or not atr14[first]:
                continue
            pause = completed[first+1:second]
            volume_mean = statistics.mean(bar.volume for bar in pause)
            anchor = completed[first]
            min_low = min(bar.low for bar in pause)
            shrink = volume_mean <= statistics.mean([anchor.volume, completed[second].volume]) * settings.pullback_volume_fraction
            held = min_low >= anchor.low and anchor.close - min_low <= atr14[first] * settings.pullback_max_atr
            broke_out = completed[second].close >= anchor.high * (1 + settings.breakout_buffer_pct / 100)
            still_valid = min(bar.low for bar in completed[second:]) >= min_low
            if shrink and held and broke_out and still_valid:
                result["dual_yang"] = {"confirmed": True, "first_date": anchor.date.isoformat(),
                    "second_date": completed[second].date.isoformat(), "gap_sessions": gap,
                    "pullback_low": min_low, "breakout_level": anchor.high,
                    "two_limit_up_subtype": at_limit[first] and at_limit[second],
                    "interpretation": "双强阳—缩量受控回调—再突破；两端均涨停另标严格二龙子型"}
                result["matches"].append("双阳开泰（双强阳研究版）")
                if at_limit[first] and at_limit[second]:
                    result["matches"].append("二龙戏珠（双涨停子型）")
                break
        if result["dual_yang"]["confirmed"]:
            break

    for shock in range(count - 2, max(start, count - 6) - 1, -1):
        bar = completed[shock]
        atr_before = atr14[shock-1]
        ma = ma10[shock]
        if not atr_before or not ma or not volume_ratios[shock]:
            continue
        width = bar.high - bar.low
        prior_return = (completed[shock-1].close / completed[shock-21].close - 1) * 100
        following = completed[shock+1:]
        reclaimed = (following[-1].close > bar.high * (1 + settings.breakout_buffer_pct / 100)
                     and min(b.low for b in following) > bar.low)
        if (prior_return > 0 and width >= settings.violent_range_atr * atr_before
            and volume_ratios[shock] >= settings.violent_volume_ratio
            and width > 0 and (bar.close-bar.low)/width >= settings.violent_close_location
            and bar.low <= ma + settings.ma10_touch_atr * atr_before and bar.close >= ma
            and reclaimed):
            result["violent_washout"] = {"confirmed": True, "shock_date": bar.date.isoformat(),
                "reclaim_date": following[-1].date.isoformat(), "support": bar.low,
                "range_atr": round(width/atr_before, 3), "volume_ratio": volume_ratios[shock],
                "interpretation": "放量大幅震荡后收复的价格代理，不证明主力洗盘"}
            result["matches"].append("暴力洗盘（震荡后收复代理）")
            break

    volume_window = volume_ratios[-settings.continuous_volume_sessions:]
    result["continuous_volume"] = {"confirmed": all(value is not None and value >= settings.strong_volume_ratio for value in volume_window),
        "sessions": settings.continuous_volume_sessions, "ratios": volume_window,
        "interpretation": "连续放大量不要求成交量逐日递增，也不单独证明吸筹"}
    if result["continuous_volume"]["confirmed"]:
        result["matches"].append("连续放大量")
    for i in range(count - 1, recent - 1, -1):
        previous_high = max(bar.high for bar in completed[i-20:i])
        if at_limit[i] and completed[i].close > previous_high * (1 + settings.breakout_buffer_pct/100):
            result["limit_new_high"] = {"confirmed": True, "date": completed[i].date.isoformat(),
                "previous_20_high": previous_high, "close": completed[i].close}
            result["matches"].append("涨停创新高")
            break
    if result["dual_yang"]["confirmed"] and result["limit_new_high"]["confirmed"]:
        result["matches"].append("双阳结构叠加涨停创新高")
    if result["dual_yang"]["confirmed"] and result["violent_washout"]["confirmed"]:
        result["matches"].append("双阳结构叠加震荡后收复")
    max_streak = run = 0
    for flag in at_limit[-settings.lookback:]:
        run = run + 1 if flag else 0
        max_streak = max(max_streak, run)
    latest = completed[-1]
    ma, atr = ma10[-1], atr14[-1]
    result["ma10"] = ma
    result["atr14"] = atr
    if ma and atr and ma10[-2]:
        touched = abs(latest.low - ma) <= settings.ma10_touch_atr * atr
        recovered = latest.close >= ma * (1 + settings.breakout_buffer_pct / 100)
        if max_streak >= 2 and touched and recovered and ma >= ma10[-2]:
            result["ma10_pullback"] = {"confirmed": True, "date": latest.date.isoformat(),
                "ma10": ma, "max_streak_20": max_streak, "low": latest.low,
                "interpretation": "至少两连板历史＋MA10附近回踩＋完成日线收复；仍需题材与助攻延续"}
            result["matches"].append("回踩十日线后收复")
        below = latest.close < ma
        two_closes = below and completed[-2].close < ma10[-2]
        buffered_break = latest.close < ma * (1 - settings.ma10_break_buffer_pct / 100)
        weak_sector = sector_up_ratio is not None and sector_up_ratio < 0.50
        level = "confirmed" if two_closes or (buffered_break and weak_sector) else "watch" if below else "none"
        result["ma10_break"] = {"level": level, "ma10": ma, "close": latest.close,
            "two_completed_closes_below": two_closes, "sector_weak": weak_sector if sector_up_ratio is not None else None,
            "action": "仅用于入场趋势，持仓退出使用 MA17"}
    return result
