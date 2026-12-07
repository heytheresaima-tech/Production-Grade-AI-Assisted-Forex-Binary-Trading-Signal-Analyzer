"""Strategy interface and shared helpers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, ClassVar

import numpy as np

from binary_bot.strategies.types import (
    Direction,
    MarketContext,
    MarketRegime,
    StrategyEvaluation,
)
from binary_bot.utils.timeutil import utc_now


class Strategy(ABC):
    """Base class for a directional strategy engine."""

    strategy_id: ClassVar[str] = "base"
    display_name: ClassVar[str] = "Base strategy"
    summary: ClassVar[str] = ""
    #: Minimum completed bars required before the engine can produce a verdict.
    min_bars: ClassVar[int] = 120
    #: Set to True only for engines whose backtest passed the acceptance gate.
    production_ready: ClassVar[bool] = False

    @abstractmethod
    def evaluate(self, context: MarketContext) -> StrategyEvaluation:
        """Return this strategy's verdict for ``context``."""

    # ----------------------------------------------------------------- helpers
    def _evaluation(
        self,
        context: MarketContext,
        *,
        direction: Direction,
        strength: float,
        reasons: list[str],
        conditions: dict[str, Any],
        invalidators: list[str] | None = None,
        abstain_reason: str | None = None,
        regime: MarketRegime | None = None,
    ) -> StrategyEvaluation:
        return StrategyEvaluation(
            strategy_id=self.strategy_id,
            symbol=context.symbol,
            direction=direction if abstain_reason is None else Direction.NEUTRAL,
            strength=0.0 if abstain_reason is not None else float(min(1.0, max(0.0, strength))),
            reasons=tuple(reasons),
            invalidators=tuple(invalidators or ()),
            conditions=conditions,
            evaluated_at=utc_now(),
            bar_time_utc=context.decision_time_utc,
            abstain_reason=abstain_reason,
            regime=regime,
        )

    def _abstain(
        self,
        context: MarketContext,
        reason: str,
        *,
        conditions: dict[str, Any] | None = None,
        regime: MarketRegime | None = None,
    ) -> StrategyEvaluation:
        return self._evaluation(
            context,
            direction=Direction.NEUTRAL,
            strength=0.0,
            reasons=[f"abstained: {reason}"],
            conditions=conditions or {},
            abstain_reason=reason,
            regime=regime,
        )

    @staticmethod
    def _finite(*values: float | None) -> bool:
        return all(value is not None and np.isfinite(value) for value in values)

    @staticmethod
    def _last(values: np.ndarray) -> float | None:
        for index in range(len(values) - 1, -1, -1):
            value = values[index]
            if value is not None and not np.isnan(value):
                return float(value)
        return None

    @staticmethod
    def _timestamp(context: MarketContext) -> datetime:
        return context.decision_time_utc

    @property
    def metadata(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "display_name": self.display_name,
            "summary": self.summary,
            "min_bars": self.min_bars,
            "production_ready": self.production_ready,
        }
