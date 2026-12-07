"""Consensus maths, candidate generation, validation and duplicate guards."""

from __future__ import annotations

import pytest
from tests.conftest import (
    BASE_TIME,
    build_candidate,
    make_consensus,
    make_context,
    make_evaluation,
    make_regime,
    make_set,
)

from binary_bot.signals.conflict_resolver import (
    NEUTRAL_PENALTY,
    ConflictPolicy,
    ConflictResolver,
)
from binary_bot.signals.deduplicator import CooldownTracker, DuplicateGuard
from binary_bot.signals.generator import CandidateGenerator
from binary_bot.signals.validator import SignalValidator
from binary_bot.strategies.types import Direction, MarketRegime


def test_weights_and_neutral_penalty_are_applied_exactly() -> None:
    resolver = ConflictResolver({"structure": 1.2, "momentum": 1.0, "liquidity": 1.0})
    evaluations = (
        make_evaluation("structure", direction=Direction.CALL, strength=0.8),
        make_evaluation("momentum", direction=Direction.CALL, strength=0.6),
        make_evaluation("liquidity", direction=Direction.NEUTRAL, strength=0.0, abstain="thin"),
    )
    consensus = resolver.resolve(make_set(evaluations))
    support = 1.2 * 0.8 + 1.0 * 0.6
    neutral = 1.0
    assert consensus.direction is Direction.CALL
    assert consensus.support_weight == pytest.approx(support)
    assert consensus.score == pytest.approx(support / (support + NEUTRAL_PENALTY * neutral))
    assert consensus.conflict_ratio == 0.0
    assert consensus.agreeing == ("structure", "momentum")


def test_conflict_ratio_uses_opposing_weight() -> None:
    resolver = ConflictResolver()
    evaluations = (
        make_evaluation("structure", direction=Direction.CALL, strength=0.9),
        make_evaluation("momentum", direction=Direction.PUT, strength=0.3),
    )
    consensus = resolver.resolve(make_set(evaluations))
    assert consensus.direction is Direction.CALL
    assert consensus.conflict_ratio == pytest.approx(0.3 / (0.9 + 0.3))
    assert consensus.opposing == ("momentum",)


def test_equal_weights_are_neutral_not_arbitrary() -> None:
    resolver = ConflictResolver()
    evaluations = (
        make_evaluation("structure", direction=Direction.CALL, strength=0.5),
        make_evaluation("momentum", direction=Direction.PUT, strength=0.5),
    )
    consensus = resolver.resolve(make_set(evaluations))
    assert consensus.direction is Direction.NEUTRAL
    assert consensus.agreeing == ()


def test_research_only_single_evidence_is_vetoed() -> None:
    generator = CandidateGenerator(ConflictResolver())
    evaluations = (
        make_evaluation("statistical", direction=Direction.CALL, strength=0.9),
        make_evaluation("structure", direction=Direction.NEUTRAL, strength=0.0, abstain="flat"),
        make_evaluation("momentum", direction=Direction.NEUTRAL, strength=0.0, abstain="flat"),
    )
    outcome = generator.generate(make_set(evaluations), make_context())
    assert outcome.candidate is None


def test_generator_requires_two_agreeing_engines() -> None:
    generator = CandidateGenerator(ConflictResolver(), ConflictPolicy(min_agreeing=2))
    evaluations = (make_evaluation("structure", direction=Direction.CALL, strength=0.9),)
    assert generator.generate(make_set(evaluations), make_context()).candidate is None


def test_generator_applies_score_and_conflict_thresholds() -> None:
    policy = ConflictPolicy(min_agreeing=2, min_score=0.95, max_conflict_ratio=0.1)
    generator = CandidateGenerator(ConflictResolver(), policy)
    evaluations = (
        make_evaluation("structure", direction=Direction.CALL, strength=0.6),
        make_evaluation("momentum", direction=Direction.PUT, strength=0.4),
    )
    assert generator.generate(make_set(evaluations), make_context()).candidate is None


