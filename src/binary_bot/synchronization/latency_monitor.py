"""Publication and processing latency measurement."""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from statistics import mean

DEFAULT_WINDOW = 500


@dataclass(frozen=True, slots=True)
class LatencyStats:
    count: int
    mean_s: float
    p50_s: float
    p95_s: float
    max_s: float
    last_s: float | None

    @classmethod
    def empty(cls) -> LatencyStats:
        return cls(count=0, mean_s=0.0, p50_s=0.0, p95_s=0.0, max_s=0.0, last_s=None)


def _percentile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = fraction * (len(sorted_values) - 1)
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = position - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


@dataclass
class LatencyMonitor:
    """Rolling latency statistics for the signal publication path."""

    window: int = DEFAULT_WINDOW
    _samples: deque[float] = field(default_factory=deque, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self) -> None:
        if self.window <= 0:
            raise ValueError("window must be positive")
        self._samples = deque(maxlen=self.window)

    def record(self, seconds: float) -> None:
        if seconds < 0:
            seconds = 0.0
        with self._lock:
            self._samples.append(float(seconds))

    def stats(self) -> LatencyStats:
        with self._lock:
            values = sorted(self._samples)
            last = self._samples[-1] if self._samples else None
        if not values:
            return LatencyStats.empty()
        return LatencyStats(
            count=len(values),
            mean_s=mean(values),
            p50_s=_percentile(values, 0.5),
            p95_s=_percentile(values, 0.95),
            max_s=values[-1],
            last_s=last,
        )

    def within_budget(self, budget_s: float) -> float:
        """Fraction of samples inside ``budget_s`` (0..1)."""
        with self._lock:
            values = list(self._samples)
        if not values:
            return 1.0
        return sum(1 for value in values if value <= budget_s) / len(values)

    def reset(self) -> None:
        with self._lock:
            self._samples.clear()
