"""Broker-clock to UTC conversion.

MetaTrader 5 timestamps come from the *trade server*, whose clock is usually
UTC+2/+3 and unrelated to the Windows clock. Signals must be aligned to true
UTC, so the offset is measured continuously:

``offset = broker_epoch - local_utc_epoch``

A tick produced at broker time ``T`` observed by us at UTC time ``T + latency``
yields an offset estimate inflated by the tick latency (typically < 1 s). The
median of recent samples is robust to that jitter; tick latency is separately
bounded by the freshness gate.
"""

from __future__ import annotations

import statistics
import threading
from collections import deque
from datetime import datetime

from binary_bot.utils.timeutil import ensure_utc, utc_now

DEFAULT_SAMPLE_SIZE = 120
MAX_REASONABLE_OFFSET_S = 14 * 3600.0


class TimeSync:
    """Smoothed broker-clock offset estimator."""

    def __init__(self, *, sample_size: int = DEFAULT_SAMPLE_SIZE) -> None:
        self._lock = threading.Lock()
        self._samples: deque[float] = deque(maxlen=sample_size)
        self._offset = 0.0
        self._synchronised = False
        self._drift = 0.0
        self._first_offset: float | None = None
        self._last_observation: datetime | None = None

    # ------------------------------------------------------------------ state
    @property
    def offset_seconds(self) -> float:
        with self._lock:
            return self._offset

    @property
    def synchronised(self) -> bool:
        with self._lock:
            return self._synchronised

    @property
    def drift_seconds(self) -> float:
        with self._lock:
            return self._drift

    @property
    def samples(self) -> int:
        with self._lock:
            return len(self._samples)

    @property
    def last_observation(self) -> datetime | None:
        with self._lock:
            return self._last_observation

    # -------------------------------------------------------------- ingestion
    def observe(self, broker_epoch: float, *, local_utc: datetime | None = None) -> float:
        """Record one observation and return the current offset estimate."""
        reference = ensure_utc(local_utc) if local_utc is not None else utc_now()
        sample = float(broker_epoch) - reference.timestamp()
        if abs(sample) > MAX_REASONABLE_OFFSET_S:
            # A broken timestamp (e.g. 1970) must not poison the estimator.
            return self.offset_seconds
        with self._lock:
            self._samples.append(sample)
            previous = self._offset
            self._offset = statistics.median(self._samples)
            if self._first_offset is None:
                self._first_offset = self._offset
            self._drift = self._offset - self._first_offset
            self._synchronised = len(self._samples) >= 5
            self._last_observation = reference
            del previous
            return self._offset

    def reset(self) -> None:
        with self._lock:
            self._samples.clear()
            self._offset = 0.0
            self._synchronised = False
            self._drift = 0.0
            self._first_offset = None
            self._last_observation = None

    # ------------------------------------------------------------ conversions
    def broker_to_utc_epoch(self, broker_epoch: float) -> int:
        """Convert a broker timestamp to a UTC epoch second."""
        return round(float(broker_epoch) - self.offset_seconds)

    def utc_to_broker_epoch(self, utc_epoch: float) -> int:
        return round(float(utc_epoch) + self.offset_seconds)

    def local_now_as_broker_epoch(self) -> int:
        return round(utc_now().timestamp() + self.offset_seconds)

    def drift_exceeds(self, tolerance_s: float) -> bool:
        return abs(self.drift_seconds) > tolerance_s

    def describe(self) -> dict[str, float | bool | None]:
        with self._lock:
            return {
                "offset_hours": round(self._offset / 3600.0, 3),
                "samples": len(self._samples),
                "synchronised": self._synchronised,
                "drift_seconds": round(self._drift, 3),
                "last_observation": self._last_observation.isoformat() if self._last_observation else None,
            }
