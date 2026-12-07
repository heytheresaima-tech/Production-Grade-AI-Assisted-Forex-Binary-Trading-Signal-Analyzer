"""Outcome resolution for published signals.

A signal is resolved on the MT5 reference feed: the entry is the first observed
bid after the candle opened; the exit is the close of that same one-minute
candle. Binary platforms quote their own prices, so outcomes recorded here are
explicitly *reference-feed* outcomes and are tagged with ``source='mt5'``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from binary_bot.data.models import BarSeries
from binary_bot.signals.models import Signal
from binary_bot.storage.repositories import SignalRepository
from binary_bot.utils.logging import get_logger
from binary_bot.utils.timeutil import ensure_utc

MINUTE = timedelta(seconds=60)


@dataclass(frozen=True, slots=True)
class ResolutionResult:
    signal_id: str
    outcome: str
    exit_price: float | None
    price_move: float | None


class OutcomeResolver:
    """Resolves matured signals from bar data."""

    def __init__(self, repository: SignalRepository, *, max_age_hours: int = 48) -> None:
        self.repository = repository
        self.max_age_hours = max_age_hours
        self._log = get_logger("signal")

    def resolve(self, signal: Signal, bars: BarSeries) -> ResolutionResult | None:
        """Resolve one signal against bars; ``None`` when data is not available."""
        boundary = ensure_utc(signal.candle_open_utc)
        boundary_epoch = int(boundary.timestamp())
        index = bars.index_of(boundary_epoch)
        if index is None:
            return None
        close = float(bars.close[index])
        entry = float(signal.entry_price)
        move = close - entry
        if abs(move) < 1e-12:
            outcome = "tie"
        elif signal.direction.value == "CALL":
            outcome = "win" if move > 0 else "loss"
        else:
            outcome = "win" if move < 0 else "loss"
        return ResolutionResult(signal.id, outcome, close, move)

    def resolve_pending(
        self, bars_by_symbol: dict[str, BarSeries], *, source: str = "mt5"
    ) -> list[ResolutionResult]:
        results: list[ResolutionResult] = []
        for signal in self.repository.unresolved(limit=200):
            bars = bars_by_symbol.get(signal.symbol)
            if bars is None:
                continue
            result = self.resolve(signal, bars)
            if result is None:
                continue
            try:
                self.repository.record_outcome(
                    result.signal_id,
                    outcome=result.outcome,
                    exit_price=result.exit_price,
                    price_move=result.price_move,
                    source=source,
                    notes=f"reference-feed outcome ({source} candle close vs first observed bid)",
                )
            except Exception:
                self._log.exception("failed to record outcome for %s", signal.id)
                continue
            results.append(result)
        if results:
            self._log.info("Resolved %d signal outcome(s)", len(results))
        return results

    def summary(self) -> dict[str, Any]:
        return self.repository.outcome_summary()


def resolve_against_frame(signal: Signal, frame: Any) -> ResolutionResult | None:
    """Resolve using a pandas frame indexed by UTC timestamps (research helper)."""
    import pandas as pd

    boundary = ensure_utc(signal.candle_open_utc)
    if boundary not in frame.index:
        return None
    close = float(frame.loc[boundary, "close"])
    entry = float(signal.entry_price)
    move = close - entry
    if abs(move) < 1e-12:
        outcome = "tie"
    elif signal.direction.value == "CALL":
        outcome = "win" if move > 0 else "loss"
    else:
        outcome = "win" if move < 0 else "loss"
    del pd
    return ResolutionResult(signal.id, outcome, close, move)
