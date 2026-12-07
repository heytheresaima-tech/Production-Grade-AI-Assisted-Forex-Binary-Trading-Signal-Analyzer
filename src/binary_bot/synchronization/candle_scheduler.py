"""M1 candle-boundary detection.

The scheduler never trusts the Windows clock for *candle truth*. It watches the
bar open timestamps reported by MT5 (already converted to UTC) and emits a
:class:`BoundaryEvent` when symbols advance to a new minute.

Because a single lagging symbol must not suppress the other four, an event is
emitted as soon as *any* symbol advances, using the newest observed boundary;
per-symbol confirmation is reported so the pipeline can decide which symbols are
eligible. Repeated reports for the same boundary are ignored (idempotent).
"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from binary_bot.utils.timeutil import ensure_utc, epoch_to_utc

MINUTE_SECONDS = 60

BoundaryStatus = Literal["confirmed", "partial", "degraded"]


@dataclass(frozen=True, slots=True)
class BoundaryEvent:
    """A detected M1 boundary."""

    boundary_epoch: int
    observed_at: datetime
    confirmed_symbols: tuple[str, ...]
    pending_symbols: tuple[str, ...]
    missed_symbols: tuple[str, ...]
    lag_symbols: dict[str, int] = field(default_factory=dict)
    status: BoundaryStatus = "confirmed"

    @property
    def boundary_utc(self) -> datetime:
        return epoch_to_utc(self.boundary_epoch)

    @property
    def latency_s(self) -> float:
        """Seconds between the true boundary and the observation."""
        return max(0.0, (ensure_utc(self.observed_at) - self.boundary_utc).total_seconds())

    @property
    def eligible_symbols(self) -> tuple[str, ...]:
        return self.confirmed_symbols


class CandleScheduler:
    """Tracks per-symbol bar progression and emits boundary events."""

    def __init__(
        self,
        symbols: Iterable[str],
        *,
        max_missed_boundaries: int = 2,
        clock_skew_tolerance_s: float = 0.25,
    ) -> None:
        self._symbols = tuple(symbols)
        self._max_missed = max(1, int(max_missed_boundaries))
        self._tolerance = float(clock_skew_tolerance_s)
        self._lock = threading.RLock()
        self._last_seen: dict[str, int] = {}
        self._last_emitted: int = 0
        self._suspended = False
        self._missed_counts: dict[str, int] = dict.fromkeys(self._symbols, 0)
        self._degraded = False
        self._deferred: int = 0

    # ------------------------------------------------------------------ state
    @property
    def suspended(self) -> bool:
        with self._lock:
            return self._suspended

    @property
    def degraded(self) -> bool:
        with self._lock:
            return self._degraded

    def last_boundary(self, symbol: str) -> int | None:
        with self._lock:
            return self._last_seen.get(symbol)

    def last_emitted_boundary(self) -> int:
        with self._lock:
            return self._last_emitted

    def suspend(self) -> None:
        """Stop emitting boundaries (used while the data source is unhealthy)."""
        with self._lock:
            self._suspended = True

    def resume(self) -> None:
        with self._lock:
            self._suspended = False
            self._degraded = False
            self._last_emitted = 0
            self._deferred = 0

    # ----------------------------------------------------------------- update
    def observe(self, symbol: str, bar_open_epoch: int) -> None:
        """Register the newest bar open time for ``symbol`` without emitting."""
        with self._lock:
            current = self._last_seen.get(symbol)
            if current is None or bar_open_epoch > current:
                self._last_seen[symbol] = int(bar_open_epoch)

    def sync_baseline(self, mapping: Mapping[str, int]) -> None:
        """Initialise the baseline from the first successful data load."""
        with self._lock:
            for symbol, epoch in mapping.items():
                self._last_seen[symbol] = int(epoch)
            self._missed_counts = dict.fromkeys(self._symbols, 0)

    def update(self, observed: Mapping[str, int], *, observed_at: datetime) -> BoundaryEvent | None:
        """Feed the newest bar open times; return an event on a new boundary.

        ``observed`` maps symbol -> newest *completed or forming* bar open epoch.
        """
        timestamp = ensure_utc(observed_at)
        with self._lock:
            if self._suspended:
                return None
            advanced: dict[str, int] = {}
            for symbol, epoch in observed.items():
                previous = self._last_seen.get(symbol)
                if previous is None:
                    self._last_seen[symbol] = int(epoch)
                    continue
                if epoch > previous:
                    advanced[symbol] = int(epoch)
                    self._last_seen[symbol] = int(epoch)
                    self._missed_counts[symbol] = 0
                elif epoch == previous:
                    continue
                # A decreasing timestamp is ignored (terminal resync artefact).

            if not advanced and not self._deferred:
                return None

            boundary = max(advanced.values()) if advanced else self._deferred
            if boundary <= self._last_emitted:
                return None

            missed: list[str] = []
            pending: list[str] = []
            lag: dict[str, int] = {}
            for symbol in self._symbols:
                seen = self._last_seen.get(symbol)
                if seen is None:
                    continue
                lag_minutes = round((boundary - seen) / MINUTE_SECONDS)
                lag[symbol] = lag_minutes
                if lag_minutes <= 0:
                    continue
                if symbol not in advanced:
                    self._missed_counts[symbol] = self._missed_counts.get(symbol, 0) + 1
                if lag_minutes >= self._max_missed:
                    missed.append(symbol)
                else:
                    pending.append(symbol)
            confirmed = tuple(sorted(sym for sym in self._symbols if lag.get(sym, 1) == 0))
            if missed:
                self._degraded = True

            if not pending and not missed:
                status: BoundaryStatus = "confirmed"
            elif missed:
                status = "degraded"
            else:
                # A symbol is one bar behind (usually a refresh cadence skew).
                # Keep the boundary pending and emit it on a later update once
                # every symbol has caught up, instead of publishing against a
                # mixture of two candles.
                self._deferred = boundary
                return None
            self._last_emitted = boundary
            self._deferred = 0

            return BoundaryEvent(
                boundary_epoch=boundary,
                observed_at=timestamp,
                confirmed_symbols=confirmed,
                pending_symbols=tuple(sorted(pending)),
                missed_symbols=tuple(sorted(missed)),
                lag_symbols=lag,
                status=status,
            )

    def reset(self) -> None:
        with self._lock:
            self._last_seen.clear()
            self._last_emitted = 0
            self._missed_counts = dict.fromkeys(self._symbols, 0)
            self._degraded = False
            self._suspended = False
