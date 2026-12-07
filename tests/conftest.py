"""Shared test fixtures and builders."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from binary_bot.data.models import BarSeries
from binary_bot.signals.conflict_resolver import ConflictResolver
from binary_bot.signals.generator import CandidateGenerator
from binary_bot.signals.models import ConsensusResult
from binary_bot.strategies.strategy_manager import StrategySet
from binary_bot.strategies.types import (
    Direction,
    MarketContext,
    MarketRegime,
    RegimeAssessment,
    StrategyEvaluation,
)

BASE_TIME = datetime(2026, 1, 5, 12, 0, tzinfo=UTC)


def build_series(
    symbol: str = "EURUSD",
    *,
    bars: int = 500,
    seed: int = 11,
    start: datetime = BASE_TIME,
    drift: float = 0.0,
    volatility: float = 0.00022,
    base_price: float = 1.10000,
    spread_points: float = 10.0,
) -> BarSeries:
    """Deterministic synthetic M1 bars with contiguous times."""
    rng = np.random.default_rng(seed)
    steps = rng.normal(drift, volatility, bars)
    close = base_price + np.cumsum(steps)
    open_ = np.concatenate(([base_price], close[:-1]))
    noise = np.abs(rng.normal(0.0, volatility * 0.5, bars))
    high = np.maximum(open_, close) + noise
    low = np.minimum(open_, close) - noise
    time_utc = int(start.timestamp()) + np.arange(bars, dtype=np.int64) * 60
    return BarSeries(
        symbol=symbol,
        time_utc=time_utc,
        open=open_.astype(np.float64),
        high=high.astype(np.float64),
        low=low.astype(np.float64),
        close=close.astype(np.float64),
        tick_volume=np.full(bars, 100.0),
        spread_points=np.full(bars, spread_points),
    )


def trend_series(direction: int = 1, *, bars: int = 420, seed: int = 5) -> BarSeries:
    return build_series(
        bars=bars,
        seed=seed,
        drift=0.00016 * direction,
        volatility=0.00012,
    )


@dataclass
class FrozenClock:
    current: datetime = BASE_TIME

    def now_utc(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> datetime:
        self.current = self.current + timedelta(seconds=seconds)
        return self.current


def make_evaluation(
    strategy_id: str = "structure",
    *,
    direction: Direction = Direction.CALL,
    strength: float = 0.7,
    symbol: str = "EURUSD",
    bar_time: datetime = BASE_TIME,
    abstain: str | None = None,
    regime: MarketRegime = MarketRegime.TRENDING_UP,
) -> StrategyEvaluation:
    return StrategyEvaluation(
        strategy_id=strategy_id,
        symbol=symbol,
        direction=direction,
        strength=strength,
        reasons=(f"{strategy_id} reason",) if abstain is None else (),
        invalidators=(),
        conditions={"test": True},
        evaluated_at=bar_time,
        bar_time_utc=bar_time,
        abstain_reason=abstain,
        regime=regime,
    )


def make_regime(
    regime: MarketRegime = MarketRegime.TRENDING_UP,
    *,
    tradeable: bool = True,
) -> RegimeAssessment:
    return RegimeAssessment(
        regime=regime,
        atr=0.0004,
        atr_ratio=1.05,
        bb_width=0.0012,
        adx_value=27.0,
        realized_volatility=0.0002,
        tradeable=tradeable,
        reasons=("test regime",),
        spread_to_atr=0.12,
    )


def make_set(
    evaluations: tuple[StrategyEvaluation, ...],
    *,
    symbol: str = "EURUSD",
    bar_time: datetime = BASE_TIME,
    regime: RegimeAssessment | None = None,
    data_quality_ok: bool = True,
) -> StrategySet:
    return StrategySet(
        symbol=symbol,
        bar_time_utc=bar_time,
        regime=regime or make_regime(),
        evaluations=evaluations,
        data_quality_ok=data_quality_ok,
    )


def make_consensus(
    direction: Direction = Direction.CALL,
    *,
    agreeing: tuple[str, ...] = ("structure", "momentum"),
    opposing: tuple[str, ...] = (),
    score: float = 0.8,
    conflict: float = 0.0,
) -> ConsensusResult:
    support = score * 1.5
    return ConsensusResult(
        direction=direction,
        score=score,
        conflict_ratio=conflict,
        agreeing=agreeing,
        opposing=opposing,
        neutral=(),
        support_weight=support,
        oppose_weight=conflict * support,
        total_weight=support + 1.0,
        reasons=("test consensus",),
    )


@pytest.fixture
def series() -> BarSeries:
    return build_series()


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock()


@pytest.fixture
def db(tmp_path):
    from binary_bot.storage.database import Database

    database = Database(tmp_path / "test.db")
    database.connect()
    yield database
    database.close()


@pytest.fixture
def repository(db):
    from binary_bot.storage.repositories import SignalRepository

    return SignalRepository(db)


def make_context(bar_series: BarSeries | None = None, *, symbol: str = "EURUSD") -> MarketContext:
    bars = bar_series or build_series(symbol=symbol, bars=120, seed=3)
    return MarketContext(
        symbol=symbol,
        bars=bars,
        point=0.00001,
        digits=5,
        spread_points=10.0,
        data_quality_ok=True,
    )


def build_candidate(
    *,
    direction: Direction = Direction.CALL,
    symbol: str = "EURUSD",
    bar_time: datetime | None = None,
    price: float = 1.1,
    strength: float = 0.7,
    strategy_ids: tuple[str, ...] = ("structure", "momentum"),
):
    context = make_context(symbol=symbol)
    stamp = bar_time or context.decision_time_utc
    evaluations = tuple(
        make_evaluation(strategy_id, direction=direction, strength=strength, bar_time=stamp)
        for strategy_id in strategy_ids
    )
    strategy_set = make_set(evaluations, symbol=symbol, bar_time=stamp)
    generator = CandidateGenerator(ConflictResolver({"structure": 1.2, "momentum": 1.0}))
    outcome = generator.generate(strategy_set, context)
    assert outcome.candidate is not None
    candidate = outcome.candidate
    object.__setattr__(candidate, "bar_close", price)
    return candidate, strategy_set
