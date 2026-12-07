"""Tick-to-M1 candle construction and closed-candle detection.

MT5 already provides M1 bars; the builder is used for (a) detecting the first
tick of a new minute, which supplies the *real* entry observation price, and
(b) reconstructing candles from raw ticks in research fixtures.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from binary_bot.data.models import Tick
from binary_bot.utils.timeutil import ensure_utc, epoch_to_utc, floor_minute_epoch

MINUTE_SECONDS = 60


@dataclass(frozen=True, slots=True)
class CandleBar:
    """A completed one-minute candle."""

    symbol: str
    open_time_utc: datetime
    open: float
    high: float
    low: float
    close: float
    tick_volume: float

    @property
    def open_epoch(self) -> int:
        return int(self.open_time_utc.timestamp())

    @property
    def close_time_utc(self) -> datetime:
        return epoch_to_utc(self.open_epoch + MINUTE_SECONDS)


class CandleBuilder:
    """Incrementally aggregate ticks into M1 candles for a single symbol."""

    def __init__(self, symbol: str) -> None:
        self.symbol = symbol
        self._open_time: int | None = None
        self._open = 0.0
        self._high = 0.0
        self._low = 0.0
        self._close = 0.0
        self._volume = 0.0
        self._last_tick_time: datetime | None = None
        self._out_of_order = 0

    @property
    def current_open_epoch(self) -> int | None:
        return self._open_time

    @property
    def out_of_order_ticks(self) -> int:
        return self._out_of_order

    @property
    def last_tick_time(self) -> datetime | None:
        return self._last_tick_time

    def add_tick(self, tick: Tick) -> CandleBar | None:
        """Add a tick; return the previous candle when a new minute starts."""
        if not tick.is_valid():
            return None
        time_utc = ensure_utc(tick.time_utc)
        if self._last_tick_time is not None and time_utc < self._last_tick_time:
            # Out-of-order tick: count it, do not corrupt the candle.
            self._out_of_order += 1
            return None
        self._last_tick_time = time_utc
        minute = int(floor_minute_epoch(tick.time_utc.timestamp()))
        price = tick.mid
        completed: CandleBar | None = None
        if self._open_time is None:
            self._start(minute, price)
            return None
        if minute > self._open_time:
            completed = self._finish()
            self._start(minute, price)
            return completed
        if minute < self._open_time:  # pragma: no cover - guarded by ordering check
            self._out_of_order += 1
            return None
        self._high = max(self._high, price)
        self._low = min(self._low, price)
        self._close = price
        self._volume += tick.volume
        return None

    def _start(self, minute: int, price: float) -> None:
        self._open_time = minute
        self._open = price
        self._high = price
        self._low = price
        self._close = price
        self._volume = 1.0

    def _finish(self) -> CandleBar | None:
        if self._open_time is None:
            return None
        return CandleBar(
            symbol=self.symbol,
            open_time_utc=epoch_to_utc(self._open_time),
            open=self._open,
            high=self._high,
            low=self._low,
            close=self._close,
            tick_volume=self._volume,
        )

    def flush(self) -> CandleBar | None:
        """Return the in-progress candle (used at shutdown / for diagnostics)."""
        return self._finish()


def aggregate_ticks(symbol: str, ticks: list[Tick]) -> list[CandleBar]:
    """Aggregate a tick list into completed candles (research/test helper)."""
    builder = CandleBuilder(symbol)
    candles: list[CandleBar] = []
    for tick in ticks:
        completed = builder.add_tick(tick)
        if completed is not None:
            candles.append(completed)
    return candles
