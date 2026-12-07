"""Performance arithmetic: ties, Wilson intervals, break-even, streaks."""

from __future__ import annotations

from datetime import timedelta

import pytest
from tests.conftest import BASE_TIME

from binary_bot.research.performance import (
    compute_performance,
    summarise_outcome_counts,
)


def row(outcome: str, *, index: int = 0, symbol: str = "EURUSD", strategy: str = "momentum"):
    return {
        "symbol": symbol,
        "direction": "CALL",
        "trigger_strategy": strategy,
        "regime": "trending_up",
        "strength": 0.7,
        "published_at_utc": (BASE_TIME + timedelta(minutes=index)).isoformat(),
        "outcome": outcome,
    }


def test_empty_input_is_not_a_claim() -> None:
    summary = compute_performance([], payout_ratio=0.85)
    assert summary.total_signals == 0
    assert summary.win_rate is None
    assert summary.edge is None
    assert summary.win_rate_ci is None
    assert summary.breakeven_win_rate == pytest.approx(1 / 1.85)


def test_ties_are_excluded_from_the_win_rate() -> None:
    rows = [row("win")] * 6 + [row("loss")] * 3 + [row("tie")] * 5
    summary = compute_performance(rows, payout_ratio=0.85)
    assert summary.wins == 6 and summary.losses == 3 and summary.ties == 5
    assert summary.win_rate == pytest.approx(6 / 9)
    assert summary.resolved == 14


def test_unresolved_rows_do_not_count_as_losses() -> None:
    rows = [row("win"), {"symbol": "EURUSD", "direction": "CALL", "outcome": "unresolved"}]
    summary = compute_performance(rows, payout_ratio=0.85, unresolved=7)
    assert summary.win_rate == pytest.approx(1.0)
    assert summary.unresolved == 7
    assert summary.total_signals >= 2


def test_wilson_interval_requires_minimum_sample() -> None:
    few = compute_performance([row("win")] * 9, payout_ratio=0.85)
    assert few.win_rate_ci is None
    many = compute_performance([row("win")] * 5 + [row("loss")] * 5, payout_ratio=0.85)
    assert many.win_rate_ci is not None
    low, high = many.win_rate_ci
    assert low < 0.5 < high


def test_edge_and_expectancy_match_definitions() -> None:
    payout = 0.85
    rows = [row("win")] * 6 + [row("loss")] * 4
    summary = compute_performance(rows, payout_ratio=payout)
    assert summary.edge == pytest.approx(0.6 - 1 / (1 + payout))
    assert summary.expectancy == pytest.approx(0.6 * payout - 0.4)


def test_losing_streak_is_computed_chronologically() -> None:
    outcomes = ["win", "loss", "loss", "loss", "win", "loss"]
    rows = [row(outcome, index=i) for i, outcome in enumerate(outcomes)]
    summary = compute_performance(rows, payout_ratio=0.85)
    assert summary.max_losing_streak == 3


def test_rows_are_sorted_before_streak_calculation() -> None:
    rows = [row("loss", index=2), row("win", index=0), row("loss", index=1)]
    summary = compute_performance(rows, payout_ratio=0.85)
    assert summary.max_losing_streak == 2


def test_groupings_are_reported() -> None:
    rows = [
        row("win", index=0, symbol="EURUSD", strategy="momentum"),
        row("loss", index=1, symbol="GBPUSD", strategy="structure"),
        row("win", index=2, symbol="EURUSD", strategy="structure"),
    ]
    summary = compute_performance(rows, payout_ratio=0.85)
    assert set(summary.by_symbol) == {"EURUSD", "GBPUSD"}
    assert summary.by_symbol["EURUSD"].signals == 2
    assert summary.by_strategy["structure"].signals == 2
    assert summary.by_regime["trending_up"].signals == 3


def test_meaningful_flag_communicates_small_samples() -> None:
    small = compute_performance([row("win")] * 12, payout_ratio=0.85, min_sample=100)
    assert not small.statistically_meaningful
    assert small.sample_warning


def test_summarise_outcome_counts_maps_keys() -> None:
    summary = summarise_outcome_counts({"win": 10, "loss": 10, "tie": 2, "unresolved": 5}, payout_ratio=0.85)
    assert summary["wins"] == 10 and summary["losses"] == 10
    assert summary["win_rate"] == pytest.approx(0.5)
    assert summary["breakeven_win_rate"] == pytest.approx(1 / 1.85)


def test_subgroup_win_rates_do_not_mix_symbols() -> None:
    rows = [row("win", index=0, symbol="EURUSD"), row("loss", index=1, symbol="GBPUSD")]
    summary = compute_performance(rows, payout_ratio=0.85)
    assert summary.by_symbol["EURUSD"].win_rate == pytest.approx(1.0)
    assert summary.by_symbol["GBPUSD"].win_rate == pytest.approx(0.0)
