"""Strategy 2 — Trend, momentum and acceleration.

Hypothesis
----------
When directional movement is strong *and* consistent across several horizons,
the next minute is more likely to continue than to reverse. A single indicator
is never sufficient: the engine requires agreement between trend strength
(ADX), multi-horizon rate of change, EMA alignment and acceleration, and it
rejects "spike" moves that are not accompanied by sustained directional flow.
"""

from __future__ import annotations

from typing import Any, ClassVar

from binary_bot.indicators.momentum import momentum_acceleration
from binary_bot.strategies.base import Strategy
from binary_bot.strategies.types import Direction, MarketContext, StrategyEvaluation


class MomentumStrategy(Strategy):
    """Multi-horizon momentum continuation engine."""

    strategy_id: ClassVar[str] = "momentum"
    display_name: ClassVar[str] = "Momentum / Trend"
    summary: ClassVar[str] = (
        "ADX trend strength, multi-horizon rate of change, EMA alignment, "
        "momentum acceleration and path efficiency."
    )
    min_bars: ClassVar[int] = 120
    production_ready: ClassVar[bool] = True

    min_adx: ClassVar[float] = 18.0
    strong_adx: ClassVar[float] = 28.0
    spike_roc5: ClassVar[float] = 0.35  # percent, treated as a spike when unsupported

    def evaluate(self, context: MarketContext) -> StrategyEvaluation:
        if context.length < self.min_bars:
            return self._abstain(context, f"insufficient_history ({context.length}<{self.min_bars})")

        adx_value = self._last(context.adx_series)
        rsi_value = self._last(context.rsi_series)
        roc3 = self._last(context.roc3)
        roc5 = self._last(context.roc5)
        roc10 = self._last(context.roc10)
        efficiency = self._last(context.efficiency)
        ema_fast = self._last(context.ema_fast)
        ema_slow = self._last(context.ema_slow)
        if not self._finite(adx_value, rsi_value, roc3, roc5, roc10, efficiency, ema_fast, ema_slow):
            return self._abstain(context, "indicator_warmup")

        acceleration_series = momentum_acceleration(context.close, 5)
        acceleration = self._last(acceleration_series)

        conditions: dict[str, Any] = {
            "adx": round(float(adx_value), 2),
            "rsi": round(float(rsi_value), 2),
            "roc3": round(float(roc3), 4),
            "roc5": round(float(roc5), 4),
            "roc10": round(float(roc10), 4),
            "efficiency": round(float(efficiency), 3),
            "ema9": round(float(ema_fast), 8),
            "ema21": round(float(ema_slow), 8),
            "acceleration": round(float(acceleration), 4) if acceleration is not None else None,
        }

        if adx_value < self.min_adx:
            return self._abstain(
                context,
                f"trend_too_weak (ADX {adx_value:.1f} < {self.min_adx:.1f})",
                conditions=conditions,
            )

        votes = 0
        reasons: list[str] = []
        bullish_evidence = [roc3 > 0, roc5 > 0, roc10 > 0, ema_fast > ema_slow, rsi_value > 52]
        bearish_evidence = [roc3 < 0, roc5 < 0, roc10 < 0, ema_fast < ema_slow, rsi_value < 48]
        votes = sum(bullish_evidence) - sum(bearish_evidence)

        if abs(votes) < 3:
            return self._abstain(context, f"mixed_momentum (net evidence {votes}/5)", conditions=conditions)

        direction = Direction.CALL if votes > 0 else Direction.PUT
        aligned = bullish_evidence if direction is Direction.CALL else bearish_evidence
        evidence_count = sum(aligned)
        reasons.append(f"{evidence_count}/5 momentum checks align {direction.value.lower()}")
        reasons.append(f"ADX {adx_value:.1f} indicates a tradable trend")
        if efficiency is not None and efficiency >= 0.35:
            reasons.append(f"directional path efficiency {efficiency:.2f}")

        # Spike filter: a large 5-bar move without acceleration or efficiency is
        # treated as noise rather than continued momentum.
        if (
            abs(roc5) >= self.spike_roc5
            and (efficiency or 0.0) < 0.25
            and (acceleration is None or abs(acceleration) < abs(roc5) / 5)
        ):
            return self._abstain(context, "spike_without_follow_through", conditions=conditions)

        trend_component = min(1.0, (adx_value - self.min_adx) / (self.strong_adx - self.min_adx + 1e-9))
        strength = 0.28 + 0.34 * trend_component + 0.08 * (evidence_count - 3)
        if efficiency is not None:
            strength += 0.14 * min(1.0, efficiency / 0.5)
        if acceleration is not None and acceleration * (1 if direction is Direction.CALL else -1) > 0:
            strength += 0.06
            reasons.append("momentum acceleration agrees with direction")
        if adx_value >= self.strong_adx:
            reasons.append("ADX above strong-trend threshold")

        invalidators = [
            "ADX falls below 18",
            "EMA9 crosses EMA21 against the position",
            "RSI crosses 50 against the position",
        ]
        return self._evaluation(
            context,
            direction=direction,
            strength=min(0.9, strength),
            reasons=reasons,
            conditions=conditions,
            invalidators=invalidators,
        )
