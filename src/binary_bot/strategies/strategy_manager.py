"""Strategy registry and orchestration."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from binary_bot.core.exceptions import StrategyError
from binary_bot.data.models import BarSeries
from binary_bot.strategies.base import Strategy
from binary_bot.strategies.liquidity_strategy import LiquidityStrategy
from binary_bot.strategies.momentum_strategy import MomentumStrategy
from binary_bot.strategies.statistical_strategy import StatisticalStrategy
from binary_bot.strategies.structure_strategy import StructureStrategy
from binary_bot.strategies.types import (
    Direction,
    MarketContext,
    MarketRegime,
    RegimeAssessment,
    StrategyEvaluation,
    StrategyParams,
)
from binary_bot.strategies.volatility_strategy import VolatilityStrategy
from binary_bot.utils.logging import get_logger

REGISTRY: dict[str, type[Strategy]] = {
    "structure": StructureStrategy,
    "momentum": MomentumStrategy,
    "volatility": VolatilityStrategy,
    "liquidity": LiquidityStrategy,
    "statistical": StatisticalStrategy,
}

STRATEGY_ORDER: tuple[str, ...] = (
    "structure",
    "momentum",
    "volatility",
    "liquidity",
    "statistical",
)


@dataclass(frozen=True, slots=True)
class StrategySet:
    """All evaluations for one symbol at one decision bar."""

    symbol: str
    bar_time_utc: Any
    regime: RegimeAssessment
    evaluations: tuple[StrategyEvaluation, ...]
    data_quality_ok: bool = True

    @property
    def actionable(self) -> tuple[StrategyEvaluation, ...]:
        return tuple(item for item in self.evaluations if item.actionable)

    def for_strategy(self, strategy_id: str) -> StrategyEvaluation | None:
        for evaluation in self.evaluations:
            if evaluation.strategy_id == strategy_id:
                return evaluation
        return None

    def directions(self) -> dict[str, int]:
        counts = {Direction.CALL.value: 0, Direction.PUT.value: 0, Direction.NEUTRAL.value: 0}
        for evaluation in self.evaluations:
            counts[evaluation.direction.value] += 1
        return counts


class StrategyManager:
    """Owns strategy instances and evaluates them against a market context."""

    def __init__(
        self,
        *,
        params: StrategyParams | None = None,
        enabled: Sequence[str] | None = None,
        weights: dict[str, float] | None = None,
    ) -> None:
        self.params = params or StrategyParams()
        enabled_ids = tuple(enabled) if enabled is not None else STRATEGY_ORDER
        unknown = set(enabled_ids) - set(REGISTRY)
        if unknown:
            raise StrategyError(f"Unknown strategies requested: {sorted(unknown)}")
        self._strategies: dict[str, Strategy] = {
            name: REGISTRY[name]() for name in STRATEGY_ORDER if name in enabled_ids
        }
        self.weights = dict(weights or {})
        self._log = get_logger("strategy")

    # ------------------------------------------------------------------ engine
    @property
    def strategy_ids(self) -> tuple[str, ...]:
        return tuple(name for name in STRATEGY_ORDER if name in self._strategies)

    def get(self, strategy_id: str) -> Strategy | None:
        return self._strategies.get(strategy_id)

    def weight(self, strategy_id: str) -> float:
        return float(self.weights.get(strategy_id, 1.0))

    def metadata(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for name in STRATEGY_ORDER:
            strategy = self._strategies.get(name)
            if strategy is None:
                continue
            meta = strategy.metadata
            meta["enabled"] = True
            meta["weight"] = self.weight(name)
            rows.append(meta)
        for name in STRATEGY_ORDER:
            if name in self._strategies:
                continue
            klass = REGISTRY[name]
            rows.append(
                {
                    "strategy_id": klass.strategy_id,
                    "display_name": klass.display_name,
                    "summary": klass.summary,
                    "min_bars": klass.min_bars,
                    "production_ready": klass.production_ready,
                    "enabled": False,
                    "weight": self.weight(name),
                }
            )
        return rows

    def build_context(
        self,
        symbol: str,
        bars: BarSeries,
        *,
        point: float,
        digits: int,
        spread_points: float | None,
        data_quality_ok: bool = True,
    ) -> MarketContext:
        return MarketContext(
            symbol=symbol,
            bars=bars,
            params=self.params,
            point=point,
            digits=digits,
            spread_points=spread_points,
            data_quality_ok=data_quality_ok,
        )

    def regime_assessment(self, context: MarketContext) -> RegimeAssessment:
        engine = self._strategies.get("volatility")
        if isinstance(engine, VolatilityStrategy):
            return engine.assess_regime(context)
        return VolatilityStrategy().assess_regime(context)

    def evaluate(self, context: MarketContext) -> StrategySet:
        """Evaluate every enabled strategy, isolating per-strategy failures."""
        regime = self.regime_assessment(context)
        evaluations: list[StrategyEvaluation] = []
        for name in self.strategy_ids:
            strategy = self._strategies[name]
            try:
                evaluation = strategy.evaluate(context)
            except Exception as exc:
                self._log.exception("strategy %s failed for %s", name, context.symbol)
                evaluation = StrategyEvaluation(
                    strategy_id=name,
                    symbol=context.symbol,
                    direction=Direction.NEUTRAL,
                    strength=0.0,
                    reasons=(f"error: {exc}",),
                    invalidators=(),
                    conditions={"error": type(exc).__name__},
                    evaluated_at=context.decision_time_utc,
                    bar_time_utc=context.decision_time_utc,
                    abstain_reason="strategy_error",
                    regime=regime.regime,
                )
            if evaluation.regime is None:
                evaluation = replace(evaluation, regime=regime.regime)
            evaluations.append(evaluation)
        return StrategySet(
            symbol=context.symbol,
            bar_time_utc=context.decision_time_utc,
            regime=regime,
            evaluations=tuple(evaluations),
            data_quality_ok=context.data_quality_ok,
        )


def strategy_catalog() -> list[dict[str, Any]]:
    """Static catalogue for documentation and the GUI."""
    catalog: list[dict[str, Any]] = []
    for name in STRATEGY_ORDER:
        klass = REGISTRY[name]
        catalog.append(
            {
                "strategy_id": klass.strategy_id,
                "display_name": klass.display_name,
                "summary": klass.summary,
                "min_bars": klass.min_bars,
                "production_ready": klass.production_ready,
            }
        )
    return catalog


def empty_strategy_set(symbol: str, whole_bars: MarketContext | None = None) -> StrategySet:
    """Neutral placeholder used by the GUI before the first evaluation."""
    from datetime import UTC, datetime

    timestamp = whole_bars.decision_time_utc if whole_bars is not None else datetime.now(tz=UTC)
    return StrategySet(
        symbol=symbol,
        bar_time_utc=timestamp,
        regime=RegimeAssessment(
            regime=MarketRegime.UNSUITABLE,
            atr=0.0,
            atr_ratio=0.0,
            bb_width=0.0,
            adx_value=0.0,
            realized_volatility=0.0,
            tradeable=False,
            reasons=("no evaluation yet",),
        ),
        evaluations=(),
        data_quality_ok=False,
    )
