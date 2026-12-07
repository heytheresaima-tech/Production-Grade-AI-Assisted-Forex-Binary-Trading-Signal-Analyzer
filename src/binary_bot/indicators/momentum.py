"""Trend and momentum indicators (Wilder-compatible implementations)."""

from __future__ import annotations

import numpy as np

__all__ = [
    "adx",
    "directional_movement",
    "ema",
    "momentum_acceleration",
    "rate_of_change",
    "rsi",
    "sma",
]


def _as_float(values: np.ndarray | list[float]) -> np.ndarray:
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 1:
        raise ValueError("expected a one-dimensional array")
    return array


def sma(values: np.ndarray, period: int) -> np.ndarray:
    """Simple moving average; ``NaN`` before the first full window."""
    array = _as_float(values)
    if period <= 0:
        raise ValueError("period must be positive")
    result = np.full(array.shape, np.nan, dtype=np.float64)
    if len(array) < period:
        return result
    cumulative = np.cumsum(np.insert(array, 0, 0.0))
    result[period - 1 :] = (cumulative[period:] - cumulative[:-period]) / period
    return result


def ema(values: np.ndarray, period: int) -> np.ndarray:
    """Exponential moving average seeded with the SMA of the first window."""
    array = _as_float(values)
    if period <= 0:
        raise ValueError("period must be positive")
    result = np.full(array.shape, np.nan, dtype=np.float64)
    if len(array) < period:
        return result
    alpha = 2.0 / (period + 1.0)
    seed = float(np.mean(array[:period]))
    result[period - 1] = seed
    for index in range(period, len(array)):
        result[index] = alpha * array[index] + (1.0 - alpha) * result[index - 1]
    return result


def rsi(close: np.ndarray, period: int = 14) -> np.ndarray:
    """Wilder's Relative Strength Index."""
    prices = _as_float(close)
    if period <= 0:
        raise ValueError("period must be positive")
    result = np.full(prices.shape, np.nan, dtype=np.float64)
    if len(prices) <= period:
        return result
    deltas = np.diff(prices)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)
    avg_gain = float(np.mean(gains[:period]))
    avg_loss = float(np.mean(losses[:period]))
    for index in range(period, len(prices)):
        if index > period:
            gain = gains[index - 1]
            loss = losses[index - 1]
            avg_gain = (avg_gain * (period - 1) + gain) / period
            avg_loss = (avg_loss * (period - 1) + loss) / period
        if avg_loss == 0.0:
            result[index] = 100.0 if avg_gain > 0 else 50.0
        else:
            rs = avg_gain / avg_loss
            result[index] = 100.0 - (100.0 / (1.0 + rs))
    return result


def rate_of_change(values: np.ndarray, period: int) -> np.ndarray:
    """Percentage rate of change over ``period`` bars."""
    array = _as_float(values)
    if period <= 0:
        raise ValueError("period must be positive")
    result = np.full(array.shape, np.nan, dtype=np.float64)
    if len(array) <= period:
        return result
    previous = array[:-period]
    current = array[period:]
    with np.errstate(divide="ignore", invalid="ignore"):
        result[period:] = np.where(previous != 0, (current - previous) / previous * 100.0, np.nan)
    return result


def momentum_acceleration(values: np.ndarray, period: int = 5) -> np.ndarray:
    """Change in rate of change (second difference, normalised)."""
    roc = rate_of_change(values, period)
    acceleration = np.full(roc.shape, np.nan, dtype=np.float64)
    if len(roc) > period:
        acceleration[period:] = roc[period:] - roc[:-period]
    return acceleration


def directional_movement(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    period: int = 14,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Wilder's +DI, -DI and DX arrays."""
    high_array = _as_float(high)
    low_array = _as_float(low)
    close_array = _as_float(close)
    length = len(high_array)
    if not (len(low_array) == len(close_array) == length):
        raise ValueError("high, low and close must have the same length")
    if period <= 0:
        raise ValueError("period must be positive")

    plus_di = np.full(length, np.nan)
    minus_di = np.full(length, np.nan)
    dx = np.full(length, np.nan)
    if length <= period:
        return plus_di, minus_di, dx

    up_move = np.diff(high_array)
    down_move = -np.diff(low_array)
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)

    previous_close = close_array[:-1]
    true_range = np.maximum.reduce(
        [
            high_array[1:] - low_array[1:],
            np.abs(high_array[1:] - previous_close),
            np.abs(low_array[1:] - previous_close),
        ]
    )

    smoothed_tr = float(np.sum(true_range[:period]))
    smoothed_plus = float(np.sum(plus_dm[:period]))
    smoothed_minus = float(np.sum(minus_dm[:period]))

    def record(index: int) -> None:
        if smoothed_tr <= 0:
            return
        pdi = 100.0 * smoothed_plus / smoothed_tr
        mdi = 100.0 * smoothed_minus / smoothed_tr
        plus_di[index] = pdi
        minus_di[index] = mdi
        denominator = pdi + mdi
        dx[index] = 100.0 * abs(pdi - mdi) / denominator if denominator > 0 else 0.0

    record(period)
    for step in range(period + 1, length):
        position = step - 1
        smoothed_tr = smoothed_tr - smoothed_tr / period + true_range[position - 1]
        smoothed_plus = smoothed_plus - smoothed_plus / period + plus_dm[position - 1]
        smoothed_minus = smoothed_minus - smoothed_minus / period + minus_dm[position - 1]
        record(step)
    return plus_di, minus_di, dx


def adx(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14) -> np.ndarray:
    """Wilder's Average Directional Index."""
    _, _, dx = directional_movement(high, low, close, period)
    length = len(dx)
    result = np.full(length, np.nan)
    finite = ~np.isnan(dx)
    if finite.sum() < period:
        return result
    start = int(np.argmax(finite))
    seed_slice = dx[start : start + period]
    if len(seed_slice) < period or np.isnan(seed_slice).any():
        return result
    value = float(np.mean(seed_slice))
    result[start + period - 1] = value
    for index in range(start + period, length):
        if np.isnan(dx[index]):
            continue
        value = (value * (period - 1) + dx[index]) / period
        result[index] = value
    return result
