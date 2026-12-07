"""Signal domain models.

A *candidate* is a prepared, not-yet-published idea. A *signal* is the final,
timestamped, reproducible record. A *suppression* explains why a candidate was
never published — missing reasons are treated as bugs, not as normal operation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import uuid4

from binary_bot.strategies.types import (
    Direction,
    MarketRegime,
    StrategyEvaluation,
)
from binary_bot.utils.timeutil import ensure_utc, utc_now

EXPIRY_SECONDS = 60


class SignalStatus:
    PUBLISHED = "published"
    SUPPRESSED = "suppressed"
    PENDING = "pending"


class SuppressionReason(StrEnum):
    """Machine-readable reasons a candidate was not published."""

    DATA_QUALITY = "data_quality"
    INSUFFICIENT_HISTORY = "insufficient_history"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    ANALYSIS_PENDING = "analysis_pending"
    CONFLICT = "conflict"
    REGIME_UNSUITABLE = "regime_unsuitable"
    DUPLICATE = "duplicate"
    STALE_TICK = "stale_tick"
    NO_ENTRY_TICK = "no_entry_tick"
    LATE_PUBLICATION = "late_publication"
    CLOCK_DRIFT = "clock_drift"
    BOUNDARY_UNCONFIRMED = "boundary_unconfirmed"
    COOLDOWN = "cooldown"
    PAUSED = "paused"
    STORAGE_FAILURE = "storage_failure"

    @property
    def label(self) -> str:
        return {
            SuppressionReason.DATA_QUALITY: "data quality gate failed",
            SuppressionReason.INSUFFICIENT_HISTORY: "not enough completed candles",
            SuppressionReason.INSUFFICIENT_EVIDENCE: "insufficient strategy agreement",
            SuppressionReason.ANALYSIS_PENDING: "analysis for the candle had not finished",
            SuppressionReason.CONFLICT: "material directional conflict",
            SuppressionReason.REGIME_UNSUITABLE: "market regime unsuitable",
            SuppressionReason.DUPLICATE: "a signal already exists for this candle",
            SuppressionReason.STALE_TICK: "entry tick too old",
            SuppressionReason.NO_ENTRY_TICK: "no opening tick observed for the new candle",
            SuppressionReason.LATE_PUBLICATION: "publication latency exceeded the limit",
            SuppressionReason.CLOCK_DRIFT: "broker/local clock drift too large",
            SuppressionReason.BOUNDARY_UNCONFIRMED: "new M1 candle not confirmed",
            SuppressionReason.COOLDOWN: "cooldown after the previous signal",
            SuppressionReason.PAUSED: "signal eligibility suspended",
            SuppressionReason.STORAGE_FAILURE: "signal could not be stored",
        }[self]


@dataclass(frozen=True, slots=True)
class ConsensusResult:
    """Reliability-weighted agreement of the strategy set."""

    direction: Direction
    score: float
    conflict_ratio: float
    agreeing: tuple[str, ...] = ()
    opposing: tuple[str, ...] = ()
    neutral: tuple[str, ...] = ()
    support_weight: float = 0.0
    oppose_weight: float = 0.0
    total_weight: float = 0.0
    reasons: tuple[str, ...] = ()

    @property
    def agreeing_count(self) -> int:
        return len(self.agreeing)

    @property
    def has_direction(self) -> bool:
        return self.direction is not Direction.NEUTRAL

    def to_dict(self) -> dict[str, Any]:
        return {
            "direction": self.direction.value,
            "score": round(self.score, 4),
            "conflict_ratio": round(self.conflict_ratio, 4),
            "agreeing": list(self.agreeing),
            "opposing": list(self.opposing),
            "neutral": list(self.neutral),
            "support_weight": round(self.support_weight, 4),
            "oppose_weight": round(self.oppose_weight, 4),
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True, slots=True)
class SignalCandidate:
    """Prepared signal awaiting the candle boundary."""

    symbol: str
    direction: Direction
    consensus: ConsensusResult
    evaluations: tuple[StrategyEvaluation, ...]
    regime: MarketRegime
    bar_time_utc: datetime
    bar_close: float
    prepared_at: datetime
    trigger_strategy: str
    supporting_strategies: tuple[str, ...]
    strength: float
    explanation: str
    data_quality_issues: tuple[str, ...] = ()
    spread_points: float | None = None

    @property
    def candle_epoch(self) -> int:
        return int(ensure_utc(self.bar_time_utc).timestamp())

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "direction": self.direction.value,
            "regime": self.regime.value,
            "bar_time_utc": self.bar_time_utc.isoformat(),
            "bar_close": self.bar_close,
            "strength": round(self.strength, 4),
            "trigger_strategy": self.trigger_strategy,
            "supporting_strategies": list(self.supporting_strategies),
            "explanation": self.explanation,
            "consensus": self.consensus.to_dict(),
            "prepared_at_utc": self.prepared_at.isoformat(),
        }


@dataclass(frozen=True, slots=True)
class Signal:
    """A published, immutable signal record."""

    id: str
    symbol: str
    direction: Direction
    candle_open_utc: datetime
    entry_price: float
    entry_time_utc: datetime
    expiry_time_utc: datetime
    boundary_utc: datetime
    observed_at_utc: datetime
    published_at_utc: datetime
    publication_latency_s: float
    trigger_strategy: str
    supporting_strategies: tuple[str, ...]
    strength: float
    consensus_score: float
    conflict_ratio: float
    regime: str
    data_quality: str
    explanation: str
    evidence: tuple[StrategyEvaluation, ...] = ()
    data_mode: str = "mt5"
    status: str = SignalStatus.PUBLISHED
    suppression_reason: str | None = None
    suppression_detail: str | None = None
    broker_symbol: str | None = None
    spread_points: float | None = None
    created_at: datetime = field(default_factory=utc_now)

    @property
    def is_published(self) -> bool:
        return self.status == SignalStatus.PUBLISHED

    @property
    def expiry_seconds(self) -> float:
        return (ensure_utc(self.expiry_time_utc) - ensure_utc(self.entry_time_utc)).total_seconds()

    def to_row(self) -> dict[str, Any]:
        import json

        return {
            "id": self.id,
            "symbol": self.symbol,
            "direction": self.direction.value,
            "candle_open_utc": ensure_utc(self.candle_open_utc).isoformat(),
            "entry_price": self.entry_price,
            "entry_time_utc": ensure_utc(self.entry_time_utc).isoformat(),
            "expiry_time_utc": ensure_utc(self.expiry_time_utc).isoformat(),
            "boundary_utc": ensure_utc(self.boundary_utc).isoformat(),
            "observed_at_utc": ensure_utc(self.observed_at_utc).isoformat(),
            "published_at_utc": ensure_utc(self.published_at_utc).isoformat(),
            "publication_latency_s": self.publication_latency_s,
            "trigger_strategy": self.trigger_strategy,
            "supporting_strategies": json.dumps(list(self.supporting_strategies)),
            "strength": self.strength,
            "consensus_score": self.consensus_score,
            "conflict_ratio": self.conflict_ratio,
            "regime": self.regime,
            "data_quality": self.data_quality,
            "explanation": self.explanation,
            "data_mode": self.data_mode,
            "status": self.status,
            "suppression_reason": self.suppression_reason,
            "suppression_detail": self.suppression_detail,
            "broker_symbol": self.broker_symbol,
            "spread_points": self.spread_points,
            "created_at_utc": ensure_utc(self.created_at).isoformat(),
        }

    def to_dict(self) -> dict[str, Any]:
        payload = self.to_row()
        payload["evidence"] = [evaluation.to_dict() for evaluation in self.evidence]
        return payload

    def short_reason(self) -> str:
        if self.suppression_reason:
            return f"{self.symbol} {self.candle_open_utc:%H:%M} suppressed: {self.suppression_reason}"
        return f"{self.symbol} {self.direction.value} @ {self.entry_price:.5f}"


@dataclass(frozen=True, slots=True)
class Suppression:
    """Recorded reason why no signal was published for a candle."""

    symbol: str
    candle_open_utc: datetime
    reason: SuppressionReason
    detail: str
    at_utc: datetime = field(default_factory=utc_now)
    direction: Direction | None = None
    candidate: SignalCandidate | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "candle_open_utc": ensure_utc(self.candle_open_utc).isoformat(),
            "reason": self.reason.value,
            "message": self.reason.label,
            "detail": self.detail,
            "at_utc": ensure_utc(self.at_utc).isoformat(),
            "direction": self.direction.value if self.direction else None,
        }


def new_signal_id() -> str:
    """Time-ordered, collision-resistant signal identifier."""
    return f"sig_{uuid4().hex[:20]}"


def expiry_from(entry_time: datetime, seconds: int = EXPIRY_SECONDS) -> datetime:
    return ensure_utc(entry_time) + timedelta(seconds=seconds)
