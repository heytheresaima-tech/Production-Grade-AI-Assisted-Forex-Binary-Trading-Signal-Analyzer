"""SQLite schema, migrations and repository round-trips."""

from __future__ import annotations

import dataclasses
from datetime import timedelta

import pytest
from tests.conftest import BASE_TIME, FrozenClock, build_candidate
from tests.unit.test_publisher import _quality

from binary_bot.signals.deduplicator import DuplicateGuard
from binary_bot.signals.publisher import PublicationRequest, SignalPublisher
from binary_bot.storage.database import Database
from binary_bot.storage.repositories import (
    MarketSnapshotRepository,
    ResearchRunRepository,
    SettingsOverrideRepository,
    SignalFilter,
    SignalRepository,
)


def publish(repository: SignalRepository, *, symbol: str = "EURUSD", minutes: int = 0, latency=0.4):
    boundary = BASE_TIME + timedelta(minutes=minutes)
    candidate, strategy_set = build_candidate(symbol=symbol, bar_time=boundary)
    guard = DuplicateGuard()
    publisher = SignalPublisher(
        writer=repository,
        guard=guard,
        clock=FrozenClock(current=boundary + timedelta(seconds=latency)),
    )
    from binary_bot.data.models import Tick

    request = PublicationRequest(
        candidate=candidate,
        strategy_set=strategy_set,
        data_quality=_quality(),
        boundary_utc=boundary,
        observed_at=boundary,
        published_at=boundary + timedelta(seconds=latency),
        entry_tick=Tick(symbol=symbol, bid=1.1, ask=1.1001, time_utc=boundary, source="replay"),
        data_mode="replay",
        broker_symbol=f"{symbol}.raw",
    )
    return publisher.publish(request)


def test_database_migrates_to_latest_and_passes_integrity(db) -> None:
    assert db.schema_version == db.latest_version >= 2
    assert db.integrity_check()


def test_database_refuses_newer_schema(tmp_path) -> None:
    from binary_bot.core.exceptions import StorageError

    path = tmp_path / "future.db"
    database = Database(path)
    database.connect()
    database.close()
    # Simulate a database created by a newer build.
    import sqlite3

    with sqlite3.connect(path) as connection:
        connection.execute("DELETE FROM schema_migrations")
        connection.execute(
            "INSERT INTO schema_migrations (version, name, applied_at_utc) "
            "VALUES (99, 'future', '2026-01-01')"
        )
    newer = Database(path)
    with pytest.raises(StorageError):
        newer.connect()


def test_signal_round_trip(repository) -> None:
    result = publish(repository)
    assert result.published
    signal = result.signal
    fetched = repository.get(signal.id)
    assert fetched is not None
    assert fetched.symbol == "EURUSD"
    assert fetched.direction.value == "CALL"
    # Mid of the 1.1000/1.1001 reference quote, not one side of the book.
    assert fetched.entry_price == pytest.approx(1.10005)
    assert fetched.broker_symbol == "EURUSD.raw"
    assert fetched.data_mode == "replay"
    assert fetched.evidence, "evidence rows must be persisted"


def test_unique_symbol_candle_constraint(repository) -> None:
    assert publish(repository).published
    duplicate = publish(repository, latency=0.5)
    assert duplicate.reason == "duplicate"
    assert repository.count() == 1
    assert repository.signal_exists("EURUSD", BASE_TIME)
    assert not repository.signal_exists("EURUSD", BASE_TIME + timedelta(minutes=1))


def test_filters_counts_and_latest(repository) -> None:
    publish(repository, symbol="EURUSD", minutes=0)
    publish(repository, symbol="GBPUSD", minutes=0)
    publish(repository, symbol="EURUSD", minutes=1)
    assert repository.count() == 3
    assert repository.count(SignalFilter(symbols=("GBPUSD",))) == 1
    assert repository.count(SignalFilter(directions=("PUT",))) == 0
    assert repository.count(SignalFilter(data_modes=("mt5",))) == 0
    assert repository.count(SignalFilter(search="GBP")) == 1
    latest = repository.latest_per_symbol(data_mode="replay")
    assert set(latest) == {"EURUSD", "GBPUSD"}
    assert int(latest["EURUSD"].candle_open_utc.timestamp()) == int(BASE_TIME.timestamp()) + 60
    assert repository.latest_candle_epoch("EURUSD") == int(BASE_TIME.timestamp()) + 60


