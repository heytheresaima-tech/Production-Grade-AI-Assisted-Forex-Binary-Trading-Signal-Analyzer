"""Component health registry.

Health is reported per component (mt5, feed, scheduler, analysis, storage, gui)
so the header can show one honest badge and the diagnostics page can show the
exact component that is degraded.
"""

from __future__ import annotations

import threading
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from binary_bot.utils.timeutil import utc_now


class HealthState(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"
    ERROR = "error"
    UNKNOWN = "unknown"

    @property
    def severity(self) -> int:
        """Ordering used to collapse component states into one overall state."""
        return _SEVERITY[self]


_SEVERITY = {HealthState.OK: 0, HealthState.UNKNOWN: 1, HealthState.DEGRADED: 2, HealthState.ERROR: 3}


@dataclass(frozen=True, slots=True)
class HealthStatus:
    component: str
    state: HealthState = HealthState.UNKNOWN
    detail: str = ""
    updated_at: datetime = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "component": self.component,
            "state": self.state.value,
            "detail": self.detail,
            "updated_at_utc": self.updated_at.isoformat(),
        }


class HealthRegistry:
    """Thread-safe collection of component health states."""

    def __init__(self, components: tuple[str, ...] = ()) -> None:
        self._lock = threading.RLock()
        self._statuses: dict[str, HealthStatus] = {
            component: HealthStatus(component=component) for component in components
        }
        self._listeners: list[Any] = []

    def register(self, component: str) -> None:
        with self._lock:
            self._statuses.setdefault(component, HealthStatus(component=component))

    def update(self, component: str, state: HealthState, detail: str = "") -> HealthStatus:
        with self._lock:
            previous = self._statuses.get(component)
            status = HealthStatus(component=component, state=state, detail=detail)
            self._statuses[component] = status
            changed = previous is None or previous.state != state or previous.detail != detail
            listeners = tuple(self._listeners)
        if changed:
            for listener in listeners:
                with suppress(Exception):
                    listener(status)
        return status

    def status(self, component: str) -> HealthStatus:
        with self._lock:
            return self._statuses.get(component, HealthStatus(component=component))

    def overall(self) -> HealthStatus:
        with self._lock:
            statuses = list(self._statuses.values())
        if not statuses:
            return HealthStatus(component="application")
        worst = max(statuses, key=lambda item: _SEVERITY[item.state])
        if worst.state is HealthState.OK:
            return HealthStatus(component="application", state=HealthState.OK, detail="all systems nominal")
        return HealthStatus(
            component="application",
            state=worst.state,
            detail=f"{worst.component}: {worst.detail}" if worst.detail else worst.component,
        )

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            statuses = {name: status.to_dict() for name, status in sorted(self._statuses.items())}
        overall = self.overall()
        return {
            "overall": overall.state.value,
            "detail": overall.detail,
            "components": statuses,
        }

    def add_listener(self, listener: Any) -> None:
        with self._lock:
            self._listeners.append(listener)
