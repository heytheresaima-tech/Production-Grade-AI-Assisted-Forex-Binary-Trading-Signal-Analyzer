"""Thread bridge between the core EventBus and the Qt event loop.

Bus callbacks run on worker threads; Qt signals emitted here are delivered to
GUI objects (which live in the main thread) through queued connections, so no
widget is ever touched from a worker.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, Signal

from binary_bot.core.event_bus import Event, EventBus, Topics


class QtBridge(QObject):
    """Re-emits selected bus topics as Qt signals."""

    signal_published = Signal(object)
    signal_suppressed = Signal(object)
    symbol_state = Signal(object)
    mt5_state = Signal(object)
    health_changed = Signal(object)
    boundary = Signal(object)
    app_error = Signal(object)

    def __init__(self, bus: EventBus, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._bus = bus
        self._subscriptions: list[Any] = []
        self._subscribe(Topics.SIGNAL_PUBLISHED, self.signal_published)
        self._subscribe(Topics.SIGNAL_SUPPRESSED, self.signal_suppressed)
        self._subscribe(Topics.SYMBOL_STATE, self.symbol_state)
        self._subscribe(Topics.MT5_STATE, self.mt5_state)
        self._subscribe(Topics.HEALTH_CHANGED, self.health_changed)
        self._subscribe(Topics.SYNC_BOUNDARY, self.boundary)
        self._subscribe(Topics.APP_ERROR, self.app_error)

    def _subscribe(self, topic: str, signal: Signal) -> None:
        def handler(event: Event) -> None:
            signal.emit(event.payload)

        self._subscriptions.append(self._bus.subscribe(topic, handler))

    def detach(self) -> None:
        for unsubscribe in self._subscriptions:
            unsubscribe()
        self._subscriptions.clear()
