"""Replay quotes must describe the playhead, never the future.

Regression guards for the two replay-only defects that produced silent,
systematic outcome bias:

* the reference tick used the *forming* candle's close, which is the future;
* the tick timestamp was the candle's close time, so the entry tick never
  belonged to the new candle and publication stalled or was suppressed.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from tests.conftest import BASE_TIME, build_series

from binary_bot.data.historical_data import export_bars
from binary_bot.data.replay_source import ReplayDataSource

pytest.importorskip("numpy")


def replay_source(tmp_path, *, cursor) -> tuple[ReplayDataSource, object]:
    series = build_series(bars=10, start=BASE_TIME)
    export_bars({"EURUSD": series}, tmp_path / "dataset")
    source = ReplayDataSource(
        dataset_path=tmp_path / "dataset",
        symbols=("EURUSD",),
        start_utc=cursor,
        warmup_bars=0,
    )
    assert source.start().name == "CONNECTED"
    return source, series


def test_tick_is_timestamped_at_the_playhead(tmp_path) -> None:
    cursor = BASE_TIME + timedelta(minutes=3, seconds=30)
    source, _ = replay_source(tmp_path, cursor=cursor)

    tick = source.latest_tick("EURUSD")

    assert tick.time_utc == cursor
    assert tick.source == "replay"


def test_tick_uses_the_last_closed_candle_not_the_forming_one(tmp_path) -> None:
    cursor = BASE_TIME + timedelta(minutes=3, seconds=30)
    source, series = replay_source(tmp_path, cursor=cursor)

    tick = source.latest_tick("EURUSD")

    forming_close = float(series.close[3])
    last_closed = float(series.close[2])
    assert tick.mid == pytest.approx(last_closed)
    assert tick.mid != pytest.approx(forming_close)


def test_bars_include_the_forming_candle_for_charting(tmp_path) -> None:
    cursor = BASE_TIME + timedelta(minutes=3, seconds=30)
    source, _ = replay_source(tmp_path, cursor=cursor)

    bars = source.bars("EURUSD")

    assert int(bars.time_utc[-1]) == int(BASE_TIME.timestamp()) + 3 * 60


def test_entry_tick_belongs_to_a_candle_open_at_the_exact_boundary(tmp_path) -> None:
    boundary = BASE_TIME + timedelta(minutes=4)
    source, series = replay_source(tmp_path, cursor=boundary)

    tick = source.latest_tick("EURUSD")

    assert 0 <= (tick.time_utc - boundary).total_seconds() < 60
    assert tick.mid == pytest.approx(float(series.close[3]))
