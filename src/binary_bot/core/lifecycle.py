"""Application lifecycle states and a minimal service protocol."""

from __future__ import annotations

from enum import StrEnum
from typing import Protocol, runtime_checkable


class ServiceState(StrEnum):
    """Lifecycle state shared by the application and its services."""

    CREATED = "created"
    STARTING = "starting"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FAILED = "failed"

    @property
    def is_active(self) -> bool:
        return self in (ServiceState.RUNNING, ServiceState.PAUSED)


@runtime_checkable
class Service(Protocol):
    """Anything with an explicit start/stop lifecycle."""

    def start(self) -> None: ...

    def stop(self, *, timeout: float = 5.0) -> None: ...
