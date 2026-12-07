"""Thread-safe publish/subscribe bus.

Subscribers are invoked outside the registry lock so that a slow or failing
subscriber cannot deadlock publishers. Exceptions raised by subscribers are
captured and reported to an error handler (never silently swallowed).
"""

from __future__ import annotations

import logging
import threading
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

Handler = Callable[["Event"], None]


@dataclass(frozen=True, slots=True)
class Event:
    """A single event travelling through the bus."""

    topic: str
    payload: Any = None
    created_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))

    def __str__(self) -> str:  # pragma: no cover - debugging aid
        return f"Event({self.topic})"


class EventBus:
    """Synchronous, thread-safe topic bus."""

    def __init__(self, *, on_error: Callable[[Event, BaseException], None] | None = None) -> None:
        self._lock = threading.RLock()
        self._subscribers: dict[str, list[Handler]] = defaultdict(list)
        self._on_error = on_error
        self._published = 0
        self._failures = 0

    def subscribe(self, topic: str, handler: Handler) -> Callable[[], None]:
        """Register ``handler`` for ``topic``; returns an unsubscribe callable."""
        with self._lock:
            self._subscribers[topic].append(handler)

        def unsubscribe() -> None:
            self.unsubscribe(topic, handler)

        return unsubscribe

    def unsubscribe(self, topic: str, handler: Handler) -> None:
        with self._lock:
            handlers = self._subscribers.get(topic)
            if not handlers:
                return
            try:
                handlers.remove(handler)
            except ValueError:
                return
            if not handlers:
                self._subscribers.pop(topic, None)

    def publish(self, topic: str, payload: Any = None) -> Event:
        """Publish an event to all current subscribers."""
        event = Event(topic=topic, payload=payload)
        with self._lock:
            handlers = tuple(self._subscribers.get(topic, ()))
            wildcard = tuple(self._subscribers.get("*", ()))
            self._published += 1
        for handler in handlers + wildcard:
            try:
                handler(event)
            except Exception as exc:
                self._failures += 1
                logger.exception("event handler failed for topic %s", topic)
                if self._on_error is not None:
                    try:
                        self._on_error(event, exc)
                    except Exception:  # pragma: no cover - error handler must not raise
                        logger.exception("event bus error handler failed")
        return event

    def clear(self) -> None:
        with self._lock:
            self._subscribers.clear()

    @property
    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "published": self._published,
                "failures": self._failures,
                "topics": len(self._subscribers),
            }


# Canonical topic names (avoid string typos at call sites).
class Topics:
    """Topic constants."""

    APP_STARTING = "app.starting"
    APP_READY = "app.ready"
    APP_STOPPING = "app.stopping"
    APP_STOPPED = "app.stopped"
    APP_ERROR = "app.error"

    MT5_STATE = "mt5.state"
    MT5_DIAGNOSTIC = "mt5.diagnostic"

    TICK = "market.tick"
    CANDLE_CLOSED = "market.candle_closed"
    SYMBOL_STATE = "market.symbol_state"

    SYNC_BOUNDARY = "sync.boundary"
    SYNC_DEGRADED = "sync.degraded"

    STRATEGY_EVALUATED = "strategy.evaluated"

    SIGNAL_PUBLISHED = "signal.published"
    SIGNAL_SUPPRESSED = "signal.suppressed"

    HEALTH_CHANGED = "health.changed"
    LOG_RECORD = "log.record"
    METRICS_UPDATED = "metrics.updated"
    SETTINGS_CHANGED = "settings.changed"


TOPICS: tuple[str, ...] = tuple(
    value for name, value in vars(Topics).items() if name.isupper() and isinstance(value, str)
)