def test_pagination_is_chronological(repository) -> None:
    for minute in range(5):
        publish(repository, minutes=minute)
    page = repository.list(SignalFilter(limit=2, offset=1))
    assert len(page) == 2
    stamps = [item.candle_open_utc for item in page]
    assert stamps[0] > stamps[1]


def test_outcomes_round_trip_and_summary(repository) -> None:
    signal = publish(repository).signal
    repository.record_outcome(signal.id, outcome="win", exit_price=1.1004, price_move=0.0004)
    summary = repository.outcome_summary(data_mode="replay")
    assert summary["win"] == 1
    assert sum(summary.values()) == 1
    rows = repository.resolved_with_metadata(data_mode="replay")
    assert rows[0]["outcome"] == "win"


def test_outcome_can_be_updated(repository) -> None:
    signal = publish(repository).signal
    repository.record_outcome(signal.id, outcome="win")
    repository.record_outcome(signal.id, outcome="loss", exit_price=1.09)
    summary = repository.outcome_summary(data_mode="replay")
    assert summary["loss"] == 1 and summary["win"] == 0


def test_invalid_outcome_is_rejected(repository) -> None:
    signal = publish(repository).signal
    with pytest.raises(ValueError):
        repository.record_outcome(signal.id, outcome="maybe")


def test_unresolved_excludes_resolved(repository) -> None:
    first = publish(repository, minutes=0).signal
    publish(repository, minutes=1)
    repository.record_outcome(first.id, outcome="win")
    pending = repository.unresolved()
    assert [item.id for item in pending] != [first.id]
    assert len(pending) == 1


def test_market_snapshot_upsert(db) -> None:
    repo = MarketSnapshotRepository(db)
    kwargs = {
        "symbol": "EURUSD",
        "candle_open_utc": BASE_TIME,
        "close": 1.1,
        "regime": "trending_up",
        "atr": 0.0004,
        "adx": 30.0,
        "rsi": 60.0,
        "spread_points": 10.0,
        "data_quality": "ok",
    }
    repo.upsert(**kwargs)
    repo.upsert(**{**kwargs, "close": 1.1005})
    latest = repo.latest("EURUSD")
    assert latest is not None
    assert latest["close"] == pytest.approx(1.1005)


def test_settings_overrides_are_persisted(db) -> None:
    repo = SettingsOverrideRepository(db)
    repo.set("signals.min_consensus_score", 0.5)
    assert repo.get_all()["signals.min_consensus_score"] == 0.5
    repo.set("signals.min_consensus_score", 0.6)
    assert repo.get_all()["signals.min_consensus_score"] == 0.6
    repo.delete("signals.min_consensus_score")
    assert repo.get_all() == {}


def test_research_runs_are_recorded(db) -> None:
    repo = ResearchRunRepository(db)
    repo.record(
        run_id="run_test",
        kind="backtest",
        dataset_hash="abc",
        parameters={"min_score": 0.45, "symbols": ["EURUSD"]},
        metrics={"win_rate": 0.5},
        notes="unit test",
    )
    recent = repo.recent()
    assert recent and recent[0]["kind"] == "backtest"


def test_retention_prune_removes_old_signals(repository, db) -> None:
    publish(repository)
    assert repository.count() == 1
    kept = db.prune(retention_days=3650)
    assert kept["signals"] == 0
    assert repository.count() == 1
    cutoff = (BASE_TIME + timedelta(days=2)).isoformat()
    assert repository.delete_older_than(cutoff) == 1
    assert repository.count() == 0


def test_backup_creates_file(db, tmp_path) -> None:
    path = db.backup(tmp_path / "backup.db")
    assert path.exists()
    assert path.stat().st_size > 0


def test_dataclasses_are_frozen(repository) -> None:
    signal = publish(repository).signal
    with pytest.raises(dataclasses.FrozenInstanceError):
        signal.symbol = "GBPUSD"


def test_session_count_uses_recording_time_not_candle_time(repository) -> None:
    from datetime import timedelta

    signal = repository.get(publish(repository).signal.id)
    assert signal is not None
    recorded = signal.created_at
    assert recorded > BASE_TIME  # recording time is wall clock, not candle time
    assert repository.count_recorded_since(recorded - timedelta(seconds=1), data_mode="replay") == 1
    assert repository.count_recorded_since(recorded + timedelta(seconds=1)) == 0
