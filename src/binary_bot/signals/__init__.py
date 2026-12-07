"""Signal generation and validation pipeline.

The submodules are intentionally imported lazily: ``binary_bot.gui`` imports
this package during start-up, while ``signals.publisher`` imports the storage
layer. Eager imports here would create a cycle that only shows up in packaged
builds, so the frequently used public names are resolved on first access.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "ConsensusResult",
    "PublicationResult",
    "Signal",
    "SignalCandidate",
    "SignalPublisher",
    "SignalValidator",
    "SuppressionReason",
    "conflict_resolver",
    "deduplicator",
    "generator",
    "models",
    "publisher",
    "validator",
]

_LAZY = {
    "ConsensusResult": "models",
    "Signal": "models",
    "SignalCandidate": "models",
    "SuppressionReason": "models",
    "SignalPublisher": "publisher",
    "PublicationResult": "publisher",
    "SignalValidator": "validator",
}


def __getattr__(name: str) -> Any:
    module_name = _LAZY.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    module = import_module(f"{__name__}.{module_name}")
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
