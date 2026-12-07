"""Volatility and market-regime indicators."""

from __future__ import annotations

import numpy as np

__all__ = [
    "atr",
    "bollinger_bands",
    "realized_volatility",
    "true_range",
    "volatility_regime",
]


def _as_float(values: np.ndarray) -> np.ndarray:
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 1:
        raise ValueError("expected a one-dimensional array")
    return array


def true_range(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    """Wilder's true range, first element defined as ``high - low``."""
    high_array = _as_float(high)
    low_array = _as_float(low)
    close_array = _as_float(close)
    if not (len(high_array) == len(low_array) == len(close_array)):
        raise ValueError("high, low and close must have the same length")
    if len(high_array) == 0:
        return np.array([], dtype=np.float64)
    previous_close = np.concatenate(([close_array[0]], close_array[:-1]))
    ranges = np.vstack(
        [
            high_array - low_array,
            np.abs(high_array - previous_close),
            np.abs(low_array - previous_close),
        ]
    )
    return ranges.max(axis=0)


def atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14) -> np.ndarray:
    """Average True Range using Wilder smoothing."""
    ranges = true_range(high, low, close)
    length = len(ranges)
    result = np.full(length, np.nan, dtype=np.float64)
    if period <= 0:
        raise ValueError("period must be positive")
    if length < period:
        return result
    value = float(np.mean(ranges[:period]))
    result[period - 1] = value
    for index in range(period, length):
        value = (value * (period - 1) + ranges[index]) / period
        result[index] = value
    return result


def bollinger_bands(
    close: np.ndarray,
    period: int = 20,
    num_std: float = 2.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return ``(middle, upper, lower, width)``.

    ``width`` is ``(upper - lower) / middle`` so it is comparable across pairs.
    """
    prices = _as_float(close)
    if period <= 0:
        raise ValueError("period must be positive")
    length = len(prices)
    middle = np.full(length, np.nan)
    upper = np.full(length, np.nan)
    lower = np.full(length, np.nan)
    width = np.full(length, np.nan)
    if length < period:
        return middle, upper, lower, width
    windows = np.lib.stride_tricks.sliding_window_view(prices, period)
    means = windows.mean(axis=1)
    stds = windows.std(axis=1)
    middle[period - 1 :] = means
    upper[period - 1 :] = means + num_std * stds
    lower[period - 1 :] = means - num_std * stds
    non_zero = means != 0
    offsets = np.zeros_like(means)
    offsets[non_zero] = (2.0 * num_std * stds[non_zero]) / means[non_zero]
    width[period - 1 :] = offsets
    return middle, upper, lower, width


def realized_volatility(close: np.ndarray, period: int = 20) -> np.ndarray:
    """Per-bar standard deviation of log returns over ``period`` bars."""
    prices = _as_float(close)
    if period <= 1:
        raise ValueError("period must be at least 2")
    result = np.full(len(prices), np.nan)
    if len(prices) < period + 1:
        return result
    with np.errstate(divide="ignore", invalid="ignore"):
        log_returns = np.diff(np.log(prices))
    windows = np.lib.stride_tricks.sliding_window_view(log_returns, period)
    valid = ~np.isnan(windows).any(axis=1)
    stds = np.full(len(windows), np.nan, dtype=np.float64)
    if valid.any():
        stds[valid] = windows[valid].std(axis=1, ddof=1)
    result[period:] = stds
    return result


def volatility_regime(
    atr_values: np.ndarray,
    *,
    fast: int = 10,
    slow: int = 60,
) -> np.ndarray:
    """Ratio of short-term to long-term ATR (1.0 = normal).

    Values above ~1.3 indicate expansion, below ~0.75 contraction. The result is
    a diagnostic, not a threshold-bearing regime classifier; the strategy applies
    its own documented cut-offs.
    """
    atr_array = _as_float(atr_values)
    if fast <= 0 or slow <= fast:
        raise ValueError("require 0 < fast < slow")
    result = np.full(len(atr_array), np.nan)
    if len(atr_array) < slow:
        return result
    short_windows = np.lib.stride_tricks.sliding_window_view(atr_array, fast)
    long_windows = np.lib.stride_tricks.sliding_window_view(atr_array, slow)
    offset = slow - fast
    short_means = short_windows.mean(axis=1)[offset:]
    long_means = long_windows.mean(axis=1)
    valid = ~np.isnan(short_means) & ~np.isnan(long_means)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratios = np.where(valid & (long_means > 0), short_means / long_means, np.nan)
    result[slow - 1 :] = ratios
    return result
