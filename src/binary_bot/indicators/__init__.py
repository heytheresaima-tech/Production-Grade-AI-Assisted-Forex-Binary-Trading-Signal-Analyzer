"""Vectorised, side-effect-free indicator implementations.

Every function returns an array aligned to the input length, with ``NaN`` for
the warm-up region. Nothing here looks forward in time: value ``i`` depends only
on indices ``<= i``. Functions never mutate their inputs.
"""

from binary_bot.indicators.momentum import (
    adx,
    directional_movement,
    ema,
    momentum_acceleration,
    rate_of_change,
    rsi,
    sma,
)
from binary_bot.indicators.statistics import (
    bootstrap_confidence_interval,
    rolling_autocorrelation,
    wilson_interval,
    zscore,
)
from binary_bot.indicators.structure import (
    candle_features,
    detect_swings,
    efficiency_ratio,
    linear_regression_slope,
    swing_levels,
)
from binary_bot.indicators.volatility import (
    atr,
    bollinger_bands,
    realized_volatility,
    true_range,
    volatility_regime,
)

__all__ = [
    "adx",
    "atr",
    "bollinger_bands",
    "bootstrap_confidence_interval",
    "candle_features",
    "detect_swings",
    "directional_movement",
    "efficiency_ratio",
    "ema",
    "linear_regression_slope",
    "momentum_acceleration",
    "rate_of_change",
    "realized_volatility",
    "rolling_autocorrelation",
    "rsi",
    "sma",
    "swing_levels",
    "true_range",
    "volatility_regime",
    "wilson_interval",
    "zscore",
]
