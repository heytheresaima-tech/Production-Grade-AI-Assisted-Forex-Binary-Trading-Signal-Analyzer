"""Strategy 4 — Liquidity and key-level behaviour (inferred, not observed).

Honest framing
--------------
MT5 retail Forex provides *tick volume* only; there is no centralised volume,
no order book and no way to see institutional orders. Everything in this engine
is therefore described as **inferred price behaviour around objectively
identified levels**: swing levels, previous-day extremes and clusters of equal
highs/lows. No wick is ever called "stop hunting" or "smart money".

Hypothesis
----------
Levels where price previously reversed attract reactions; a decisive close
through such a level with displacement suggests continuation, while a failed
break (price trades through, closes back inside) suggests a reversal.
"""

from __future__ import annotations

from typing import Any, ClassVar

from binary_bot.indicators.liquidity import detect_equal_levels, session_extremes
from binary_bot.strategies.base import Strategy
from binary_bot.strategies.types import Direction, MarketContext, StrategyEvaluation


class LiquidityStrategy(Strategy):
    """Key-level reaction / failed-breakout engine."""

    strategy_id: ClassVar[str] = "liquidity"
    display_name: ClassVar[str] = "Liquidity / Key Levels"
    summary: ClassVar[str] = (
        "Reactions at swing levels, previous-day extremes and equal highs/lows; "
        "failed breakouts vs displacement breakouts. Inferred behaviour only."
    )
    min_bars: ClassVar[int] = 120
    production_ready: ClassVar[bool] = True

    proximity_atr: ClassVar[float] = 0.35
    breakout_buffer_atr: ClassVar[float] = 0.15
    rejection_wick: ClassVar[float] = 0.45

    def evaluate(self, context: MarketContext) -> StrategyEvaluation:
        if context.length < self.min_bars:
            return self._abstain(context, f"insufficient_history ({context.length}<{self.min_bars})")
        atr_value = context.atr_value
        if not self._finite(atr_value) or atr_value <= 0:
            return self._abstain(context, "atr_unavailable")

        swing_highs, swing_lows = context.confirmed_swings()
        if not swing_highs and not swing_lows:
            return self._abstain(context, "no_confirmed_levels")

        price = context.price
        bar_high = float(context.high[-1])
        bar_low = float(context.low[-1])
        bar_close = float(context.close[-1])
        features = context.features
        upper_wick = float(features.upper_wick[-1])
        lower_wick = float(features.lower_wick[-1])
        body_ratio = float(features.body_ratio[-1])

        equal_levels = detect_equal_levels(
            [*swing_highs, *swing_lows], tolerance_ratio=0.15, atr_value=atr_value
        )
        session = session_extremes(context.high, context.low, context.bars.time_utc)

        resistance_candidates = [swing.price for swing in swing_highs[-4:]]
        support_candidates = [swing.price for swing in swing_lows[-4:]]
        if session is not None:
            resistance_candidates.append(session.high)
            support_candidates.append(session.low)
        resistance = max(resistance_candidates) if resistance_candidates else None
        support = min(support_candidates) if support_candidates else None

        conditions: dict[str, Any] = {
            "atr": round(atr_value, 8),
            "price": round(price, 8),
            "nearest_resistance": round(resistance, 8) if resistance is not None else None,
            "nearest_support": round(support, 8) if support is not None else None,
            "equal_levels": len(equal_levels),
            "upper_wick_ratio": round(upper_wick, 3),
            "lower_wick_ratio": round(lower_wick, 3),
            "body_ratio": round(body_ratio, 3),
            "previous_day_high": round(session.high, 8) if session else None,
            "previous_day_low": round(session.low, 8) if session else None,
        }

        direction = Direction.NEUTRAL
        strength = 0.0
        reasons: list[str] = []
        proximity = self.proximity_atr * atr_value
        buffer = self.breakout_buffer_atr * atr_value
        confluence = 0.06 * min(3, max(0, len(equal_levels)))

        if resistance is not None and bar_high > resistance and bar_close < resistance - buffer:
            direction = Direction.PUT
            strength = 0.38 + confluence
            reasons.append(f"failed breakout above {resistance:.5f} (high {bar_high:.5f}, close back below)")
            conditions["pattern"] = "failed_breakout_high"
        elif support is not None and bar_low < support and bar_close > support + buffer:
            direction = Direction.CALL
            strength = 0.38 + confluence
            reasons.append(f"failed breakdown below {support:.5f} (low {bar_low:.5f}, close back above)")
            conditions["pattern"] = "failed_breakdown_low"
        elif (
            resistance is not None
            and abs(bar_high - resistance) <= proximity
            and upper_wick >= self.rejection_wick
            and bar_close < resistance
        ):
            direction = Direction.PUT
            strength = 0.32 + confluence
            reasons.append(f"rejection wick at resistance {resistance:.5f} (wick {upper_wick:.0%} of range)")
            conditions["pattern"] = "rejection_high"
        elif (
            support is not None
            and abs(bar_low - support) <= proximity
            and lower_wick >= self.rejection_wick
            and bar_close > support
        ):
            direction = Direction.CALL
            strength = 0.32 + confluence
            reasons.append(f"rejection wick at support {support:.5f} (wick {lower_wick:.0%} of range)")
            conditions["pattern"] = "rejection_low"
        elif resistance is not None and bar_close > resistance + buffer and body_ratio >= 0.5:
            direction = Direction.CALL
            strength = 0.34 + confluence
            reasons.append(f"displacement through resistance {resistance:.5f}")
            conditions["pattern"] = "breakout_high"
        elif support is not None and bar_close < support - buffer and body_ratio >= 0.5:
            direction = Direction.PUT
            strength = 0.34 + confluence
            reasons.append(f"displacement through support {support:.5f}")
            conditions["pattern"] = "breakout_low"
        else:
            return self._abstain(context, "no_level_interaction", conditions=conditions)

        if confluence > 0:
            reasons.append(f"{len(equal_levels)} clustered equal level(s) at/around this price")
        conditions["confluence"] = round(confluence, 3)
        conditions["level_note"] = (
            "inferred price behaviour at objective levels; no volume or order-flow data"
        )
        return self._evaluation(
            context,
            direction=direction,
            strength=min(0.8, strength),
            reasons=reasons,
            conditions=conditions,
            invalidators=[
                "price closes through the level in the opposite direction",
                "level is superseded by a new confirmed swing",
            ],
        )
