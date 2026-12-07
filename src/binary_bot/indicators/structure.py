"""Market-structure primitives: swings, candle anatomy, trend efficiency.

**Confirmation lag is explicit.** A swing high at bar ``i`` can only be known
after ``lookback`` further bars have closed, so :class:`Swing` carries
``confirmed_index = index + lookback``. Strategies must only use swings with
``confirmed_index <= decision_index`` — this is the main defence against
look-ahead bias in structure analysis.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

__all__ = [
    "CandleFeatures",
    "Swing",
    "candle_features",
    "detect_swings",
    "efficiency_ratio",
    "linear_regression_slope",
    "swing_levels",
]


@dataclass(frozen=True, slots=True)
class Swing:
    """A confirmed swing point."""

    index: int
    price: float
    kind: str  # "high" | "low"
    confirmed_index: int

    @property
    def is_high(self) -> bool:
        return self.kind == "high"


@dataclass(frozen=True, slots=True)
class CandleFeatures:
    """Normalised candle anatomy arrays."""

    body: np.ndarray
    body_ratio: np.ndarray
    upper_wick: np.ndarray
    lower_wick: np.ndarray
    bullish: np.ndarray
    range: np.ndarray


def _as_float(values: np.ndarray) -> np.ndarray:
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 1:
        raise ValueError("expected a one-dimensional array")
    return array


def detect_swings(
    high: np.ndarray,
    low: np.ndarray,
    lookback: int = 3,
    *,
    max_swings: int = 200,
) -> tuple[list[Swing], list[Swing]]:
    """Return ``(swing_highs, swing_lows)`` ordered by index.

    A bar is a swing high when its high is the maximum of the
    ``2*lookback+1`` window and strictly greater than the bar ``lookback``
    positions to its right (ties are resolved to the first bar, avoiding
    duplicated plateaus).
    """
    highs = _as_float(high)
    lows = _as_float(low)
    if lookback <= 0:
        raise ValueError("lookback must be positive")
    if len(highs) != len(lows):
        raise ValueError("high and low must have the same length")
    swing_highs: list[Swing] = []
    swing_lows: list[Swing] = []
    if len(highs) < 2 * lookback + 1:
        return swing_highs, swing_lows

    for index in range(lookback, len(highs) - lookback):
        window_high = highs[index - lookback : index + lookback + 1]
        if highs[index] == np.max(window_high) and np.all(
            highs[index] > highs[index + 1 : index + lookback + 1]
        ):
            swing_highs.append(
                Swing(
                    index=index,
                    price=float(highs[index]),
                    kind="high",
                    confirmed_index=index + lookback,
                )
            )
        window_low = lows[index - lookback : index + lookback + 1]
        if lows[index] == np.min(window_low) and np.all(lows[index] < lows[index + 1 : index + lookback + 1]):
            swing_lows.append(
                Swing(
                    index=index,
                    price=float(lows[index]),
                    kind="low",
                    confirmed_index=index + lookback,
                )
            )
    return swing_highs[-max_swings:], swing_lows[-max_swings:]


def swing_levels(swings: list[Swing], *, decimals: int = 6) -> list[float]:
    """Unique swing prices (rounded) in chronological order."""
    seen: dict[float, None] = {}
    for swing in swings:
        seen.setdefault(round(swing.price, decimals), None)
    return list(seen)


def candle_features(
    open_prices: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
) -> CandleFeatures:
    """Body/wick anatomy, normalised by candle range (zero range → 0)."""
    opens = _as_float(open_prices)
    highs = _as_float(high)
    lows = _as_float(low)
    closes = _as_float(close)
    if not (len(opens) == len(highs) == len(lows) == len(closes)):
        raise ValueError("OHLC arrays must have the same length")
    body = closes - opens
    candle_range = highs - lows
    safe_range = np.where(candle_range > 0, candle_range, np.nan)
    body_ratio = np.where(candle_range > 0, np.abs(body) / safe_range, 0.0)
    upper_wick = np.where(candle_range > 0, (highs - np.maximum(opens, closes)) / safe_range, 0.0)
    lower_wick = np.where(candle_range > 0, (np.minimum(opens, closes) - lows) / safe_range, 0.0)
    return CandleFeatures(
        body=body,
        body_ratio=np.nan_to_num(body_ratio, nan=0.0),
        upper_wick=np.nan_to_num(upper_wick, nan=0.0),
        lower_wick=np.nan_to_num(lower_wick, nan=0.0),
        bullish=body > 0,
        range=candle_range,
    )


def efficiency_ratio(close: np.ndarray, period: int = 10) -> np.ndarray:
    """Kaufman efficiency ratio: net move / path length (0..1)."""
    prices = _as_float(close)
    if period <= 0:
        raise ValueError("period must be positive")
    result = np.full(len(prices), np.nan)
    if len(prices) <= period:
        return result
    for index in range(period, len(prices)):
        net = abs(prices[index] - prices[index - period])
        path = float(np.sum(np.abs(np.diff(prices[index - period : index + 1]))))
        if path > 0:
            result[index] = net / path
    return result


def linear_regression_slope(values: np.ndarray, period: int = 20) -> np.ndarray:
    """Rolling least-squares slope per bar, normalised by mean level."""
    array = _as_float(values)
    if period < 2:
        raise ValueError("period must be at least 2")
    result = np.full(len(array), np.nan)
    if len(array) < period:
        return result
    x = np.arange(period, dtype=np.float64)
    x_centered = x - x.mean()
    denominator = float(np.sum(x_centered**2))
    for index in range(period - 1, len(array)):
        window = array[index - period + 1 : index + 1]
        if np.isnan(window).any():
            continue
        slope = float(np.sum(x_centered * (window - window.mean())) / denominator)
        mean_level = float(np.mean(window))
        result[index] = slope / mean_level if mean_level else np.nan
    return result
