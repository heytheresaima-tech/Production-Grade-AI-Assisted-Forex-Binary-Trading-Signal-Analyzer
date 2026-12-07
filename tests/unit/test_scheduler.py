"""Candle boundary detection and degradation rules."""

from __future__ import annotations

from datetime import timedelta

import pytest
from tests.conftest import BASE_TIME

from binary_bot.synchronization.candle_scheduler import CandleScheduler

EPOCH = int(BASE_TIME.timestamp())


def make_scheduler(*symbols: str) -> CandleScheduler:
    names = symbols or ("EURUSD", "GBPUSD")
    scheduler = CandleScheduler(names, max_missed_boundaries=2)
    scheduler.sync_baseline(dict.fromkeys(names, EPOCH))
    return scheduler


def test_all_symbols_aligned_confirm_boundary() -> None:
    scheduler = make_scheduler()
    event = scheduler.update(
        {"EURUSD": EPOCH + 60, "GBPUSD": EPOCH + 60}, observed_at=BASE_TIME + timedelta(seconds=60.4)
    )
    assert event is not None
    assert event.status == "confirmed"
    assert event.confirmed_symbols == ("EURUSD", "GBPUSD")
    assert event.latency_s == pytest.approx(0.4)
    assert event.boundary_epoch == EPOCH + 60


def test_no_event_without_advance() -> None:
    scheduler = make_scheduler()
    assert scheduler.update({"EURUSD": EPOCH, "GBPUSD": EPOCH}, observed_at=BASE_TIME) is None


def test_one_lagging_symbol_delays_the_event() -> None:
    """A one-bar lag must not publish against a mixture of candles."""
    scheduler = make_scheduler()
    assert (
        scheduler.update(
            {"EURUSD": EPOCH + 60, "GBPUSD": EPOCH}, observed_at=BASE_TIME + timedelta(seconds=60)
        )
        is None
    )
    event = scheduler.update(
        {"EURUSD": EPOCH + 60, "GBPUSD": EPOCH + 60},
        observed_at=BASE_TIME + timedelta(seconds=60.4),
    )
    assert event is not None
    assert event.status == "confirmed"
    assert event.pending_symbols == ()
    assert event.latency_s == pytest.approx(0.4)
    # The deferred boundary must not be emitted twice.
    assert scheduler.update({}, observed_at=BASE_TIME + timedelta(seconds=61)) is None


def test_deferred_boundary_is_emitted_once_when_data_catches_up() -> None:
    scheduler = make_scheduler()
    assert (
        scheduler.update(
            {"EURUSD": EPOCH + 60, "GBPUSD": EPOCH}, observed_at=BASE_TIME + timedelta(seconds=60)
        )
        is None
    )
    # GBPUSD's candle appears without a further advance from EURUSD.
    event = scheduler.update({"GBPUSD": EPOCH + 60}, observed_at=BASE_TIME + timedelta(seconds=60.5))
    assert event is not None
    assert event.boundary_epoch == EPOCH + 60
    assert event.confirmed_symbols == ("EURUSD", "GBPUSD")


def test_sustained_lag_escalates_to_degraded() -> None:
    scheduler = make_scheduler()
    assert (
        scheduler.update(
            {"EURUSD": EPOCH + 60, "GBPUSD": EPOCH}, observed_at=BASE_TIME + timedelta(seconds=60)
        )
        is None
    )
    event = scheduler.update(
        {"EURUSD": EPOCH + 120, "GBPUSD": EPOCH}, observed_at=BASE_TIME + timedelta(seconds=120)
    )
    assert event is not None
    assert event.status == "degraded"
    assert "GBPUSD" in event.missed_symbols
    assert event.confirmed_symbols == ("EURUSD",)
    assert scheduler.degraded


def test_boundaries_are_monotonic() -> None:
    scheduler = make_scheduler("EURUSD")
    assert scheduler.update({"EURUSD": EPOCH + 60}, observed_at=BASE_TIME) is not None
    assert scheduler.update({"EURUSD": EPOCH + 60}, observed_at=BASE_TIME) is None
    # A stale epoch from a terminal resync must not re-emit a boundary.
    assert scheduler.update({"EURUSD": EPOCH + 30}, observed_at=BASE_TIME) is None


def test_suspend_stops_events_until_resumed() -> None:
    scheduler = make_scheduler("EURUSD")
    scheduler.suspend()
    assert scheduler.update({"EURUSD": EPOCH + 60}, observed_at=BASE_TIME) is None
    scheduler.resume()
    assert scheduler.update({"EURUSD": EPOCH + 120}, observed_at=BASE_TIME) is not None


def test_unknown_symbol_is_adopted_without_event() -> None:
    scheduler = make_scheduler()
    assert scheduler.update({"USDJPY": EPOCH + 60}, observed_at=BASE_TIME) is None
    assert scheduler.last_boundary("USDJPY") == EPOCH + 60


def test_reset_clears_state() -> None:
    scheduler = make_scheduler()
    scheduler.update({"EURUSD": EPOCH + 60, "GBPUSD": EPOCH + 60}, observed_at=BASE_TIME)
    scheduler.reset()
    assert scheduler.last_boundary("EURUSD") is None
    assert scheduler.last_emitted_boundary() == 0
