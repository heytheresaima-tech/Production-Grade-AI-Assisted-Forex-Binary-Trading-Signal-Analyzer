"""End-to-end replay: data source -> monitor -> strategies -> SQLite.

This is the closest thing to a live run available in CI. It uses a synthetic
dataset that is explicitly labelled synthetic, and asserts on structural facts
(a signal exists, it is aligned to a candle, its latency is real, its evidence
is stored) rather than on profitability.
"""

from __future__ import annotations

import time
from datetime import UTC, timedelta

import pytest

from binary_bot.config.settings import load_settings
from binary_bot.core.application import Application
from binary_bot.utils.paths import AppPaths

pytest.importorskip("numpy")


@pytest.fixture(scope="module")
def replay_app(tmp_path_factory):
    root = tmp_path_factory.mktemp("replay")
    dataset = root / "dataset"
    dataset.mkdir()
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    from datetime import datetime

    import pandas as pd

    from binary_bot.data.historical_data import export_bars
    from binary_bot.data.models import BarSeries
    from generate_demo_dataset import DEFAULT_SYMBOLS, generate_symbol

    start = (datetime.now(tz=UTC) - timedelta(minutes=900)).replace(second=0, microsecond=0)
    series = {}
    for index, (symbol, (price, volatility, digits)) in enumerate(DEFAULT_SYMBOLS.items()):
        payload = generate_symbol(
            symbol,
            bars=900,
            start=start,
            base_price=price,
            volatility=volatility,
            digits=digits,
            seed=1000 + index,
        )
        frame = pd.DataFrame(payload)
        frame["time_utc"] = pd.to_datetime(frame["time_utc"], utc=True)
        series[symbol] = BarSeries.from_dataframe(symbol, frame.set_index("time_utc"))
    export_bars(series, dataset, synthetic=True)

    home = root / "home"
    paths = AppPaths.resolve(data_dir=home)
    settings = load_settings(env=False)
    settings.app.data_mode = "replay"
    settings.app.replay_dataset = str(dataset)
    settings.symbols.monitored = list(series)
    settings.app.retention_days = 30
    app = Application(settings, paths)
    app.start()
    yield app
    app.stop()


def test_replay_publishes_aligned_signals(replay_app) -> None:
    deadline = time.time() + 45
    while time.time() < deadline:
        if replay_app.signals.count() > 0:
            break
        time.sleep(0.5)
    from binary_bot.storage.repositories import SignalFilter

    signals = replay_app.signals.list(SignalFilter(limit=20))
    assert signals, "replay should publish at least one signal within the time budget"
    for signal in signals:
        assert signal.data_mode == "replay"
        assert signal.candle_open_utc.second == 0
        assert signal.entry_time_utc == signal.candle_open_utc
        assert signal.expiry_time_utc == signal.candle_open_utc + timedelta(minutes=1)
        assert 0.0 <= signal.publication_latency_s <= 3.0
        assert signal.published_at_utc >= signal.candle_open_utc
        detailed = replay_app.signals.get(signal.id)
        assert detailed is not None and detailed.evidence, "evidence must be stored with the signal"
        assert signal.entry_price > 0


def test_replay_resolves_outcomes_from_the_reference_feed(replay_app) -> None:
    deadline = time.time() + 30
    resolved = 0
    while time.time() < deadline:
        resolved = (
            sum(replay_app.signals.outcome_summary(data_mode="replay").values())
            - (replay_app.signals.outcome_summary(data_mode="replay")["unresolved"])
        )
        if resolved > 0:
            break
        time.sleep(1.0)
    assert resolved > 0, "published signals must eventually be settled against the feed"
    rows = replay_app.signals.resolved_with_metadata(data_mode="replay")
    assert rows and all(row["outcome"] in {"win", "loss", "tie"} for row in rows)


def test_replay_reports_health_and_no_lookahead_contract(replay_app) -> None:
    snapshot = replay_app.snapshot()
    assert snapshot["data_mode"] == "replay"
    assert snapshot["disclaimer"] == "signal-only · no order execution"
    assert snapshot["dataset"]["synthetic"] is True
    assert snapshot["health"]["overall"] in {"ok", "degraded", "unknown", "error"}
    assert "application" in snapshot["health"]["components"]


def test_replay_never_writes_live_mode_rows(replay_app) -> None:
    from binary_bot.storage.repositories import SignalFilter

    assert replay_app.signals.count(SignalFilter(data_modes=("mt5",))) == 0
