"""Strategy behaviour: determinism, no look-ahead, abstention hygiene."""

from __future__ import annotations

import numpy as np
import pytest
from tests.conftest import build_series, trend_series

from binary_bot.core.exceptions import StrategyError
from binary_bot.data.models import BarSeries
from binary_bot.strategies.strategy_manager import StrategyManager, strategy_catalog
from binary_bot.strategies.types import Direction, MarketContext, MarketRegime

ENABLED = ("structure", "momentum", "volatility", "liquidity")


def _context(series: BarSeries, *, end: int | None = None, spread: float = 10.0) -> MarketContext:
    window = series if end is None else series.slice(0, end + 1)
    return MarketContext(
        symbol=series.symbol,
        bars=window,
        point=0.00001,
        digits=5,
        spread_points=spread,
        data_quality_ok=True,
    )


@pytest.fixture
def manager() -> StrategyManager:
    return StrategyManager(enabled=ENABLED)


def test_every_strategy_returns_well_formed_evaluation(manager: StrategyManager) -> None:
    result = manager.evaluate(_context(trend_series()))
    assert {item.strategy_id for item in result.evaluations} == set(ENABLED)
    for evaluation in result.evaluations:
        assert 0.0 <= evaluation.strength <= 1.0
        assert isinstance(evaluation.direction, Direction)
        assert evaluation.bar_time_utc == result.bar_time_utc
        if evaluation.direction is Direction.NEUTRAL:
            assert evaluation.abstain_reason, "neutral evaluations must explain why"
        else:
            assert evaluation.reasons, "directional evaluations must cite evidence"


def test_no_look_ahead_future_bars_cannot_change_a_decision(manager: StrategyManager) -> None:
    series = trend_series(bars=320)
    decision_index = 260
    baseline = manager.evaluate(_context(series, end=decision_index))

    tampered = series
    future = np.arange(decision_index + 1, len(series))
    # Violent, obviously different future, including a trend reversal.
    tampered = BarSeries(
        symbol=series.symbol,
        time_utc=series.time_utc,
        open=series.open.copy(),
        high=series.high.copy(),
        low=series.low.copy(),
        close=series.close.copy(),
        tick_volume=series.tick_volume.copy(),
        spread_points=series.spread_points.copy(),
    )
    object.__setattr__(tampered, "close", series.close.copy())
    tampered.close[future] = series.close[future] * 1.05
    tampered.high[future] = tampered.close[future] + 0.001
    tampered.low[future] = tampered.close[future] - 0.001

    after = manager.evaluate(_context(tampered, end=decision_index))
    baseline_map = {item.strategy_id: item for item in baseline.evaluations}
    for evaluation in after.evaluations:
        original = baseline_map[evaluation.strategy_id]
        assert evaluation.direction is original.direction
        assert evaluation.strength == pytest.approx(original.strength)
        assert evaluation.reasons == original.reasons


def test_strategies_abstain_without_enough_history() -> None:
    manager = StrategyManager(enabled=ENABLED)
    short = build_series(bars=25)
    result = manager.evaluate(_context(short))
    assert all(item.direction is Direction.NEUTRAL for item in result.evaluations)
    assert all(item.abstain_reason for item in result.evaluations)


def test_rising_trend_produces_directional_calls() -> None:
    manager = StrategyManager(enabled=ENABLED)
    result = manager.evaluate(_context(trend_series(direction=1)))
    directions = [item.direction for item in result.evaluations]
    assert Direction.CALL in directions
    assert Direction.PUT not in directions


def test_falling_trend_produces_directional_puts() -> None:
    manager = StrategyManager(enabled=ENABLED)
    result = manager.evaluate(_context(trend_series(direction=-1)))
    directions = [item.direction for item in result.evaluations]
    assert Direction.PUT in directions
    assert Direction.CALL not in directions


def test_regime_assessment_reports_volatility_state() -> None:
    manager = StrategyManager(enabled=ENABLED)
    context = _context(build_series(bars=400))
    regime = manager.regime_assessment(context)
    assert isinstance(regime.regime, MarketRegime)
    assert regime.atr > 0
    assert np.isfinite(regime.atr_ratio)
    assert regime.spread_to_atr is not None and regime.spread_to_atr > 0
    assert isinstance(regime.tradeable, bool)


def test_strategy_failure_is_isolated(manager: StrategyManager, monkeypatch) -> None:
    strategy = manager.get("momentum")
    assert strategy is not None

    def boom(context):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(strategy, "evaluate", boom)
    result = manager.evaluate(_context(trend_series()))
    broken = result.for_strategy("momentum")
    assert broken is not None
    assert broken.direction is Direction.NEUTRAL
    assert broken.abstain_reason == "strategy_error"
    # Other engines still ran.
    assert any(item.direction is not Direction.NEUTRAL for item in result.evaluations)


def test_enabling_unknown_strategy_is_rejected() -> None:
    with pytest.raises(StrategyError):
        StrategyManager(enabled=("structure", "does_not_exist"))


def test_catalogue_matches_manager() -> None:
    catalog = strategy_catalog()
    assert {entry["strategy_id"] for entry in catalog} >= set(ENABLED)
    for entry in catalog:
        assert entry["display_name"]
        assert entry["summary"]


def test_high_spread_abstains() -> None:
    manager = StrategyManager(enabled=ENABLED)
    context = _context(trend_series(), spread=400.0)
    result = manager.evaluate(context)
    volatility = result.for_strategy("volatility")
    assert volatility is not None
    assert volatility.direction is Direction.NEUTRAL
    assert volatility.abstain_reason


def test_decisions_are_reproducible(manager: StrategyManager) -> None:
    series = trend_series()
    first = manager.evaluate(_context(series))
    second = manager.evaluate(_context(series))

    def payload(evaluation):
        data = evaluation.to_dict()
        data.pop("evaluated_at_utc")  # wall-clock stamp, not part of the decision
        return data

    assert [payload(item) for item in first.evaluations] == [payload(item) for item in second.evaluations]
