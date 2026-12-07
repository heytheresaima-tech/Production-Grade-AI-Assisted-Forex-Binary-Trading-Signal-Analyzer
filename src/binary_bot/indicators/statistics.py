"""Statistical utilities.

No SciPy: Wilson intervals, bootstrap percentile intervals and a calibrated
normal quantile are implemented here and unit-tested against known values.
"""

from __future__ import annotations

import math

import numpy as np

__all__ = [
    "bootstrap_confidence_interval",
    "normal_quantile",
    "rolling_autocorrelation",
    "wilson_interval",
    "zscore",
]


def wilson_interval(successes: int, trials: int, confidence: float = 0.95) -> tuple[float, float]:
    """Wilson score interval for a binomial proportion."""
    if trials <= 0:
        return (0.0, 1.0)
    if successes < 0 or successes > trials:
        raise ValueError("successes must be within [0, trials]")
    z = normal_quantile(1.0 - (1.0 - confidence) / 2.0)
    proportion = successes / trials
    denominator = 1.0 + z * z / trials
    centre = (proportion + z * z / (2.0 * trials)) / denominator
    margin = (
        z
        * math.sqrt(proportion * (1.0 - proportion) / trials + z * z / (4.0 * trials * trials))
        / denominator
    )
    return (max(0.0, centre - margin), min(1.0, centre + margin))


def normal_quantile(probability: float) -> float:
    """Inverse standard normal CDF (Acklam's rational approximation).

    Relative error < 1.15e-9 across the unit interval.
    """
    if not 0.0 < probability < 1.0:
        raise ValueError("probability must be in (0, 1)")
    a = [
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    ]
    b = [
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    ]
    c = [
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    ]
    d = [
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    ]
    low = 0.02425
    high = 1.0 - low
    if probability < low:
        q = math.sqrt(-2.0 * math.log(probability))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    if probability > high:
        q = math.sqrt(-2.0 * math.log(1.0 - probability))
        return -(
            (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5])
            / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
        )
    q = probability - 0.5
    r = q * q
    return (
        (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5])
        * q
        / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)
    )


def bootstrap_confidence_interval(
    values: np.ndarray,
    *,
    iterations: int = 2000,
    confidence: float = 0.95,
    seed: int = 20260101,
) -> tuple[float, float]:
    """Percentile bootstrap interval for the mean of ``values``."""
    sample = np.asarray(values, dtype=np.float64)
    sample = sample[~np.isnan(sample)]
    if sample.size == 0:
        return (float("nan"), float("nan"))
    if sample.size == 1:
        value = float(sample[0])
        return (value, value)
    if iterations <= 0:
        raise ValueError("iterations must be positive")
    generator = np.random.default_rng(seed)
    means = np.empty(iterations, dtype=np.float64)
    for index in range(iterations):
        draws = generator.integers(0, sample.size, sample.size)
        means[index] = float(np.mean(sample[draws]))
    alpha = (1.0 - confidence) / 2.0
    lower = float(np.quantile(means, alpha))
    upper = float(np.quantile(means, 1.0 - alpha))
    return (lower, upper)


def zscore(values: np.ndarray, period: int) -> np.ndarray:
    """Rolling z-score of ``values`` against its own trailing window."""
    array = np.asarray(values, dtype=np.float64)
    if period <= 1:
        raise ValueError("period must be at least 2")
    if len(array) < period:
        return np.full(len(array), np.nan)
    result = np.full(len(array), np.nan)
    windows = np.lib.stride_tricks.sliding_window_view(array, period)
    means = windows.mean(axis=1)
    stds = windows.std(axis=1)
    current = array[period - 1 :]
    valid = ~np.isnan(means) & ~np.isnan(current)
    safe_std = np.where(stds > 0, stds, np.nan)
    values = np.where(stds > 0, (current - means) / safe_std, 0.0)
    filled = np.where(valid, values, np.nan)
    result[period - 1 :] = filled
    return result


def rolling_autocorrelation(returns: np.ndarray, *, lag: int = 1, window: int = 120) -> np.ndarray:
    """Rolling autocorrelation of returns at ``lag``."""
    array = np.asarray(returns, dtype=np.float64)
    if lag <= 0:
        raise ValueError("lag must be positive")
    if window <= lag + 2:
        raise ValueError("window must exceed lag + 2")
    if len(array) < window:
        return np.full(len(array), np.nan)
    result = np.full(len(array), np.nan)
    blocks = np.lib.stride_tricks.sliding_window_view(array, window)
    valid = ~np.isnan(blocks).any(axis=1)
    left = blocks[:, :-lag]
    right = blocks[:, lag:]
    left_centered = left - left.mean(axis=1, keepdims=True)
    right_centered = right - right.mean(axis=1, keepdims=True)
    numerator = np.sum(left_centered * right_centered, axis=1)
    denominators = np.sqrt(np.sum(left_centered**2, axis=1) * np.sum(right_centered**2, axis=1))
    with np.errstate(divide="ignore", invalid="ignore"):
        correlations = np.where(denominators > 0, numerator / denominators, np.nan)
    result[window - 1 :] = np.where(valid, correlations, np.nan)
    return result
