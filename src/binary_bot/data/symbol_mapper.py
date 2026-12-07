"""Broker symbol resolution.

Brokers decorate pair names: ``EURUSD.a``, ``EURUSDm``, ``EURUSD.raw``,
``EURUSD#``, ``EURUSD.pro``. Hardcoding a suffix breaks on the next broker, so
the mapper resolves against the terminal's real symbol list:

1. an explicit user mapping always wins (validated against availability);
2. an exact match is preferred;
3. otherwise a single unambiguous decorated match is accepted;
4. ambiguous or missing pairs are reported, never guessed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

#: Decorations commonly appended by brokers, used only for ranking/preview.
COMMON_SUFFIXES: tuple[str, ...] = (
    "",
    ".a",
    "m",
    ".raw",
    ".pro",
    ".ecn",
    ".std",
    "#",
    ".c",
    ".i",
    ".s",
    ".z",
    "_i",
    "-5",
    ".r",
)

_ALLOWED_DECORATION_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-#")


@dataclass(frozen=True, slots=True)
class SymbolResolution:
    """Outcome of resolving canonical pairs to broker symbols."""

    mapping: dict[str, str] = field(default_factory=dict)
    missing: tuple[str, ...] = ()
    ambiguous: dict[str, tuple[str, ...]] = field(default_factory=dict)
    explicit: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        return not self.missing and not self.ambiguous

    def broker_symbol(self, canonical: str) -> str | None:
        return self.mapping.get(canonical)

    def issues(self) -> list[str]:
        messages: list[str] = []
        for symbol in self.missing:
            messages.append(f"{symbol}: not offered by the connected broker")
        for symbol, candidates in self.ambiguous.items():
            messages.append(f"{symbol}: ambiguous broker symbols {sorted(candidates)}")
        return messages


def _decoration(candidate: str, canonical: str) -> str | None:
    """Return the decoration of ``candidate`` relative to ``canonical``."""
    upper = candidate.upper()
    if not upper.startswith(canonical):
        return None
    decoration = upper[len(canonical) :]
    if any(char not in _ALLOWED_DECORATION_CHARS for char in decoration):
        return None
    return decoration


def _rank(decoration: str) -> tuple[int, int, str]:
    lowered = decoration.lower()
    preference = COMMON_SUFFIXES.index(lowered) if lowered in COMMON_SUFFIXES else len(COMMON_SUFFIXES) + 10
    return (preference, len(decoration), lowered)


def map_symbols(
    available: Iterable[str],
    desired: Iterable[str],
    explicit: Mapping[str, str] | None = None,
) -> SymbolResolution:
    """Resolve canonical pair names against the broker's symbol list."""
    available_list = [symbol for symbol in available if symbol]
    upper_lookup = {symbol.upper(): symbol for symbol in available_list}
    explicit_map = {key.upper(): value for key, value in (explicit or {}).items()}
    mapping: dict[str, str] = {}
    missing: list[str] = []
    ambiguous: dict[str, tuple[str, ...]] = {}
    used_explicit: list[str] = []

    for canonical in (symbol.upper() for symbol in desired):
        if canonical in explicit_map:
            requested = explicit_map[canonical]
            if requested.upper() in upper_lookup:
                mapping[canonical] = upper_lookup[requested.upper()]
                used_explicit.append(canonical)
            else:
                missing.append(canonical)
            continue

        candidates: list[tuple[tuple[int, int, str], str]] = []
        for broker_symbol in available_list:
            decoration = _decoration(broker_symbol, canonical)
            if decoration is None:
                continue
            candidates.append((_rank(decoration), broker_symbol))
        if not candidates:
            missing.append(canonical)
            continue
        candidates.sort(key=lambda item: item[0])
        best_rank = candidates[0][0]
        best = [symbol for rank, symbol in candidates if rank[0] == best_rank[0] and rank[1] == best_rank[1]]
        if len(best) > 1:
            ambiguous[canonical] = tuple(sorted(best))
            continue
        mapping[canonical] = candidates[0][1]

    return SymbolResolution(
        mapping=mapping,
        missing=tuple(missing),
        ambiguous=ambiguous,
        explicit=tuple(used_explicit),
    )


def suggest_suffix(desired: str, available: Iterable[str]) -> str | None:
    """Return the most common decoration for a pair, for configuration hints."""
    canonical = desired.upper()
    decorations = [
        _decoration(symbol, canonical) for symbol in available if _decoration(symbol, canonical) is not None
    ]
    if not decorations:
        return None
    ranked = sorted(decorations, key=_rank)
    return ranked[0]
