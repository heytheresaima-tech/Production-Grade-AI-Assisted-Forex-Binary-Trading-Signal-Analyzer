"""Backtester semantics, walk-forward partitioning and the acceptance gate."""

from __future__ import annotations

import itertools
from datetime import timedelta

import pytest
from tests.conftest import BASE_TIME, build_series, trend_series

from binary_bot.research.backtester import (
    BacktestConfig,
    Backtester,
    Trade,
    dataset_fingerprint,
)
from binary_bot.research.calibration import calibration_table, is_ordered
from binary_bot.research.reporting import (
    AcceptanceCriteria,
    evaluate_acceptance,
    render_markdown,
)
from binary_bot.research.sensitivity import SensitivityResult, SensitivityVariant
from binary_bot.research.walk_forward import WalkForwardAnalyzer
from binary_bot.strategies.strategy_manager import StrategyManager
from binary_bot.strategies.types import Direction, MarketRegime

UTC = __import__("datetime").timezone.utc


@pytest.fixture(scope="module")
def backtest_result():
    series = {"EURUSD": trend_series(direction=1, bars=260, seed=21)}
    backtester = Backtester(StrategyManager())
    config = BacktestConfig(warmup_bars=200, min_history=200, min_agreeing=2, min_score=0.45)
    return backtester.run(series, config)


def make_trade(outcome: str, *, index: int, symbol: str = "EURUSD", strength: float = 0.7) -> Trade:
    return Trade(
        symbol=symbol,
        direction=Direction.CALL,
        decision_time_utc=BASE_TIME + timedelta(minutes=index - 1),
        entry_time_utc=BASE_TIME + timedelta(minutes=index),
        entry_price=1.1,
        exit_price=1.1004 if outcome == "win" else 1.0996,
        outcome=outcome,
        strength=strength,
        consensus_score=0.8,
        conflict_ratio=0.0,
        regime=MarketRegime.TRENDING_UP,
        trigger_strategy="structure",
        supporting=("momentum",),
        explanation="test",
    )


def test_backtest_produces_aligned_trades(backtest_result) -> None:
    assert backtest_result.trades
    for trade in backtest_result.trades:
        assert trade.entry_time_utc == trade.decision_time_utc + timedelta(minutes=1)
        expected = "win" if trade.exit_price > trade.entry_price else "loss"
        if trade.direction is Direction.PUT:
            expected = "win" if trade.exit_price < trade.entry_price else "loss"
        assert trade.outcome == expected


def test_backtest_metrics_are_consistent(backtest_result) -> None:
    performance = backtest_result.performance
    assert performance.total_signals == len(backtest_result.trades)
    assert performance.wins + performance.losses + performance.ties == performance.resolved


def test_tie_tolerance_marks_flat_outcomes() -> None:
    backtester = Backtester(StrategyManager())
    series = {"EURUSD": trend_series(bars=260, seed=4)}
    config = BacktestConfig(warmup_bars=200, min_history=200, tie_tolerance=1.0)
    result = backtester.run(series, config)
    assert all(trade.outcome == "tie" for trade in result.trades)


def test_future_bars_cannot_change_past_trades() -> None:
    manager = StrategyManager()
    config = BacktestConfig(warmup_bars=200, min_history=200, max_bars=4)
    base = trend_series(bars=240, seed=31)
    result = Backtester(manager).run({"EURUSD": base}, config)

    tampered = trend_series(bars=240, seed=31)
    future_slice = slice(230, 240)
    tampered.close[future_slice] = tampered.close[future_slice] * 1.2
    tampered.high[future_slice] = tampered.close[future_slice] + 0.002
    tampered.low[future_slice] = tampered.close[future_slice] - 0.002

    after = Backtester(manager).run({"EURUSD": tampered}, config)
    assert [trade.to_dict() for trade in result.trades] == [trade.to_dict() for trade in after.trades]


def test_dataset_fingerprint_is_stable_and_sensitive() -> None:
    first = build_series(seed=7)
    second = build_series(seed=7)
    assert dataset_fingerprint({"EURUSD": first}) == dataset_fingerprint({"EURUSD": second})
    changed = build_series(seed=8)
    assert dataset_fingerprint({"EURUSD": first}) != dataset_fingerprint({"EURUSD": changed})


