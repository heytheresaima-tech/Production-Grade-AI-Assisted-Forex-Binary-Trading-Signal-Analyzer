"""Indicator correctness, warm-up semantics and numerical equivalence."""

from __future__ import annotations

import math

import numpy as np
import pytest

from binary_bot.indicators import momentum, statistics, volatility


def test_ema_matches_seeded_recursive_definition() -> None:
    values = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
    period = 3
    result = momentum.ema(values, period)
    alpha = 2.0 / (period + 1)
    state = float(np.mean(values[:period]))
    expected = [state]
    for value in values[period:]:
        state = alpha * value + (1 - alpha) * state
        expected.append(state)
    assert np.isnan(result[: period - 1]).all()
    np.testing.assert_allclose(result[period - 1 :], expected, rtol=0, atol=1e-12)


def test_ema_warmup_is_nan_only() -> None:
    result = momentum.ema(np.arange(1.0, 31.0), 10)
    assert np.isnan(result[:9]).all()
    assert np.all(np.isfinite(result[9:]))


def test_rsi_saturates_on_monotonic_series() -> None:
    rising = momentum.rsi(np.arange(1.0, 60.0), 14)
    falling = momentum.rsi(np.arange(60.0, 1.0, -1.0), 14)
    assert rising[-1] == pytest.approx(100.0)
    assert falling[-1] == pytest.approx(0.0)


def test_rsi_is_bounded() -> None:
    rng = np.random.default_rng(4)
    prices = 1.1 + np.cumsum(rng.normal(0, 0.0003, 400))
    values = momentum.rsi(prices, 14)
    finite = values[np.isfinite(values)]
    assert finite.min() >= 0.0 and finite.max() <= 100.0


def test_atr_matches_wilder_recursion() -> None:
    high = np.array([10.0, 11.0, 12.0, 11.5, 12.5, 13.0])
    low = np.array([9.0, 9.5, 11.0, 10.5, 11.0, 12.0])
    close = np.array([9.5, 10.8, 11.6, 11.0, 12.2, 12.8])
    ranges = volatility.true_range(high, low, close)
    period = 3
    result = volatility.atr(high, low, close, period)
    expected = [float(np.mean(ranges[:period]))]
    for index in range(period, len(ranges)):
        expected.append((expected[-1] * (period - 1) + ranges[index]) / period)
    np.testing.assert_allclose(result[period - 1 :], expected, atol=1e-12)


def test_bollinger_matches_window_statistics() -> None:
    rng = np.random.default_rng(9)
    prices = 1.1 + np.cumsum(rng.normal(0, 0.0002, 300))
    middle, upper, lower, width = volatility.bollinger_bands(prices, 20, 2.0)
    for index in (19, 20, 150, 299):
        window = prices[index - 19 : index + 1]
        mean, std = window.mean(), window.std()
        assert middle[index] == pytest.approx(mean, abs=1e-12)
        assert upper[index] == pytest.approx(mean + 2 * std, abs=1e-12)
        assert lower[index] == pytest.approx(mean - 2 * std, abs=1e-12)
        assert width[index] == pytest.approx(4 * std / mean, rel=1e-12)


def test_rolling_helpers_match_naive_reference() -> None:
    rng = np.random.default_rng(12)
    values = rng.normal(0, 0.001, 400)
    z = statistics.zscore(values, 40)
    window = values[300 - 39 : 301]
    assert z[300] == pytest.approx((values[300] - window.mean()) / window.std(), abs=1e-12)
    autocorr = statistics.rolling_autocorrelation(values, lag=2, window=90)
    block = values[250 - 89 : 251]
    left, right = block[:-2], block[2:]
    left_c = left - left.mean()
    right_c = right - right.mean()
    expected = (left_c * right_c).sum() / math.sqrt((left_c**2).sum() * (right_c**2).sum())
    assert autocorr[250] == pytest.approx(expected, abs=1e-12)


def test_warmup_regions_are_nan() -> None:
    rng = np.random.default_rng(2)
    prices = 1.1 + np.cumsum(rng.normal(0, 0.0002, 100))
    assert np.isnan(statistics.zscore(prices, 50)[:49]).all()
    assert np.isnan(statistics.rolling_autocorrelation(prices, lag=1, window=60)[:59]).all()
    assert np.isnan(volatility.realized_volatility(prices, 20)[:20]).all()
    assert np.isnan(volatility.bollinger_bands(prices, 20)[0][:19]).all()


def test_indicators_do_not_mutate_inputs() -> None:
    rng = np.random.default_rng(3)
    prices = 1.1 + np.cumsum(rng.normal(0, 0.0002, 200))
    high = prices + 0.0002
    low = prices - 0.0002
    copies = (prices.copy(), high.copy(), low.copy())
    momentum.ema(prices, 9)
    momentum.rsi(prices, 14)
    momentum.adx(high, low, prices, 14)
    volatility.atr(high, low, prices, 14)
    volatility.bollinger_bands(prices, 20)
    momentum.rate_of_change(prices, 5)
    for original, copy in zip((prices, high, low), copies, strict=True):
        np.testing.assert_array_equal(original, copy)


def test_adx_is_bounded_and_defined_after_warmup() -> None:
    rng = np.random.default_rng(6)
    prices = 1.1 + np.cumsum(rng.normal(0, 0.0003, 500))
    high = prices + 0.00025
    low = prices - 0.00025
    values = momentum.adx(high, low, prices, 14)
    finite = values[np.isfinite(values)]
    assert finite.size > 0
    assert finite.min() >= 0.0 and finite.max() <= 100.0


def test_rate_of_change_matches_formula() -> None:
    prices = np.array([100.0, 101.0, 102.0, 103.0, 104.0, 105.0])
    roc = momentum.rate_of_change(prices, 2)
    assert roc[4] == pytest.approx((104.0 - 102.0) / 102.0 * 100.0)


def test_wilson_interval_properties() -> None:
    low, high = statistics.wilson_interval(50, 100)
    assert 0.0 < low < 0.5 < high < 1.0
    assert statistics.wilson_interval(0, 0) == (0.0, 1.0)
    narrow = statistics.wilson_interval(500, 1000)
    assert (narrow[1] - narrow[0]) < (high - low)


def test_true_range_first_bar_is_high_low() -> None:
    ranges = volatility.true_range(np.array([2.0, 3.0]), np.array([1.0, 1.5]), np.array([1.5, 2.5]))
    assert ranges[0] == pytest.approx(1.0)
    assert ranges[1] == pytest.approx(1.5)