def test_candidate_fields_are_auditable() -> None:
    candidate, strategy_set = build_candidate(direction=Direction.CALL, strength=0.8)
    assert candidate.symbol == "EURUSD"
    assert candidate.direction is Direction.CALL
    assert candidate.trigger_strategy in {"structure", "momentum"}
    assert set(candidate.supporting_strategies).issubset({"structure", "momentum"})
    assert 0.0 < candidate.strength <= 1.0
    assert candidate.bar_time_utc == strategy_set.bar_time_utc
    assert candidate.explanation
    assert candidate.regime in set(MarketRegime)


def test_validator_explains_missing_history_and_quality() -> None:
    strategy_set = make_set(())
    validator = SignalValidator()
    outcome = validator.validate(None, strategy_set, data_quality_ok=False, insufficient_history=True)
    reasons = {item.reason.value for item in outcome.suppressions}
    assert {"insufficient_history", "data_quality"} <= reasons
    assert not outcome.accepted


def test_validator_flags_unsuitable_regime() -> None:
    strategy_set = make_set((), regime=make_regime(tradeable=False))
    outcome = SignalValidator().validate(None, strategy_set, data_quality_ok=True)
    assert [item.reason.value for item in outcome.suppressions] == ["regime_unsuitable"]


def test_validator_reports_insufficient_evidence_without_candidate() -> None:
    outcome = SignalValidator().validate(None, make_set(()), data_quality_ok=True)
    assert outcome.suppressions[0].reason.value == "insufficient_evidence"
    assert "thresholds" in outcome.suppressions[0].detail


def test_validator_rejects_low_agreement_even_with_candidate() -> None:
    candidate, strategy_set = build_candidate()
    object.__setattr__(candidate, "consensus", make_consensus(agreeing=("structure",), score=0.9))
    outcome = SignalValidator(min_agreeing=2).validate(candidate, strategy_set, data_quality_ok=True)
    assert any(item.reason.value == "insufficient_evidence" for item in outcome.suppressions)


def test_validator_accepts_a_sound_candidate() -> None:
    candidate, strategy_set = build_candidate()
    outcome = SignalValidator().validate(candidate, strategy_set, data_quality_ok=True)
    assert outcome.accepted
    assert not outcome.suppressions


def test_duplicate_guard_is_per_symbol_and_candle() -> None:
    guard = DuplicateGuard()
    epoch = int(BASE_TIME.timestamp())
    assert not guard.is_duplicate("EURUSD", epoch)
    assert guard.register("EURUSD", epoch)
    assert guard.is_duplicate("EURUSD", epoch)
    assert not guard.is_duplicate("GBPUSD", epoch)
    assert not guard.register("EURUSD", epoch)


def test_cooldown_blocks_configured_number_of_candles() -> None:
    tracker = CooldownTracker(cooldown_candles=2)
    epoch = int(BASE_TIME.timestamp())
    tracker.mark("EURUSD", epoch)
    assert tracker.is_in_cooldown("EURUSD", epoch + 60)
    assert tracker.is_in_cooldown("EURUSD", epoch + 120)
    assert not tracker.is_in_cooldown("EURUSD", epoch + 180)
    assert not tracker.is_in_cooldown("GBPUSD", epoch + 60)


def test_generator_respects_data_quality_flag() -> None:
    evaluations = (
        make_evaluation("structure", direction=Direction.CALL, strength=0.9),
        make_evaluation("momentum", direction=Direction.CALL, strength=0.8),
    )
    strategy_set = make_set(evaluations, data_quality_ok=False)
    outcome = CandidateGenerator(ConflictResolver()).generate(strategy_set, make_context())
    assert outcome.candidate is not None
    assert outcome.candidate.data_quality_issues == ("data_quality",)
    # ... and the validator then refuses it.
    validation = SignalValidator().validate(
        outcome.candidate, strategy_set, data_quality_ok=False, data_quality_detail="stale"
    )
    assert not validation.accepted


def test_bar_time_is_minute_aligned_and_comes_from_the_data() -> None:
    candidate, strategy_set = build_candidate()
    assert candidate.bar_time_utc == strategy_set.bar_time_utc
    assert candidate.candle_epoch % 60 == 0
    assert candidate.candle_epoch == int(strategy_set.bar_time_utc.timestamp())
