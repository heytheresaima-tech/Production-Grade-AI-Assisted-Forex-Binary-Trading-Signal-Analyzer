"""Duplicate-signal prevention.

Two layers:

1. :class:`DuplicateGuard` — a bounded in-memory set keyed by
   ``(symbol, candle_open_utc)`` makes re-processing idempotent inside a run.
2. a ``UNIQUE`` constraint on ``signals(symbol, candle_open_utc)`` in SQLite —
   the authoritative guarantee across restarts.

Cooldown is expressed in candles and only suppresses *later* candles, never the
candle that triggered it.
"""

from __future__ import annotations

import threading
from collections import OrderedDict


class DuplicateGuard:
    """Bounded, thread-safe dedup cache."""

    def __init__(self, max_entries: int = 2000) -> None:
        if max_entries <= 0:
            raise ValueError("max_entries must be positive")
        self._max_entries = max_entries
        self._seen: OrderedDict[tuple[str, int], None] = OrderedDict()
        self._lock = threading.Lock()
        self._suppressed = 0
        self._registered = 0

    def _key(self, symbol: str, candle_epoch: int) -> tuple[str, int]:
        return (symbol.upper(), int(candle_epoch))

    def is_duplicate(self, symbol: str, candle_epoch: int) -> bool:
        with self._lock:
            return self._key(symbol, candle_epoch) in self._seen

    def register(self, symbol: str, candle_epoch: int) -> bool:
        """Register a published signal; returns False when it was a duplicate."""
        key = self._key(symbol, candle_epoch)
        with self._lock:
            if key in self._seen:
                self._suppressed += 1
                return False
            self._seen[key] = None
            while len(self._seen) > self._max_entries:
                self._seen.popitem(last=False)
            self._registered += 1
            return True

    def note_suppressed(self) -> None:
        with self._lock:
            self._suppressed += 1

    def reset(self) -> None:
        with self._lock:
            self._seen.clear()

    @property
    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "registered": self._registered,
                "suppressed": self._suppressed,
                "tracked": len(self._seen),
            }


class CooldownTracker:
    """Per-symbol candle cooldown after a published signal."""

    def __init__(self, cooldown_candles: int = 0) -> None:
        self.cooldown_candles = max(0, int(cooldown_candles))
        self._last: dict[str, int] = {}
        self._lock = threading.Lock()

    def is_in_cooldown(self, symbol: str, candle_epoch: int) -> bool:
        if self.cooldown_candles <= 0:
            return False
        with self._lock:
            last = self._last.get(symbol)
        if last is None:
            return False
        elapsed_minutes = (int(candle_epoch) - int(last)) // 60
        return 0 < elapsed_minutes <= self.cooldown_candles

    def mark(self, symbol: str, candle_epoch: int) -> None:
        with self._lock:
            self._last[symbol.upper()] = int(candle_epoch)

    def reset(self) -> None:
        with self._lock:
            self._last.clear()
