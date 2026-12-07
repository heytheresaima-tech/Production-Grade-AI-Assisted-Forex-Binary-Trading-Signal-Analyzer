"""Final publication step: timing gates, dedup, persistence, events.

Publication is the only place where a candidate becomes a signal, and it is the
only place that decides the entry price and expiry. If any precondition is not
met the candidate is suppressed with a reason — never published late-and-relabelled,
never published with a guessed price.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from binary_bot.core.event_bus import EventBus, Topics
from binary_bot.data.models import DataQuality, Tick
from binary_bot.signals.deduplicator import CooldownTracker, DuplicateGuard
from binary_bot.signals.models import (
    EXPIRY_SECONDS,
    Signal,
    SignalCandidate,
    SignalStatus,
    Suppression,
    SuppressionReason,
    expiry_from,
    new_signal_id,
)
from binary_bot.strategies.strategy_manager import StrategySet
from binary_bot.utils.logging import get_logger
from binary_bot.utils.timeutil import ensure_utc, utc_now


class SignalWriter(Protocol):
    """Persistence interface used by the publisher (implemented in storage)."""

    def insert_signal(self, signal: Signal) -> bool:
        """Persist; return False when an identical (symbol, candle) already exists."""

    def signal_exists(self, symbol: str, candle_open_utc: datetime) -> bool: ...


@dataclass(frozen=True, slots=True)
class PublicationRequest:
    """Everything needed to publish (or refuse to publish) one candidate."""

    candidate: SignalCandidate
    strategy_set: StrategySet
    data_quality: DataQuality
    boundary_utc: datetime
    observed_at: datetime
    published_at: datetime
    entry_tick: Tick | None
    data_mode: str = "mt5"
    broker_symbol: str | None = None
    clock_drift_s: float = 0.0
    paused: bool = False
    pause_reason: str = "signal eligibility suspended"


@dataclass(frozen=True, slots=True)
class PublicationResult:
    """Outcome of a publication attempt."""

    signal: Signal | None = None
    suppression: Suppression | None = None

    @property
    def published(self) -> bool:
        return self.signal is not None

    @property
    def reason(self) -> str | None:
        return self.suppression.reason.value if self.suppression else None


class SignalPublisher:
    """Validates timing/duplication and persists signals."""

    def __init__(
        self,
        *,
        writer: SignalWriter,
        guard: DuplicateGuard | None = None,
        cooldown: CooldownTracker | None = None,
        max_latency_s: float = 3.0,
        max_tick_age_s: float = 5.0,
        max_drift_s: float = 2.0,
        bus: EventBus | None = None,
        clock=None,
    ) -> None:
        self.writer = writer
        self.guard = guard or DuplicateGuard()
        self.cooldown = cooldown or CooldownTracker(0)
        self.max_latency_s = max_latency_s
        self.max_tick_age_s = max_tick_age_s
        self.max_drift_s = max_drift_s
        self.bus = bus
        self._clock = clock
        self._log = get_logger("signal")

    # ------------------------------------------------------------------ helpers
    def _now(self) -> datetime:
        return self._clock.now_utc() if self._clock is not None else utc_now()

    def _suppress(
        self,
        request: PublicationRequest,
        reason: SuppressionReason,
        detail: str,
    ) -> PublicationResult:
        suppression = Suppression(
            symbol=request.candidate.symbol,
            candle_open_utc=ensure_utc(request.boundary_utc),
            reason=reason,
            detail=detail,
            at_utc=self._now(),
            direction=request.candidate.direction,
            candidate=request.candidate,
        )
        routine = reason in (
            SuppressionReason.DATA_QUALITY,
            SuppressionReason.PAUSED,
            SuppressionReason.INSUFFICIENT_EVIDENCE,
            SuppressionReason.DUPLICATE,
            SuppressionReason.ANALYSIS_PENDING,
            SuppressionReason.NO_ENTRY_TICK,
        )
        log = self._log.debug if routine else self._log.info
        log(
            "signal suppressed: %s %s",
            reason.value,
            detail,
            extra={
                "symbol": request.candidate.symbol,
                "extra_fields": {
                    "reason": reason.value,
                    "candle_open_utc": ensure_utc(request.boundary_utc).isoformat(),
                },
            },
        )
        if self.bus is not None:
            self.bus.publish(Topics.SIGNAL_SUPPRESSED, suppression)
        return PublicationResult(None, suppression)

    # ----------------------------------------------------------------- publish
    def publish(self, request: PublicationRequest) -> PublicationResult:
        candidate = request.candidate
        boundary = ensure_utc(request.boundary_utc)
        observed_at = ensure_utc(request.observed_at)
        published_at = ensure_utc(request.published_at)
        candle_epoch = int(boundary.timestamp())

        if request.paused:
            return self._suppress(request, SuppressionReason.PAUSED, request.pause_reason)
        if observed_at < boundary:
            return self._suppress(
                request,
                SuppressionReason.BOUNDARY_UNCONFIRMED,
                f"boundary {boundary:%H:%M:%S}Z not yet observed at {observed_at:%H:%M:%S}Z",
            )
        if request.entry_tick is None:
            return self._suppress(
                request,
                SuppressionReason.NO_ENTRY_TICK,
                "no opening tick observed for the new candle; price is never fabricated",
            )
        tick = request.entry_tick
        if not tick.is_valid():
            return self._suppress(request, SuppressionReason.STALE_TICK, "entry tick is not a valid quote")
        tick_age = (published_at - ensure_utc(tick.time_utc)).total_seconds()
        if tick_age > self.max_tick_age_s:
            return self._suppress(
                request,
                SuppressionReason.STALE_TICK,
                f"entry tick is {tick_age:.1f}s old (limit {self.max_tick_age_s:.1f}s)",
            )
        if abs(request.clock_drift_s) > self.max_drift_s:
            return self._suppress(
                request,
                SuppressionReason.CLOCK_DRIFT,
                f"broker/local clock drift {request.clock_drift_s:+.2f}s exceeds {self.max_drift_s:.2f}s",
            )
        latency = max(0.0, (published_at - boundary).total_seconds())
        if latency > self.max_latency_s:
            return self._suppress(
                request,
                SuppressionReason.LATE_PUBLICATION,
                f"publication latency {latency:.2f}s exceeds {self.max_latency_s:.2f}s",
            )
        if self.cooldown.is_in_cooldown(candidate.symbol, candle_epoch):
            return self._suppress(request, SuppressionReason.COOLDOWN, "cooldown after the previous signal")
        if self.guard.is_duplicate(candidate.symbol, candle_epoch):
            self.guard.note_suppressed()
            return self._suppress(request, SuppressionReason.DUPLICATE, "candle already published")
        try:
            if self.writer.signal_exists(candidate.symbol, boundary):
                self.guard.register(candidate.symbol, candle_epoch)
                self.guard.note_suppressed()
                return self._suppress(request, SuppressionReason.DUPLICATE, "candle already stored")
        except Exception as exc:
            self._log.exception("duplicate check failed for %s", candidate.symbol)
            return self._suppress(
                request, SuppressionReason.STORAGE_FAILURE, f"duplicate check failed: {exc}"
            )

        signal = Signal(
            id=new_signal_id(),
            symbol=candidate.symbol,
            direction=candidate.direction,
            candle_open_utc=boundary,
            # Reference entry is the mid of the first observed quote after the
            # candle opened. Using one side of the book (bid or ask) against a
            # mid close would add a systematic half-spread loss to one
            # direction; the platform's own strike is still different.
            entry_price=float(tick.mid),
            entry_time_utc=boundary,
            expiry_time_utc=expiry_from(boundary, EXPIRY_SECONDS),
            boundary_utc=boundary,
            observed_at_utc=observed_at,
            published_at_utc=published_at,
            publication_latency_s=latency,
            trigger_strategy=candidate.trigger_strategy,
            supporting_strategies=candidate.supporting_strategies,
            strength=candidate.strength,
            consensus_score=candidate.consensus.score,
            conflict_ratio=candidate.consensus.conflict_ratio,
            regime=candidate.regime.value,
            data_quality="ok" if request.data_quality.healthy else request.data_quality.reason,
            explanation=candidate.explanation,
            evidence=candidate.evaluations,
            data_mode=request.data_mode,
            status=SignalStatus.PUBLISHED,
            broker_symbol=request.broker_symbol,
            spread_points=float(request.data_quality.spread_points or 0.0) or None,
        )
        try:
            stored = self.writer.insert_signal(signal)
        except Exception as exc:
            self._log.exception("signal insert failed for %s", candidate.symbol)
            return self._suppress(request, SuppressionReason.STORAGE_FAILURE, f"insert failed: {exc}")
        if not stored:
            self.guard.register(candidate.symbol, candle_epoch)
            self.guard.note_suppressed()
            return self._suppress(
                request, SuppressionReason.DUPLICATE, "unique constraint on (symbol, candle)"
            )

        self.guard.register(candidate.symbol, candle_epoch)
        self.cooldown.mark(candidate.symbol, candle_epoch)
        self._log.info(
            "%s %s published for %s @ %.5f (latency %.2fs)",
            signal.symbol,
            signal.direction.value,
            f"{signal.candle_open_utc:%H:%M}Z",
            signal.entry_price,
            signal.publication_latency_s,
            extra={
                "symbol": signal.symbol,
                "signal_id": signal.id,
                "latency_ms": round(signal.publication_latency_s * 1000, 1),
            },
        )
        if self.bus is not None:
            self.bus.publish(Topics.SIGNAL_PUBLISHED, signal)
        return PublicationResult(signal, None)

    def record_suppressions(self, suppressions: tuple[Suppression, ...]) -> None:
        """Re-emit pre-publication gate failures for the GUI/diagnostic stream."""
        if self.bus is None:
            return
        for suppression in suppressions:
            self.bus.publish(Topics.SIGNAL_SUPPRESSED, suppression)
