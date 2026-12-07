"""Shared strategy types: market context, regime, evaluation results."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from functools import cached_property
from typing import Any

import numpy as np

from binary_bot.data.models import BarSeries
from binary_bot.indicators.momentum import adx, ema, rate_of_change, rsi
from binary_bot.indicators.structure import (
    CandleFeatures,
    Swing,
    candle_features,
    detect_swings,
    efficiency_ratio,
)
from binary_bot.indicators.volatility import (
    atr,
    bollinger_bands,
    realized_volatility,
    volatility_regime,
)
from binary_bot.utils.timeutil import epoch_to_utc

MIN_STRATEGY_BARS = 60


class Direction(StrEnum):
    """Signal direction."""

    CALL = "CALL"
    PUT = "PUT"
    NEUTRAL = "NEUTRAL"

    @property
    def opposite(self) -> Direction:
        if self is Direction.CALL:
            return Direction.PUT
        if self is Direction.PUT:
            return Direction.CALL
        return Direction.NEUTRAL


class MarketRegime(StrEnum):
    """Volatility / trend regime classification."""

    TRENDING_UP = "trending_up"
    TRENDING_DOWN = "trending_down"
    RANGING = "ranging"
    VOLATILITY_EXPANSION = "volatility_expansion"
    VOLATILITY_CONTRACTION = "volatility_contraction"
    ABNORMAL = "abnormal"
    UNSUITABLE = "unsuitable"

    @property
    def is_directional(self) -> bool:
        return self in (
            MarketRegime.TRENDING_UP,
            MarketRegime.TRENDING_DOWN,
            MarketRegime.VOLATILITY_EXPANSION,
        )

    @property
    def label(self) -> str:
        return {
            MarketRegime.TRENDING_UP: "Trending up",
            MarketRegime.TRENDING_DOWN: "Trending down",
            MarketRegime.RANGING: "Ranging",
            MarketRegime.VOLATILITY_EXPANSION: "Volatility expansion",
            MarketRegime.VOLATILITY_CONTRACTION: "Volatility contraction",
            MarketRegime.ABNORMAL: "Abnormal volatility",
            MarketRegime.UNSUITABLE: "Unsuitable",
        }[self]


@dataclass(frozen=True, slots=True)
class StrategyParams:
    """Tunable parameters shared by the strategy engines."""

    atr_period: int = 14
    adx_period: int = 14
    rsi_period: int = 14
    bb_period: int = 20
    bb_std: float = 2.0
    swing_lookback: int = 3
    stat_min_samples: int = 250


@dataclass(frozen=True, slots=True)
class RegimeAssessment:
    """Result of the volatility/regime classifier."""

    regime: MarketRegime
    atr: float
    atr_ratio: float
    bb_width: float
    adx_value: float
    realized_volatility: float
    tradeable: bool
    reasons: tuple[str, ...] = ()
    spread_to_atr: float | None = None


@dataclass
class MarketContext:
    """Immutable-by-convention snapshot handed to strategies.

    ``bars`` must contain **completed** candles only and end at the decision
    bar. Indicators are cached per instance so five strategies share one
    computation.
    """

    symbol: str
    bars: BarSeries
    params: StrategyParams = field(default_factory=StrategyParams)
    point: float = 0.00001
    digits: int = 5
    spread_points: float | None = None
    data_quality_ok: bool = True
    now_utc: datetime | None = None

    def __post_init__(self) -> None:
        if len(self.bars) == 0:
            raise ValueError("MarketContext requires at least one completed bar")
        if not np.isfinite(self.bars.close[-1]) or self.bars.close[-1] <= 0:
            raise ValueError("last close price is invalid")

    # ------------------------------------------------------------------ basics
    @property
    def length(self) -> int:
        return len(self.bars)

    @property
    def decision_index(self) -> int:
        return len(self.bars) - 1

    @property
    def decision_time_utc(self) -> datetime:
        assert self.bars.last_time_utc is not None
        return self.bars.last_time_utc

    @property
    def close(self) -> np.ndarray:
        return self.bars.close

    @property
    def open(self) -> np.ndarray:
        return self.bars.open

    @property
    def high(self) -> np.ndarray:
        return self.bars.high

    @property
    def low(self) -> np.ndarray:
        return self.bars.low

    @property
    def price(self) -> float:
        return float(self.close[-1])

    @property
    def spread_price(self) -> float:
        if self.spread_points is None:
            return 0.0
        return float(self.spread_points) * self.point

    # ------------------------------------------------------- cached indicators
    @cached_property
    def atr_series(self) -> np.ndarray:
        return atr(self.high, self.low, self.close, self.params.atr_period)

    @cached_property
    def atr_value(self) -> float:
        return float(self.atr_series[-1]) if len(self.atr_series) else float("nan")

    @cached_property
    def rsi_series(self) -> np.ndarray:
        return rsi(self.close, self.params.rsi_period)

    @cached_property
    def adx_series(self) -> np.ndarray:
        return adx(self.high, self.low, self.close, self.params.adx_period)

    @cached_property
    def ema_fast(self) -> np.ndarray:
        return ema(self.close, 9)

    @cached_property
    def ema_slow(self) -> np.ndarray:
        return ema(self.close, 21)

    @cached_property
    def roc3(self) -> np.ndarray:
        return rate_of_change(self.close, 3)

    @cached_property
    def roc5(self) -> np.ndarray:
        return rate_of_change(self.close, 5)

    @cached_property
    def roc10(self) -> np.ndarray:
        return rate_of_change(self.close, 10)

    @cached_property
    def efficiency(self) -> np.ndarray:
        return efficiency_ratio(self.close, 10)

    @cached_property
    def bb(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        return bollinger_bands(self.close, self.params.bb_period, self.params.bb_std)

    @cached_property
    def bb_width(self) -> np.ndarray:
        return self.bb[3]

    @cached_property
    def realized_vol(self) -> np.ndarray:
        return realized_volatility(self.close, 20)

    @cached_property
    def vol_ratio(self) -> np.ndarray:
        return volatility_regime(self.atr_series, fast=10, slow=60)

    @cached_property
    def features(self) -> CandleFeatures:
        return candle_features(self.open, self.high, self.low, self.close)

    @cached_property
    def _swings(self) -> tuple[list[Swing], list[Swing]]:
        return detect_swings(self.high, self.low, self.params.swing_lookback)

    def confirmed_swings(self) -> tuple[list[Swing], list[Swing]]:
        """Swings whose confirmation bar is at or before the decision bar."""
        highs, lows = self._swings
        limit = self.decision_index
        return (
            [swing for swing in highs if swing.confirmed_index <= limit],
            [swing for swing in lows if swing.confirmed_index <= limit],
        )

    # ---------------------------------------------------------------- helpers
    def last_valid(self, values: np.ndarray) -> float | None:
        """Last non-NaN value at or before the decision bar."""
        for index in range(len(values) - 1, -1, -1):
            value = values[index]
            if value is not None and not np.isnan(value):
                return float(value)
        return None

    def percentile_of(self, values: np.ndarray, *, window: int = 240) -> float | None:
        """Rank of the latest value inside its trailing window (0..1)."""
        if len(values) == 0:
            return None
        latest = values[-1]
        if np.isnan(latest):
            return None
        start = max(0, len(values) - window)
        history = values[start:]
        history = history[~np.isnan(history)]
        if history.size == 0:
            return None
        return float(np.mean(history <= latest))

    def describe(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "bars": len(self.bars),
            "decision_time_utc": epoch_to_utc(int(self.bars.time_utc[-1])).isoformat(),
            "price": self.price,
            "atr": self.atr_value if np.isfinite(self.atr_value) else None,
            "adx": self.last_valid(self.adx_series),
            "rsi": self.last_valid(self.rsi_series),
        }


@dataclass(frozen=True, slots=True)
class StrategyEvaluation:
    """One strategy's verdict for one symbol at one bar."""

    strategy_id: str
    symbol: str
    direction: Direction
    strength: float
    reasons: tuple[str, ...]
    invalidators: tuple[str, ...]
    conditions: dict[str, Any]
    evaluated_at: datetime
    bar_time_utc: datetime
    abstain_reason: str | None = None
    regime: MarketRegime | None = None

    @property
    def actionable(self) -> bool:
        return self.direction is not Direction.NEUTRAL and self.abstain_reason is None and self.strength > 0.0

    @property
    def rationale(self) -> str:
        if self.abstain_reason:
            return f"{self.strategy_id}: abstained — {self.abstain_reason}"
        if not self.reasons:
            return f"{self.strategy_id}: {self.direction.value.lower()} candidate"
        return f"{self.strategy_id}: {'; '.join(self.reasons)}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy_id,
            "symbol": self.symbol,
            "direction": self.direction.value,
            "strength": round(self.strength, 4),
            "reasons": list(self.reasons),
            "invalidators": list(self.invalidators),
            "abstain_reason": self.abstain_reason,
            "bar_time_utc": self.bar_time_utc.isoformat(),
            "evaluated_at_utc": self.evaluated_at.isoformat(),
            "regime": self.regime.value if self.regime else None,
            "conditions": {key: _jsonify(value) for key, value in self.conditions.items()},
        }


def _jsonify(value: Any) -> Any:
    if isinstance(value, (np.floating, np.integer)):
        return float(value) if isinstance(value, np.floating) else int(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, (list, tuple)):
        return [_jsonify(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _jsonify(item) for key, item in value.items()}
    return value
