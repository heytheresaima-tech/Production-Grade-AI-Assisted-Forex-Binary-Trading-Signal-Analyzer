"""Immutable market-data domain objects.

Arrays are never mutated in place after construction: a new snapshot replaces
the old one. That makes it safe to hand a snapshot to an analysis thread while
the feed keeps updating, and it is what makes the "no look-ahead" tests
meaningful.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np

from binary_bot.utils.timeutil import ensure_utc, epoch_to_utc, utc_now

MINUTE_SECONDS = 60


def _as_float_array(values: Any, *, name: str) -> np.ndarray:
    array = np.asarray(values, dtype=np.float64)
    if array.ndim != 1:
        raise ValueError(f"{name} must be one-dimensional")
    return array


def _as_time_array(values: Any) -> np.ndarray:
    array = np.asarray(values, dtype=np.int64)
    if array.ndim != 1:
        raise ValueError("time must be one-dimensional")
    return array


def _column_values(frame: Any, name: str) -> np.ndarray:
    """Column values as a float array, zeros when the column is absent."""
    if name in frame.columns:
        values = frame[name]
        return np.asarray(values.to_numpy() if hasattr(values, "to_numpy") else values, dtype=np.float64)
    return np.zeros(len(frame), dtype=np.float64)


@dataclass(frozen=True, slots=True)
class Tick:
    """A single bid/ask observation, converted to UTC."""

    symbol: str
    bid: float
    ask: float
    time_utc: datetime
    volume: float = 0.0
    received_at: datetime = field(default_factory=utc_now)
    #: Origin of the observation: "mt5" for live, "replay" for historical
    #: playback. Replay ticks are derived from stored candles and are always
    #: labelled as such in the UI; they are never presented as live data.
    source: str = "mt5"

    def __post_init__(self) -> None:
        object.__setattr__(self, "time_utc", ensure_utc(self.time_utc))
        object.__setattr__(self, "received_at", ensure_utc(self.received_at))

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2.0

    @property
    def spread(self) -> float:
        return self.ask - self.bid

    def age_seconds(self, now: datetime | None = None) -> float:
        reference = ensure_utc(now) if now is not None else utc_now()
        return max(0.0, (reference - self.time_utc).total_seconds())

    def is_valid(self) -> bool:
        return (
            self.bid > 0.0
            and self.ask > 0.0
            and self.ask >= self.bid
            and np.isfinite(self.bid)
            and np.isfinite(self.ask)
        )


@dataclass(frozen=True, slots=True)
class BarSeries:
    """Immutable series of M1 OHLC bars in UTC.

    ``time_utc`` holds epoch seconds truncated to the minute boundary. Bars are
    ordered ascending and unique by time; constructing from invalid input raises
    :class:`ValueError` rather than silently repairing data.
    """

    symbol: str
    time_utc: np.ndarray
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    tick_volume: np.ndarray
    spread_points: np.ndarray

    def __post_init__(self) -> None:
        arrays = {
            "time_utc": self.time_utc,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "tick_volume": self.tick_volume,
            "spread_points": self.spread_points,
        }
        lengths = {len(array) for array in arrays.values()}
        if len(lengths) > 1:
            raise ValueError(f"BarSeries columns have inconsistent lengths: {lengths}")
        if not np.issubdtype(self.time_utc.dtype, np.integer):
            raise ValueError("time_utc must be an integer epoch array")
        if len(self.time_utc) > 1 and np.any(np.diff(self.time_utc) <= 0):
            raise ValueError("BarSeries must be strictly increasing in time")

    # ------------------------------------------------------------------ basics
    def __len__(self) -> int:
        return len(self.time_utc)

    @property
    def is_empty(self) -> bool:
        return len(self) == 0

    @property
    def last_time_utc(self) -> datetime | None:
        if self.is_empty:
            return None
        return epoch_to_utc(int(self.time_utc[-1]))

    @property
    def first_time_utc(self) -> datetime | None:
        if self.is_empty:
            return None
        return epoch_to_utc(int(self.time_utc[0]))

    @property
    def typical_range(self) -> np.ndarray:
        return self.high - self.low

    def index_of(self, epoch_seconds: int) -> int | None:
        """Position of an exact bar-open epoch, or ``None`` when absent."""
        target = int(epoch_seconds)
        position = int(np.searchsorted(self.time_utc, target, side="left"))
        if position < len(self) and int(self.time_utc[position]) == target:
            return position
        return None

    # ----------------------------------------------------------------- slicing
    def tail(self, count: int) -> BarSeries:
        """Return the last ``count`` bars (all bars when ``count`` exceeds length)."""
        if count <= 0:
            return self.slice(len(self), len(self))
        start = max(0, len(self) - count)
        return self.slice(start, len(self))

    def head(self, count: int) -> BarSeries:
        return self.slice(0, max(0, min(count, len(self))))

    def slice(self, start: int, stop: int) -> BarSeries:
        """Half-open slice, clamped to bounds."""
        start = max(0, min(start, len(self)))
        stop = max(start, min(stop, len(self)))
        return BarSeries(
            symbol=self.symbol,
            time_utc=self.time_utc[start:stop].copy(),
            open=self.open[start:stop].copy(),
            high=self.high[start:stop].copy(),
            low=self.low[start:stop].copy(),
            close=self.close[start:stop].copy(),
            tick_volume=self.tick_volume[start:stop].copy(),
            spread_points=self.spread_points[start:stop].copy(),
        )

    def upto(self, epoch_seconds: int, *, inclusive: bool = True) -> BarSeries:
        """Bars with ``time <= at`` (or ``< at`` when ``inclusive=False``)."""
        if self.is_empty:
            return self
        idx = np.searchsorted(self.time_utc, epoch_seconds, side="right" if inclusive else "left")
        return self.slice(0, int(idx))

    def drop_incomplete(self, now_utc: datetime) -> BarSeries:
        """Remove the still-forming candle (its open time equals the current minute)."""
        current_minute = int(ensure_utc(now_utc).timestamp()) // MINUTE_SECONDS * MINUTE_SECONDS
        return self.upto(current_minute, inclusive=False)

    # ------------------------------------------------------------ conversions
    def to_dataframe(self) -> Any:
        """Convert to a pandas DataFrame indexed by UTC timestamps."""
        import pandas as pd

        frame = pd.DataFrame(
            {
                "open": self.open,
                "high": self.high,
                "low": self.low,
                "close": self.close,
                "tick_volume": self.tick_volume,
                "spread_points": self.spread_points,
            },
            index=pd.to_datetime(self.time_utc, unit="s", utc=True),
        )
        frame.index.name = "time_utc"
        return frame

    @classmethod
    def from_dataframe(cls, symbol: str, frame: Any) -> BarSeries:
        """Build from a pandas DataFrame containing OHLC columns."""
        import pandas as pd

        if frame.empty:
            return cls.empty(symbol)
        if not isinstance(frame.index, pd.DatetimeIndex):
            raise ValueError("DataFrame index must be a DatetimeIndex")
        index = frame.index.tz_localize("UTC") if frame.index.tz is None else frame.index.tz_convert("UTC")
        unit = getattr(index, "unit", "ns")
        divisor = {"s": 1, "ms": 1_000, "us": 1_000_000, "ns": 1_000_000_000}[unit]
        seconds = np.asarray(index.asi8, dtype=np.int64) // divisor
        ordered = np.argsort(seconds, kind="stable")
        sorted_seconds = np.asarray(seconds, dtype=np.int64)[ordered]
        # Duplicate timestamps are collapsed to the last observation (broker
        # exports occasionally repeat a bar after a reconnect).
        keep = np.ones(len(sorted_seconds), dtype=bool)
        keep[:-1] = np.diff(sorted_seconds) != 0
        ordered = ordered[keep]
        sorted_seconds = sorted_seconds[keep]
        return cls(
            symbol=symbol,
            time_utc=sorted_seconds,
            open=_as_float_array(frame["open"].to_numpy()[ordered], name="open"),
            high=_as_float_array(frame["high"].to_numpy()[ordered], name="high"),
            low=_as_float_array(frame["low"].to_numpy()[ordered], name="low"),
            close=_as_float_array(frame["close"].to_numpy()[ordered], name="close"),
            tick_volume=_as_float_array(_column_values(frame, "tick_volume")[ordered], name="tick_volume"),
            spread_points=_as_float_array(
                _column_values(frame, "spread_points")[ordered], name="spread_points"
            ),
        )

    @classmethod
    def empty(cls, symbol: str) -> BarSeries:
        empty_i = np.array([], dtype=np.int64)
        empty_f = np.array([], dtype=np.float64)
        return cls(
            symbol=symbol,
            time_utc=empty_i,
            open=empty_f,
            high=empty_f,
            low=empty_f,
            close=empty_f,
            tick_volume=empty_f,
            spread_points=empty_f,
        )

    @classmethod
    def from_arrays(
        cls,
        symbol: str,
        *,
        time_utc: Any,
        open: Any,
        high: Any,
        low: Any,
        close: Any,
        tick_volume: Any = None,
        spread_points: Any = None,
    ) -> BarSeries:
        times = _as_time_array(time_utc)
        o = _as_float_array(open, name="open")
        h = _as_float_array(high, name="high")
        low_a = _as_float_array(low, name="low")
        c = _as_float_array(close, name="close")
        length = len(times)
        volume = (
            _as_float_array(tick_volume, name="tick_volume")
            if tick_volume is not None
            else np.zeros(length, dtype=np.float64)
        )
        spread = (
            _as_float_array(spread_points, name="spread_points")
            if spread_points is not None
            else np.zeros(length, dtype=np.float64)
        )
        return cls(
            symbol=symbol,
            time_utc=times,
            open=o,
            high=h,
            low=low_a,
            close=c,
            tick_volume=volume,
            spread_points=spread,
        )

    def summary(self) -> dict[str, Any]:
        last = self.last_time_utc
        return {
            "symbol": self.symbol,
            "bars": len(self),
            "first": self.first_time_utc.isoformat() if self.first_time_utc else None,
            "last": last.isoformat() if last else None,
            "last_close": float(self.close[-1]) if len(self) else None,
        }


@dataclass(frozen=True, slots=True)
class DataQuality:
    """Result of validating a snapshot before analysis."""

    healthy: bool
    issues: tuple[str, ...] = ()
    last_tick_age_s: float | None = None
    spread_points: float | None = None
    bars: int = 0
    checked_at: datetime = field(default_factory=utc_now)

    @classmethod
    def ok(cls, *, last_tick_age_s: float, spread_points: float, bars: int) -> DataQuality:
        return cls(
            healthy=True,
            issues=(),
            last_tick_age_s=last_tick_age_s,
            spread_points=spread_points,
            bars=bars,
        )

    @classmethod
    def degraded(
        cls,
        issues: list[str] | tuple[str, ...],
        *,
        last_tick_age_s: float | None = None,
        spread_points: float | None = None,
        bars: int = 0,
    ) -> DataQuality:
        return cls(
            healthy=False,
            issues=tuple(issues),
            last_tick_age_s=last_tick_age_s,
            spread_points=spread_points,
            bars=bars,
        )

    @property
    def reason(self) -> str:
        return "; ".join(self.issues) if self.issues else "ok"
