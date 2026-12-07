"""Strategy 3 — Volatility and market regime.

This engine serves two purposes:

1. **Regime classification** (:meth:`assess_regime`) — shared by the strategy
   manager and the GUI. It answers "is this a suitable moment to look for a
   one-minute directional signal at all?".
2. **A directional verdict** in regimes where it has a documented edge:
   * volatility expansion with trend agreement → continuation;
   * ranging conditions at a Bollinger extreme → mean reversion;
   * abnormal volatility, spread/ATR blow-out or insufficient history →
     explicit abstention (no signal at all).

The classifier is deterministic and uses only trailing windows.
"""

from __future__ import annotations

from typing import Any, ClassVar

import numpy as np

from binary_bot.strategies.base import Strategy
from binary_bot.strategies.types import (
    Direction,
    MarketContext,
    MarketRegime,
    RegimeAssessment,
    StrategyEvaluation,
)


class VolatilityStrategy(Strategy):
    """Volatility / regime engine."""

    strategy_id: ClassVar[str] = "volatility"
    display_name: ClassVar[str] = "Volatility Regime"
    summary: ClassVar[str] = (
        "ATR expansion/contraction, Bollinger width, realised volatility and "
        "spread-to-ATR gating with explicit abstention in abnormal conditions."
    )
    min_bars: ClassVar[int] = 120
    production_ready: ClassVar[bool] = True

    expansion_threshold: ClassVar[float] = 1.30
    contraction_threshold: ClassVar[float] = 0.75
    abnormal_ratio: ClassVar[float] = 2.50
    #: Absolute spread quality is gated in the data layer (points);
    #: here we only reject pathological spread relative to ATR. On M1 bars a
    #: normal EURUSD spread is around 0.5–1.0x the 14-bar ATR, so the limit is
    #: deliberately loose and targets *spread spikes*, not normal conditions.
    max_spread_to_atr: ClassVar[float] = 1.5
    trend_adx: ClassVar[float] = 22.0
    range_adx: ClassVar[float] = 20.0

    # ------------------------------------------------------------- regime core
    def assess_regime(self, context: MarketContext) -> RegimeAssessment:
        atr_value = context.atr_value
        atr_ratio = context.last_valid(context.vol_ratio)
        bb_width = context.last_valid(context.bb_width)
        adx_value = context.last_valid(context.adx_series)
        realized = context.last_valid(context.realized_vol)
        reasons: list[str] = []

        if not np.isfinite(atr_value) or atr_value <= 0 or atr_ratio is None or adx_value is None:
            return RegimeAssessment(
                regime=MarketRegime.UNSUITABLE,
                atr=float(atr_value) if np.isfinite(atr_value) else 0.0,
                atr_ratio=float(atr_ratio or 0.0),
                bb_width=float(bb_width or 0.0),
                adx_value=float(adx_value or 0.0),
                realized_volatility=float(realized or 0.0),
                tradeable=False,
                reasons=("indicator_warmup",),
            )

        spread_to_atr: float | None = None
        if context.spread_points is not None and context.spread_price > 0:
            spread_to_atr = context.spread_price / atr_value if atr_value > 0 else None

        if atr_ratio > self.abnormal_ratio:
            reasons.append(f"ATR expanded {atr_ratio:.1f}x its baseline")
            return RegimeAssessment(
                MarketRegime.ABNORMAL,
                atr_value,
                atr_ratio,
                float(bb_width or 0.0),
                adx_value,
                float(realized or 0.0),
                False,
                tuple(reasons),
                spread_to_atr,
            )
        if spread_to_atr is not None and spread_to_atr > self.max_spread_to_atr:
            reasons.append(
                f"spread is {spread_to_atr * 100:.0f}% of ATR (limit {self.max_spread_to_atr * 100:.0f}%)"
            )
            return RegimeAssessment(
                MarketRegime.UNSUITABLE,
                atr_value,
                atr_ratio,
                float(bb_width or 0.0),
                adx_value,
                float(realized or 0.0),
                False,
                tuple(reasons),
                spread_to_atr,
            )

        slope = self._ema_direction(context)
        if atr_ratio >= self.expansion_threshold:
            if adx_value >= self.trend_adx and slope > 0:
                reasons.append("volatility expanding with bullish trend alignment")
                regime = MarketRegime.TRENDING_UP
            elif adx_value >= self.trend_adx and slope < 0:
                reasons.append("volatility expanding with bearish trend alignment")
                regime = MarketRegime.TRENDING_DOWN
            else:
                reasons.append("volatility expanding without trend alignment")
                regime = MarketRegime.VOLATILITY_EXPANSION
        elif atr_ratio <= self.contraction_threshold:
            reasons.append("volatility contracting")
            regime = MarketRegime.VOLATILITY_CONTRACTION
        elif adx_value >= self.trend_adx:
            regime = MarketRegime.TRENDING_UP if slope > 0 else MarketRegime.TRENDING_DOWN
            reasons.append(f"ADX {adx_value:.1f} with EMA slope alignment")
        else:
            regime = MarketRegime.RANGING
            reasons.append(f"ADX {adx_value:.1f} below trend threshold")

        tradeable = regime not in (MarketRegime.ABNORMAL, MarketRegime.UNSUITABLE)
        return RegimeAssessment(
            regime=regime,
            atr=atr_value,
            atr_ratio=atr_ratio,
            bb_width=float(bb_width or 0.0),
            adx_value=adx_value,
            realized_volatility=float(realized or 0.0),
            tradeable=tradeable,
            reasons=tuple(reasons),
            spread_to_atr=spread_to_atr,
        )

    def _ema_direction(self, context: MarketContext) -> int:
        fast = self._last(context.ema_fast)
        slow = self._last(context.ema_slow)
        if fast is None or slow is None:
            return 0
        if fast > slow:
            return 1
        if fast < slow:
            return -1
        return 0

    # --------------------------------------------------------- directional part
    def evaluate(self, context: MarketContext) -> StrategyEvaluation:
        if context.length < self.min_bars:
            return self._abstain(context, f"insufficient_history ({context.length}<{self.min_bars})")
        assessment = self.assess_regime(context)
        conditions: dict[str, Any] = {
            "regime": assessment.regime.value,
            "atr": round(assessment.atr, 8),
            "atr_ratio": round(assessment.atr_ratio, 3),
            "bb_width": round(assessment.bb_width, 6),
            "adx": round(assessment.adx_value, 2),
            "realized_volatility": round(assessment.realized_volatility, 8),
            "spread_to_atr": round(assessment.spread_to_atr, 4)
            if assessment.spread_to_atr is not None
            else None,
        }
        if not assessment.tradeable:
            return self._abstain(
                context,
                f"unsuitable_regime ({assessment.regime.value}: {', '.join(assessment.reasons)})",
                conditions=conditions,
                regime=assessment.regime,
            )

        _, upper, lower, _ = context.bb
        rsi_value = self._last(context.rsi_series)
        roc5 = self._last(context.roc5)
        if not self._finite(rsi_value) or roc5 is None:
            return self._abstain(context, "indicator_warmup", conditions=conditions, regime=assessment.regime)

        price = context.price
        band_upper = self._last(upper)
        band_lower = self._last(lower)
        if band_upper is None or band_lower is None:
            return self._abstain(context, "indicator_warmup", conditions=conditions, regime=assessment.regime)

        reasons: list[str] = []
        direction = Direction.NEUTRAL
        strength = 0.0

        if assessment.regime in (
            MarketRegime.VOLATILITY_EXPANSION,
            MarketRegime.TRENDING_UP,
            MarketRegime.TRENDING_DOWN,
        ):
            if price > band_upper and roc5 > 0:
                direction = Direction.CALL
                reasons.append("price closing above the upper band with positive 5-bar momentum")
            elif price < band_lower and roc5 < 0:
                direction = Direction.PUT
                reasons.append("price closing below the lower band with negative 5-bar momentum")
            strength = 0.34 + 0.18 * min(1.0, max(0.0, (assessment.atr_ratio - 1.0)))

        elif assessment.regime is MarketRegime.RANGING:
            if price <= band_lower and rsi_value <= 32:
                direction = Direction.CALL
                reasons.append(
                    f"mean-reversion bias: RSI {rsi_value:.0f} at the lower band in a ranging market"
                )
                strength = 0.36
            elif price >= band_upper and rsi_value >= 68:
                direction = Direction.PUT
                reasons.append(
                    f"mean-reversion bias: RSI {rsi_value:.0f} at the upper band in a ranging market"
                )
                strength = 0.36

        if direction is Direction.NEUTRAL:
            return self._abstain(
                context,
                "no_regime_edge"
                if assessment.regime is not MarketRegime.VOLATILITY_CONTRACTION
                else "volatility_contraction",
                conditions=conditions,
                regime=assessment.regime,
            )

        reasons.append(f"regime: {assessment.regime.label.lower()}")
        if assessment.spread_to_atr is not None:
            strength += 0.08 * max(0.0, 1.0 - assessment.spread_to_atr / self.max_spread_to_atr)
        conditions["band_upper"] = round(band_upper, 8)
        conditions["band_lower"] = round(band_lower, 8)
        conditions["rsi"] = round(rsi_value, 2)
        return self._evaluation(
            context,
            direction=direction,
            strength=min(0.8, strength),
            reasons=reasons,
            conditions=conditions,
            invalidators=[
                "spread expands beyond the configured maximum",
                "ATR spikes beyond the abnormal threshold",
                "price returns inside the band against the position",
            ],
            regime=assessment.regime,
        )
