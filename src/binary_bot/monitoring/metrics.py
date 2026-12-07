"""Lightweight counters and gauges for the status bar and diagnostics."""

from __future__ import annotations

import threading
from typing import Any

from binary_bot.synchronization.latency_monitor import LatencyMonitor


class Metrics:
    """Thread-safe counters that never block the hot path."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, int] = {}
        self._gauges: dict[str, float] = {}
        self.publication_latency = LatencyMonitor()
        self.analysis_latency = LatencyMonitor()

    def increment(self, name: str, amount: int = 1) -> None:
        with self._lock:
            self._counters[name] = self._counters.get(name, 0) + amount

    def set_gauge(self, name: str, value: float) -> None:
        with self._lock:
            self._gauges[name] = float(value)

    def counter(self, name: str) -> int:
        with self._lock:
            return self._counters.get(name, 0)

    def gauge(self, name: str) -> float:
        with self._lock:
            return self._gauges.get(name, 0.0)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            counters = dict(self._counters)
            gauges = dict(self._gauges)
        publication = self.publication_latency.stats()
        analysis = self.analysis_latency.stats()
        return {
            "counters": counters,
            "gauges": gauges,
            "publication_latency": {
                "count": publication.count,
                "mean_s": round(publication.mean_s, 3),
                "p50_s": round(publication.p50_s, 3),
                "p95_s": round(publication.p95_s, 3),
                "max_s": round(publication.max_s, 3),
                "last_s": round(publication.last_s, 3) if publication.last_s is not None else None,
            },
            "analysis_latency": {
                "count": analysis.count,
                "mean_ms": round(analysis.mean_s * 1000, 1),
                "p95_ms": round(analysis.p95_s * 1000, 1),
                "max_ms": round(analysis.max_s * 1000, 1),
            },
        }

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
            self._gauges.clear()
        self.publication_latency.reset()
        self.analysis_latency.reset()
