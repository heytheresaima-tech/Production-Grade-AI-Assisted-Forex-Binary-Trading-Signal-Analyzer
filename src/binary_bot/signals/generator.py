"""Candidate generation: strategy evaluations -> prepared signal candidates."""

from __future__ import annotations

from dataclasses import dataclass

from binary_bot.signals.conflict_resolver import ConflictPolicy, ConflictResolver, explain
from binary_bot.signals.models import ConsensusResult, SignalCandidate
from binary_bot.strategies.strategy_manager import StrategySet
from binary_bot.strategies.types import Direction, MarketContext
from binary_bot.utils.timeutil import utc_now


@dataclass(frozen=True, slots=True)
class CandidateOutcome:
    """Candidate plus the consensus that produced it."""

    candidate: SignalCandidate | None
    consensus: ConsensusResult
    policy: ConflictPolicy

    @property
    def has_candidate(self) -> bool:
        return self.candidate is not None


class CandidateGenerator:
    """Turns a :class:`StrategySet` into a :class:`SignalCandidate`."""

    def __init__(
        self,
        resolver: ConflictResolver,
        policy: ConflictPolicy | None = None,
        *,
        research_only_strategies: tuple[str, ...] = ("statistical",),
    ) -> None:
        self.resolver = resolver
        self.policy = policy or ConflictPolicy()
        self.research_only = frozenset(research_only_strategies)

    def generate(self, strategy_set: StrategySet, context: MarketContext) -> CandidateOutcome:
        consensus = self.resolver.resolve(strategy_set)
        if not consensus.has_direction:
            return CandidateOutcome(None, consensus, self.policy)
        if consensus.agreeing_count < self.policy.min_agreeing:
            return CandidateOutcome(None, consensus, self.policy)
        if consensus.score < self.policy.min_score:
            return CandidateOutcome(None, consensus, self.policy)
        if consensus.conflict_ratio > self.policy.max_conflict_ratio:
            return CandidateOutcome(None, consensus, self.policy)

        actionable = [e for e in strategy_set.evaluations if e.actionable]
        evidence = self._research_only_evidence(consensus, actionable)
        if evidence is not None:
            return CandidateOutcome(None, consensus, self.policy)

        trigger = consensus.agreeing[0] if consensus.agreeing else actionable[0].strategy_id
        supporting = tuple(name for name in consensus.agreeing if name != trigger)
        strength = min(1.0, consensus.score * 0.7 + self._average_strength(actionable) * 0.3)
        candidate = SignalCandidate(
            symbol=context.symbol,
            direction=consensus.direction,
            consensus=consensus,
            evaluations=tuple(actionable),
            regime=strategy_set.regime.regime,
            bar_time_utc=context.decision_time_utc,
            bar_close=context.price,
            prepared_at=utc_now(),
            trigger_strategy=trigger,
            supporting_strategies=supporting,
            strength=strength,
            explanation=explain(consensus, strategy_set),
            data_quality_issues=(
                () if (context.data_quality_ok and strategy_set.data_quality_ok) else ("data_quality",)
            ),
            spread_points=context.spread_points,
        )
        return CandidateOutcome(candidate, consensus, self.policy)

    def _research_only_evidence(
        self,
        consensus: ConsensusResult,
        actionable: list,
    ) -> str | None:
        """Return a veto reason when the only evidence is research-only."""
        agreeing = set(consensus.agreeing)
        if not agreeing:
            return "no_agreeing_engine"
        if agreeing <= self.research_only:
            return "only_research_only_engines_agree"
        counts = [e for e in actionable if e.strategy_id not in self.research_only]
        if not counts:
            return "no_production_engine_agrees"
        return None

    @staticmethod
    def _average_strength(actionable: list) -> float:
        if not actionable:
            return 0.0
        relevant = [e.strength for e in actionable if e.direction is not Direction.NEUTRAL]
        return sum(relevant) / len(relevant) if relevant else 0.0
