"""Outcome resolution against the reference feed."""

from __future__ import annotations

import dataclasses
from datetime import timedelta

import pytest
from tests.conftest import BASE_TIME, build_series
from tests.unit.test_storage import publish

from binary_bot.data.models import BarSeries
from binary_bot.research.outcomes import OutcomeResolver


def series_with_boundary_close(close: float, *, boundary_minute: int = 0) -> BarSeries:
    base = build_series(bars=10, start=BASE_TIME)
    close_array = base.close.copy()
    close_array[boundary_minute] = close
    return BarSeries(
        symbol=base.symbol,
        time_utc=base.time_utc,
        open=base.open,
        high=base.high,
        low=base.low,
        close=close_array,
        tick_volume=base.tick_volume,
        spread_points=base.spread_points,
    )


def test_call_wins_when_candle_closes_above_entry(repository) -> None:
    signal = publish(repository).signal  # entry price is the mid quote, CALL
    close = signal.entry_price + 0.0005
    bars = series_with_boundary_close(close)
    result = OutcomeResolver(repository).resolve(signal, bars)
    assert result is not None
    assert result.outcome == "win"
    assert result.price_move == pytest.approx(close - signal.entry_price)


def test_call_loses_when_candle_closes_below_entry(repository) -> None:
    signal = publish(repository).signal
    bars = series_with_boundary_close(signal.entry_price - 0.0005)
    result = OutcomeResolver(repository).resolve(signal, bars)
    assert result.outcome == "loss"


def test_put_outcome_is_inverted(repository) -> None:
    signal = publish(repository, minutes=0).signal
    signal = dataclasses.replace(signal, direction=signal.direction.PUT)
    bars = series_with_boundary_close(signal.entry_price - 0.0005)
    result = OutcomeResolver(repository).resolve(signal, bars)
    assert result.outcome == "win"
    bars_up = series_with_boundary_close(signal.entry_price + 0.0005)
    assert OutcomeResolver(repository).resolve(signal, bars_up).outcome == "loss"


def test_missing_candle_is_unresolved(repository) -> None:
    signal = publish(repository).signal
    bars = build_series(bars=10, start=BASE_TIME + timedelta(hours=5))
    assert OutcomeResolver(repository).resolve(signal, bars) is None


def test_exact_equality_is_a_tie(repository) -> None:
    signal = publish(repository).signal
    bars = series_with_boundary_close(signal.entry_price)
    result = OutcomeResolver(repository).resolve(signal, bars)
    assert result.outcome == "tie"


def test_resolve_pending_updates_repository(repository) -> None:
    publish(repository)
    bars = series_with_boundary_close(1.1005)
    results = OutcomeResolver(repository).resolve_pending({"EURUSD": bars})
    assert len(results) == 1
    summary = repository.outcome_summary(data_mode="replay")
    assert summary["win"] == 1
    # A second pass must not double-count.
    assert OutcomeResolver(repository).resolve_pending({"EURUSD": bars}) == []
