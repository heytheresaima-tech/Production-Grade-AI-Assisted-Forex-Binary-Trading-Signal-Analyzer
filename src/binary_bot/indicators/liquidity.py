"""Level-based behaviour primitives.

Terminology note (also documented in ``docs/STRATEGIES.md``): MT5 retail Forex
feeds carry *tick volume*, not centralised exchange volume. Nothing here claims
to observe institutional order flow, hidden liquidity or "smart money". These
functions describe objectively measurable price behaviour around objectively
identifiable levels — swings, previous session extremes and equal highs/lows.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

__all__ = [
    "EqualLevel",
    "SessionExtremes",
    "detect_equal_levels",
    "distance_to_level",
    "session_extremes",
]


@dataclass(frozen=True, slots=True)
class EqualLevel:
    """Two or more swing prices within tolerance ("equal highs/lows")."""

    price: float
    kind: str
    indices: tuple[int, ...]
    confirmed_index: int


@dataclass(frozen=True, slots=True)
class SessionExtremes:
    """High/low of the previous trading day (UTC-based definition)."""

    high: float
    low: float
    day_epoch: int


def _as_float(values: np.ndarray) -> np.ndarray:
    return np.asarray(values, dtype=np.float64)


def detect_equal_levels(
    swings: list,  # list[Swing] - kept duck-typed to avoid a circular import
    *,
    tolerance_ratio: float = 0.15,
    atr_value: float | None = None,
) -> list[EqualLevel]:
    """Find clusters of swing prices within ``tolerance_ratio * ATR``.

    ``tolerance_ratio`` is expressed in ATR units so the tolerance adapts to
    volatility instead of being a fixed number of pips.
    """
    if not swings:
        return []
    prices = np.asarray([swing.price for swing in swings], dtype=np.float64)
    if atr_value is None or atr_value <= 0:
        tolerance = float(np.std(prices)) * tolerance_ratio if len(prices) > 1 else 0.0
    else:
        tolerance = float(atr_value) * tolerance_ratio
    levels: list[EqualLevel] = []
    used: set[int] = set()
    for index, swing in enumerate(swings):
        if index in used:
            continue
        cluster = [index]
        for other_index in range(index + 1, len(swings)):
            if other_index in used:
                continue
            if (
                abs(swings[other_index].price - swing.price) <= tolerance
                and swings[other_index].kind == swing.kind
            ):
                cluster.append(other_index)
        if len(cluster) < 2:
            continue
        used.update(cluster)
        members = [swings[i] for i in cluster]
        levels.append(
            EqualLevel(
                price=float(np.mean([member.price for member in members])),
                kind=swing.kind,
                indices=tuple(member.index for member in members),
                confirmed_index=max(member.confirmed_index for member in members),
            )
        )
    return levels


def distance_to_level(price: float, level: float, atr_value: float) -> float:
    """Signed distance from ``price`` to ``level`` in ATR units."""
    if atr_value <= 0:
        return 0.0
    return (price - level) / atr_value


def session_extremes(
    high: np.ndarray,
    low: np.ndarray,
    time_utc: np.ndarray,
) -> SessionExtremes | None:
    """Previous-day high/low, computed in UTC (documented, not broker-local)."""
    highs = _as_float(high)
    lows = _as_float(low)
    times = np.asarray(time_utc, dtype=np.int64)
    if len(times) == 0:
        return None
    current_day = int(times[-1]) // 86_400 * 86_400
    mask = (times < current_day) & (times >= current_day - 86_400)
    if not np.any(mask):
        return None
    return SessionExtremes(
        high=float(np.max(highs[mask])),
        low=float(np.min(lows[mask])),
        day_epoch=current_day,
    )
