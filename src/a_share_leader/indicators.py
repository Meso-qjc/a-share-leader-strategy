from __future__ import annotations

from .models import Bar


def rolling_sma(values: list[float], window: int) -> list[float | None]:
    if window <= 0:
        raise ValueError("window must be positive")
    output: list[float | None] = []
    running_sum = 0.0
    for index, value in enumerate(values):
        running_sum += value
        if index >= window:
            running_sum -= values[index - window]
        if index + 1 >= window:
            output.append(running_sum / window)
        else:
            output.append(None)
    return output


def true_ranges(bars: list[Bar]) -> list[float]:
    ranges: list[float] = []
    previous_close: float | None = None
    for bar in bars:
        if previous_close is None:
            ranges.append(bar.high - bar.low)
        else:
            ranges.append(
                max(
                    bar.high - bar.low,
                    abs(bar.high - previous_close),
                    abs(bar.low - previous_close),
                )
            )
        previous_close = bar.close
    return ranges


def atr_series(bars: list[Bar], period: int = 14) -> list[float | None]:
    ranges = true_ranges(bars)
    return rolling_sma(ranges, period)
