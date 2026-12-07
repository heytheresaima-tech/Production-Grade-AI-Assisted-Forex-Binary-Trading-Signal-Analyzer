"""Pre-publication gates.

Every gate returns a machine-readable :class:`Suppression` so the GUI can answer
"why is there no signal?" with a specific reason.
"""

from __future__ import annotations

from dataclasses import dataclass

from binary_bot.signals.models import SignalCandidate, Suppression, SuppressionReason
from binary_bot.strategies.strategy_manager import StrategySet
from binary_bot.utils.timeutil import utc_now


def _regime_detail(strategy_set: StrategySet) -> str:
    reasons = ", ".join(strategy_set.regime.reasons) or "unsuitable"
    return f"{strategy_set.regime.regime.value}: {reasons}"


@dataclass(frozen=True, slots=True)
class ValidationOutcome:
    """Result of running all gates."""

    accepted: bool
    suppressions: tuple[Suppression, ...] = ()

    @property
    def reason(self) -> str:
        return self.suppressions[0].reason.value if self.suppressions else "accepted"

    @property
    def detail(self) -> str:
        return "; ".join(f"{item.reason.value}: {item.detail}" for item in self.suppressions)


class SignalValidator:
    """Applies data-quality, evidence and regime gates to candidates."""

    def __init__(
        self,
        *,
        min_agreeing: int = 2,
        min_score: float = 0.45,
        max_conflict_ratio: float = 0.55,
        require_tradeable_regime: bool = True,
    ) -> None:
        self.min_agreeing = min_agreeing
        self.min_score = min_score
        self.max_conflict_ratio = max_conflict_ratio
        self.require_tradeable_regime = require_tradeable_regime

    def validate(
        self,
        candidate: SignalCandidate | None,
        strategy_set: StrategySet,
        *,
        data_quality_ok: bool,
        data_quality_detail: str = "",
        insufficient_history: bool = False,
        at=None,
    ) -> ValidationOutcome:
        timestamp = at or utc_now()
        suppressions: list[Suppression] = []
        candle = strategy_set.bar_time_utc

        def suppress(reason: SuppressionReason, detail: str) -> None:
            suppressions.append(
                Suppression(
                    symbol=strategy_set.symbol,
                    candle_open_utc=candle,
                    reason=reason,
                    detail=detail,
                    at_utc=timestamp,
                    direction=candidate.direction if candidate else None,
                    candidate=candidate,
                )
            )

        if insufficient_history:
            suppress(
                SuppressionReason.INSUFFICIENT_HISTORY,
                "session history shorter than the minimum window",
            )
        if not data_quality_ok:
            suppress(SuppressionReason.DATA_QUALITY, data_quality_detail or "data quality gate failed")

        if candidate is None:
            if suppressions:
                return ValidationOutcome(False, tuple(suppressions))
            # Explain the most informative rejection reason available.
            if self.require_tradeable_regime and not strategy_set.regime.tradeable:
                suppress(
                    SuppressionReason.REGIME_UNSUITABLE,
                    _regime_detail(strategy_set),
                )
            else:
                suppress(
                    SuppressionReason.INSUFFICIENT_EVIDENCE,
                    "no strategy consensus reached the configured thresholds",
                )
            return ValidationOutcome(False, tuple(suppressions))

        consensus = candidate.consensus
        if self.require_tradeable_regime and not strategy_set.regime.tradeable:
            suppress(
                SuppressionReason.REGIME_UNSUITABLE,
                _regime_detail(strategy_set),
            )
        if consensus.agreeing_count < self.min_agreeing:
            suppress(
                SuppressionReason.INSUFFICIENT_EVIDENCE,
                f"{consensus.agreeing_count} agreeing engine(s) < {self.min_agreeing}",
            )
        if consensus.score < self.min_score:
            suppress(
                SuppressionReason.INSUFFICIENT_EVIDENCE,
                f"consensus score {consensus.score:.2f} < {self.min_score:.2f}",
            )
        if consensus.conflict_ratio > self.max_conflict_ratio:
            suppress(
                SuppressionReason.CONFLICT,
                f"opposing weight {consensus.conflict_ratio:.0%} exceeds {self.max_conflict_ratio:.0%} "
                f"({', '.join(consensus.opposing)})",
            )
        return ValidationOutcome(not suppressions, tuple(suppressions))