def test_date_window_filters_trades() -> None:
    backtester = Backtester(StrategyManager())
    series = {"EURUSD": trend_series(bars=260, seed=12)}
    full = backtester.run(series, BacktestConfig(warmup_bars=200, min_history=200))
    assert full.trades
    cutoff = full.trades[len(full.trades) // 2].entry_time_utc
    subset = backtester.run(
        series,
        BacktestConfig(warmup_bars=200, min_history=200, start_utc=cutoff),
    )
    assert subset.trades
    assert all(trade.entry_time_utc >= cutoff for trade in subset.trades)


def test_walk_forward_partitions_without_overlap() -> None:
    trades = tuple(make_trade("win" if index % 3 else "loss", index=index) for index in range(0, 3000, 10))
    result = type("R", (), {"trades": trades, "config": BacktestConfig(payout_ratio=0.85)})()
    windows = WalkForwardAnalyzer(train_days=1, test_days=1).run(result)
    assert windows.windows
    for window in windows.windows:
        assert window.train_end == window.test_start
        assert window.train_start < window.train_end
        assert window.test_end > window.test_start
    # windows are contiguous and non-overlapping
    starts = [window.test_start for window in windows.windows]
    assert starts == sorted(starts)
    assert all(later > earlier for earlier, later in itertools.pairwise(starts))


def test_walk_forward_without_trades_is_explicit() -> None:
    result = type("R", (), {"trades": (), "config": BacktestConfig(payout_ratio=0.85)})()
    outcome = WalkForwardAnalyzer().run(result)
    assert outcome.windows == ()
    assert outcome.notes


def test_calibration_orders_strength_buckets() -> None:
    trades = []
    for index in range(400):
        strength = 0.2 + (index % 5) * 0.15
        win = (index % 10) < int(strength * 10)
        trades.append(make_trade("win" if win else "loss", index=index, strength=strength))
    rows = calibration_table(trades)
    assert len(rows) == 5
    assert sum(row.signals for row in rows) == len(trades)
    assert is_ordered(rows)


def test_acceptance_gate_rejects_thin_samples(backtest_result) -> None:
    report = evaluate_acceptance(backtest_result, criteria=AcceptanceCriteria(min_resolved=100000))
    assert not report.passed
    assert any(check.name == "sample_size" and not check.passed for check in report.checks)


def test_acceptance_gate_passes_for_strong_synthetic_result() -> None:
    trades = tuple(make_trade("win" if index % 10 < 7 else "loss", index=index) for index in range(400))
    from binary_bot.research.backtester import BacktestResult
    from binary_bot.research.performance import compute_performance

    rows = [
        {
            "symbol": t.symbol,
            "direction": t.direction.value,
            "trigger_strategy": t.trigger_strategy,
            "regime": t.regime.value,
            "strength": t.strength,
            "published_at_utc": t.entry_time_utc.isoformat(),
            "outcome": t.outcome,
        }
        for t in trades
    ]
    result = BacktestResult(
        trades=trades,
        performance=compute_performance(rows, payout_ratio=0.85),
        config=BacktestConfig(),
        dataset_hash="deadbeef",
        symbols=("EURUSD",),
        bars_evaluated=500,
        candidates=len(trades),
    )
    report = evaluate_acceptance(result, criteria=AcceptanceCriteria(min_resolved=200))
    assert report.passed
    assert "70.00%" in report.checks[1].detail


def test_sensitivity_spread_and_stability_flag() -> None:
    variants = tuple(
        SensitivityVariant(
            label=f"v{i}",
            overrides={"min_score": 0.4 + i * 0.05},
            signals=100,
            win_rate=0.55 + i * 0.01,
            edge=0.01 * i,
            resolved=90,
        )
        for i in range(3)
    )
    result = SensitivityResult(variants=variants, baseline=variants[0])
    assert result.win_rate_spread == pytest.approx(0.02)
    assert result.stable


def test_report_contains_required_disclaimers(backtest_result) -> None:
    markdown = render_markdown(backtest_result, dataset_path="/tmp/data")
    assert "not a" in markdown.lower()
    assert "break-even" in markdown.lower()
    assert "Limitations" in markdown
    assert backtest_result.dataset_hash[:16] in markdown
