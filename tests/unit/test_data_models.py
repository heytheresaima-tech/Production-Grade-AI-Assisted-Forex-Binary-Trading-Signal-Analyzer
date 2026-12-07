"""BarSeries invariants and conversion behaviour."""

from __future__ import annotations

from datetime import UTC, timedelta

import numpy as np
import pandas as pd
import pytest
from tests.conftest import BASE_TIME, build_series

from binary_bot.data.models import BarSeries


def test_bar_series_rejects_unsorted_times() -> None:
    start = int(BASE_TIME.timestamp())
    times = np.array([start, start + 60, start + 30], dtype=np.int64)
    with pytest.raises(ValueError):
        BarSeries(
            symbol="EURUSD",
            time_utc=times,
            open=np.ones(3),
            high=np.ones(3),
            low=np.ones(3),
            close=np.ones(3),
            tick_volume=np.ones(3),
            spread_points=np.ones(3),
        )


def test_bar_series_rejects_mismatched_columns() -> None:
    series = build_series(bars=10)
    with pytest.raises(ValueError):
        BarSeries(
            symbol=series.symbol,
            time_utc=series.time_utc,
            open=series.open[:-1],
            high=series.high,
            low=series.low,
            close=series.close,
            tick_volume=series.tick_volume,
            spread_points=series.spread_points,
        )


def test_slice_and_tail_semantics() -> None:
    series = build_series(bars=50)
    assert len(series.tail(10)) == 10
    assert len(series.tail(500)) == 50
    assert len(series.tail(0)) == 0
    window = series.slice(10, 20)
    assert len(window) == 10
    np.testing.assert_array_equal(window.close, series.close[10:20])


def test_upto_excludes_the_forming_candle() -> None:
    series = build_series(bars=30)
    cutoff = int(series.time_utc[20])
    completed = series.upto(cutoff, inclusive=False)
    assert len(completed) == 20
    assert int(completed.time_utc[-1]) == int(series.time_utc[19])
    inclusive = series.upto(cutoff, inclusive=True)
    assert len(inclusive) == 21


def test_from_dataframe_handles_utc_and_deduplicates() -> None:
    series = build_series(bars=20)
    frame = pd.DataFrame(
        {
            "time": pd.to_datetime(series.time_utc, unit="s", utc=True),
            "open": series.open,
            "high": series.high,
            "low": series.low,
            "close": series.close,
            "tick_volume": series.tick_volume,
            "spread": series.spread_points,
        }
    )
    duplicated = pd.concat([frame, frame.iloc[[5]].assign(close=99.0)])
    duplicated = duplicated.sample(frac=1.0, random_state=3)
    duplicated = duplicated.set_index("time")
    rebuilt = BarSeries.from_dataframe("EURUSD", duplicated)
    assert len(rebuilt) == 20
    np.testing.assert_array_equal(rebuilt.time_utc, series.time_utc)
    assert rebuilt.close[5] == pytest.approx(99.0)


def test_from_dataframe_returns_empty_for_empty_frame() -> None:
    rebuilt = BarSeries.from_dataframe("EURUSD", pd.DataFrame())
    assert rebuilt.is_empty


def test_from_dataframe_requires_datetime_index() -> None:
    frame = pd.DataFrame({"open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0]})
    with pytest.raises(ValueError):
        BarSeries.from_dataframe("EURUSD", frame)


def test_frame_round_trip_preserves_values() -> None:
    series = build_series(bars=40)
    frame = pd.DataFrame(
        {
            "open": series.open,
            "high": series.high,
            "low": series.low,
            "close": series.close,
            "tick_volume": series.tick_volume,
            "spread_points": series.spread_points,
        },
        index=pd.to_datetime(series.time_utc, unit="s", utc=True),
    )
    rebuilt = BarSeries.from_dataframe(series.symbol, frame)
    np.testing.assert_allclose(rebuilt.close, series.close)
    np.testing.assert_array_equal(rebuilt.time_utc, series.time_utc)


def test_slice_bounds_are_clamped() -> None:
    series = build_series(bars=10)
    assert len(series.slice(-5, 100)) == 10
    assert len(series.slice(20, 30)) == 0


def test_time_helpers_are_utc() -> None:
    series = build_series(bars=5, start=BASE_TIME)
    assert series.first_time_utc.tzinfo == UTC
    assert series.last_time_utc == BASE_TIME + timedelta(minutes=4)
