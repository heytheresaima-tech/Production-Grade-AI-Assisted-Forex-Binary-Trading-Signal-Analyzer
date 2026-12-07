"""Publication gates: timing, staleness, cooldown, duplicates, storage failure."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest
from tests.conftest import BASE_TIME, FrozenClock, build_candidate

from binary_bot.data.models import DataQuality, Tick
from binary_bot.signals.deduplicator import CooldownTracker
from binary_bot.signals.publisher import PublicationRequest, SignalPublisher


class MemoryWriter:
    def __init__(self) -> None:
        self.signals = []
        self.existing: set[tuple[str, int]] = set()
        self.fail = False

    def insert_signal(self, signal) -> bool:
        if self.fail:
            raise RuntimeError("disk on fire")
        key = (signal.symbol, int(signal.candle_open_utc.timestamp()))
        if key in self.existing:
            return False
        self.existing.add(key)
        self.signals.append(signal)
        return True

    def signal_exists(self, symbol, candle_open_utc) -> bool:
        return (symbol, int(candle_open_utc.timestamp())) in self.existing


def _quality() -> DataQuality:
    return DataQuality.ok(last_tick_age_s=0.2, spread_points=10.0, bars=500)


def _request(*, published_at, tick=None, **kwargs) -> PublicationRequest:
    candidate, strategy_set = build_candidate()
    defaults = {
        "candidate": candidate,
        "strategy_set": strategy_set,
        "data_quality": _quality(),
        "boundary_utc": BASE_TIME,
        "observed_at": BASE_TIME,
        "published_at": published_at,
        "entry_tick": tick
        or Tick(symbol="EURUSD", bid=1.09990, ask=1.10010, time_utc=published_at, source="replay"),
        "data_mode": "replay",
    }
    defaults.update(kwargs)
    return PublicationRequest(**defaults)


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock(current=BASE_TIME + timedelta(seconds=1))


@pytest.fixture
def writer() -> MemoryWriter:
    return MemoryWriter()


@pytest.fixture
def publisher(writer, clock) -> SignalPublisher:
    return SignalPublisher(writer=writer, clock=clock, max_latency_s=3.0, max_tick_age_s=5.0)


def test_publishes_with_true_latency(publisher, writer) -> None:
    published_at = BASE_TIME + timedelta(seconds=0.42)
    result = publisher.publish(_request(published_at=published_at))
    assert result.published
    signal = result.signal
    assert signal.publication_latency_s == pytest.approx(0.42)
    assert signal.published_at_utc == published_at
    assert signal.entry_time_utc == BASE_TIME
    assert signal.expiry_time_utc == BASE_TIME + timedelta(minutes=1)
    assert signal.data_mode == "replay"
    assert writer.signals == [signal]


def test_paused_suppresses(publisher) -> None:
    result = publisher.publish(_request(published_at=BASE_TIME, paused=True, pause_reason="maintenance"))
    assert result.reason == "paused"


def test_missing_entry_tick_never_fabricates_a_price(publisher) -> None:
    request = replace(_request(published_at=BASE_TIME), entry_tick=None)
    result = publisher.publish(request)
    assert result.reason == "no_entry_tick"


def test_stale_tick_is_rejected(publisher) -> None:
    old = Tick(symbol="EURUSD", bid=1.1, ask=1.1002, time_utc=BASE_TIME - timedelta(seconds=30))
    result = publisher.publish(_request(published_at=BASE_TIME, tick=old))
    assert result.reason == "stale_tick"


def test_invalid_tick_is_rejected(publisher) -> None:
    bad = Tick(symbol="EURUSD", bid=1.2, ask=1.1, time_utc=BASE_TIME)
    result = publisher.publish(_request(published_at=BASE_TIME, tick=bad))
    assert result.reason == "stale_tick"


def test_late_publication_is_rejected(publisher) -> None:
    result = publisher.publish(_request(published_at=BASE_TIME + timedelta(seconds=4)))
    assert result.reason == "late_publication"


def test_clock_drift_is_rejected(publisher) -> None:
    result = publisher.publish(_request(published_at=BASE_TIME, clock_drift_s=9.0))
    assert result.reason == "clock_drift"


def test_unconfirmed_boundary_is_rejected(publisher) -> None:
    result = publisher.publish(_request(published_at=BASE_TIME, observed_at=BASE_TIME - timedelta(seconds=2)))
    assert result.reason == "boundary_unconfirmed"


def test_cooldown_blocks_second_signal(publisher) -> None:
    publisher.cooldown = CooldownTracker(cooldown_candles=2)
    first = publisher.publish(_request(published_at=BASE_TIME))
    assert first.published
    # Same symbol, next candle: suppressed by cooldown before de-duplication.
    second = publisher.publish(
        _request(
            published_at=BASE_TIME + timedelta(minutes=1),
            boundary_utc=BASE_TIME + timedelta(minutes=1),
            observed_at=BASE_TIME + timedelta(minutes=1),
        )
    )
    assert second.reason == "cooldown"


def test_duplicate_in_memory_is_suppressed(publisher) -> None:
    assert publisher.publish(_request(published_at=BASE_TIME)).published
    again = publisher.publish(_request(published_at=BASE_TIME))
    assert again.reason == "duplicate"
    assert publisher.guard.stats["suppressed"] >= 1


def test_duplicate_in_storage_is_suppressed(publisher, writer) -> None:
    writer.existing.add(("EURUSD", int(BASE_TIME.timestamp())))
    result = publisher.publish(_request(published_at=BASE_TIME))
    assert result.reason == "duplicate"


def test_storage_failure_is_reported_not_hidden(publisher, writer) -> None:
    writer.fail = True
    result = publisher.publish(_request(published_at=BASE_TIME))
    assert result.reason == "storage_failure"
    assert publisher.bus is None


def test_rejected_insert_is_a_duplicate(publisher) -> None:
    class RejectingWriter(MemoryWriter):
        def insert_signal(self, signal) -> bool:
            return False

    publisher.writer = RejectingWriter()
    assert publisher.writer.signal_exists("EURUSD", BASE_TIME) is False
    result = publisher.publish(_request(published_at=BASE_TIME))
    assert result.reason == "duplicate"


def test_guard_is_not_registered_when_suppressed(publisher) -> None:
    publisher.publish(_request(published_at=BASE_TIME + timedelta(seconds=10)))
    assert publisher.guard.stats["tracked"] == 0
