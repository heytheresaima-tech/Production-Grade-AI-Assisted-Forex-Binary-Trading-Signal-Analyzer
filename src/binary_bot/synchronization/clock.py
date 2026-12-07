"""Injectable clock.

Wall-clock access is never scattered through the codebase: every component that
needs the time receives a :class:`Clock`. Tests use :class:`ManualClock`, which
also lets us simulate a Windows clock jump.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Protocol, runtime_checkable

from binary_bot.utils.timeutil import ensure_utc, utc_now


@runtime_checkable
class Clock(Protocol):
    """Minimal clock interface."""

    def now_utc(self) -> datetime: ...

    def monotonic(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...


class SystemClock:
    """Real system clock."""

    __slots__ = ()

    def now_utc(self) -> datetime:
        return utc_now()

    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


class ManualClock:
    """Deterministic clock for tests."""

    def __init__(self, start: datetime | None = None) -> None:
        self._now = ensure_utc(start) if start is not None else utc_now()
        self._monotonic = 0.0
        self.sleeps: list[float] = []

    def now_utc(self) -> datetime:
        return self._now

    def monotonic(self) -> float:
        return self._monotonic

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.advance(seconds)

    def advance(self, seconds: float) -> None:
        from datetime import timedelta

        self._now = self._now + timedelta(seconds=seconds)
        self._monotonic += seconds

    def set(self, value: datetime) -> None:
        """Jump the clock (simulates a user or NTP clock change)."""
        self._now = ensure_utc(value)

    def jump(self, seconds: float) -> None:
        from datetime import timedelta

        self._now = self._now + timedelta(seconds=seconds)
