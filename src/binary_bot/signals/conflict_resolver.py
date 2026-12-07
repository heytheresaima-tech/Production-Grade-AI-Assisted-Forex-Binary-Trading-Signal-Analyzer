"""Directional conflict resolution.

Counting votes is not enough: a high-reliability engine that is strongly
convinced should outweigh a weak, marginal one. The resolver combines strategy
reliability weights with the strength each engine reports, and penalises
neutral participation so that "two engines weakly agree while three abstain"
does not look like consensus.

Definitions (documented in ``docs/STRATEGIES.md``)
--------------------------------------------------
``support_weight``  = Σ weight_i · strength_i over actionable CALL (or PUT) engines
``oppose_weight``   = Σ weight_i · strength_i over actionable engines of the opposite side
``neutral_weight``  = Σ weight_i over enabled engines that abstained
``score``           = support / (support + oppose + 0.35 · neutral_weight)
``conflict_ratio``  = oppose / (support + oppose)   (0 when there is no opposition)

A candidate is only accepted when all of the following hold:

* at least ``min_agreeing`` independent engines agree,
* ``score >= min_score``,
* ``conflict_ratio <= max_conflict_ratio``,
* no engine is the sole evidence when it is flagged research-only.
"""

from __future__ import annotations

from dataclasses import dataclass

from binary_bot.signals.models import ConsensusResult
from binary_bot.strategies.strategy_manager import StrategySet
from binary_bot.strategies.types import Direction

NEUTRAL_PENALTY = 0.35


@dataclass(frozen=True, slots=True)
class ConflictPolicy:
    """Thresholds for consensus acceptance."""

    min_agreeing: int = 2
    min_score: float = 0.45
    max_conflict_ratio: float = 0.55

    def to_dict(self) -> dict[str, float | int]:
        return {
            "min_agreeing": self.min_agreeing,
            "min_score": self.min_score,
            "max_conflict_ratio": self.max_conflict_ratio,
        }


class ConflictResolver:
    """Computes the reliability-weighted consensus for a strategy set."""

    def __init__(self, weights: dict[str, float] | None = None) -> None:
        self._weights = dict(weights or {})

    def weight_for(self, strategy_id: str) -> float:
        return float(self._weights.get(strategy_id, 1.0))

    def resolve(self, strategy_set: StrategySet) -> ConsensusResult:
        call_weight = 0.0
        put_weight = 0.0
        neutral_weight = 0.0
        agreeing: list[str] = []
        opposing: list[str] = []
        neutral: list[str] = []
        strengths: dict[str, float] = {}

        for evaluation in strategy_set.evaluations:
            weight = self.weight_for(evaluation.strategy_id)
            strengths[evaluation.strategy_id] = evaluation.strength
            if evaluation.actionable and evaluation.direction is Direction.CALL:
                call_weight += weight * evaluation.strength
                agreeing.append(evaluation.strategy_id)
            elif evaluation.actionable and evaluation.direction is Direction.PUT:
                put_weight += weight * evaluation.strength
            else:
                neutral_weight += weight
                neutral.append(evaluation.strategy_id)

        call_names = [
            evaluation.strategy_id
            for evaluation in strategy_set.evaluations
            if evaluation.actionable
            and evaluation.direction is Direction.CALL
            and strengths.get(evaluation.strategy_id, 0.0) > 0.0
        ]
        put_names = [
            evaluation.strategy_id
            for evaluation in strategy_set.evaluations
            if evaluation.actionable
            and evaluation.direction is Direction.PUT
            and strengths.get(evaluation.strategy_id, 0.0) > 0.0
        ]

        if call_weight > put_weight:
            direction = Direction.CALL
            support, oppose = call_weight, put_weight
            agreeing, opposing = call_names, put_names
        elif put_weight > call_weight:
            direction = Direction.PUT
            support, oppose = put_weight, call_weight
            agreeing, opposing = put_names, call_names
        else:
            direction = Direction.NEUTRAL
            support = oppose = 0.0
            agreeing, opposing = [], call_names + put_names

        agreeing = sorted(agreeing, key=lambda name: -strengths.get(name, 0.0))

        denominator = support + oppose + NEUTRAL_PENALTY * neutral_weight
        score = support / denominator if denominator > 0 else 0.0
        conflict_ratio = oppose / (support + oppose) if (support + oppose) > 0 else 0.0
        total_weight = call_weight + put_weight + neutral_weight
        reasons: list[str] = []
        if direction is Direction.NEUTRAL:
            reasons.append("no actionable directional evidence")
        else:
            reasons.append(
                f"{direction.value}: {len(agreeing)} engine(s) agree, weighted support {support:.2f}"
            )
            if opposing:
                reasons.append(f"opposition from {', '.join(opposing)} (conflict {conflict_ratio:.0%})")

        return ConsensusResult(
            direction=direction,
            score=float(min(1.0, score)),
            conflict_ratio=float(min(1.0, conflict_ratio)),
            agreeing=tuple(agreeing),
            opposing=tuple(opposing),
            neutral=tuple(sorted(neutral)),
            support_weight=support,
            oppose_weight=oppose,
            total_weight=total_weight,
            reasons=tuple(reasons),
        )


def explain(consensus: ConsensusResult, strategy_set: StrategySet) -> str:
    """Build a human-readable explanation from real evaluation evidence."""
    if consensus.direction is Direction.NEUTRAL:
        return "No directional consensus across the enabled strategies."
    parts: list[str] = []
    for name in consensus.agreeing:
        evaluation = strategy_set.for_strategy(name)
        if evaluation is None or not evaluation.reasons:
            continue
        parts.append(f"{name}: {evaluation.reasons[0]}")
        if len(parts) >= 3:
            break
    direction = consensus.direction.value
    regime = strategy_set.regime.regime.label.lower()
    joined = "; ".join(parts) if parts else "weighted strategy agreement"
    return f"{direction} — {joined}. Regime: {regime}. Weighted consensus {consensus.score:.2f}."
