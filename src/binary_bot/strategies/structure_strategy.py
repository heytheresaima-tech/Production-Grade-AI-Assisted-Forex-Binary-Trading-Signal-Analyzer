"""Strategy 1 — Market structure and price action.

Hypothesis
----------
Short-horizon directional continuation is more likely while the market is
making objective higher highs / higher lows (or the mirror), and when price
leaves a confirmed swing with displacement. A failed attempt to extend
(change of character) shifts the bias.

Only *confirmed* swings are used: a swing at bar ``i`` becomes known at
``i + lookback`` (see :mod:`binary_bot.indicators.structure`).
"""

from __future__ import annotations

from typing import Any, ClassVar

import numpy as np

from binary_bot.strategies.base import Strategy
from binary_bot.strategies.types import Direction, MarketContext, StrategyEvaluation


class StructureStrategy(Strategy):
    """Break-of-structure / change-of-character engine with rejection filters."""

    strategy_id: ClassVar[str] = "structure"
    display_name: ClassVar[str] = "Market Structure"
    summary: ClassVar[str] = (
        "Swing-based structure (HH/HL, LH/LL), break of structure with "
        "displacement, change of character and rejection wicks."
    )
    min_bars: ClassVar[int] = 120
    production_ready: ClassVar[bool] = True

    #: Minimum displacement beyond a swing, in ATR units, to count as a break.
    displacement_atr: ClassVar[float] = 0.10
    #: Minimum body/range ratio for a displacement candle.
    min_body_ratio: ClassVar[float] = 0.45

    def evaluate(self, context: MarketContext) -> StrategyEvaluation:
        if context.length < self.min_bars:
            return self._abstain(context, f"insufficient_history ({context.length}<{self.min_bars})")

        atr_value = context.atr_value
        if not self._finite(atr_value) or atr_value <= 0:
            return self._abstain(context, "atr_unavailable")

        swing_highs, swing_lows = context.confirmed_swings()
        if len(swing_highs) < 2 or len(swing_lows) < 2:
            return self._abstain(
                context,
                "insufficient_confirmed_swings",
                conditions={"swing_highs": len(swing_highs), "swing_lows": len(swing_lows)},
            )

        features = context.features
        price = context.price
        body_ratio = float(features.body_ratio[-1])
        upper_wick = float(features.upper_wick[-1])
        lower_wick = float(features.lower_wick[-1])

        last_high, prior_high = swing_highs[-1], swing_highs[-2]
        last_low, prior_low = swing_lows[-1], swing_lows[-2]
        higher_highs = last_high.price > prior_high.price
        higher_lows = last_low.price > prior_low.price
        lower_highs = last_high.price < prior_high.price
        lower_lows = last_low.price < prior_low.price
        bullish_structure = higher_highs and higher_lows
        bearish_structure = lower_highs and lower_lows

        break_up_level = last_high.price
        break_down_level = last_low.price
        displacement = self.displacement_atr * atr_value
        broke_up = price > break_up_level + displacement and body_ratio >= self.min_body_ratio
        broke_down = price < break_down_level - displacement and body_ratio >= self.min_body_ratio

        # A break is only meaningful when the broken swing is in the past.
        break_is_recent = last_high.index <= context.decision_index - 1
        break_down_is_recent = last_low.index <= context.decision_index - 1

        conditions: dict[str, Any] = {
            "atr": round(atr_value, 8),
            "last_swing_high": round(last_high.price, 8),
            "last_swing_low": round(last_low.price, 8),
            "higher_highs": higher_highs,
            "higher_lows": higher_lows,
            "lower_highs": lower_highs,
            "lower_lows": lower_lows,
            "break_up_level": round(break_up_level, 8),
            "break_down_level": round(break_down_level, 8),
            "displacement_atr": self.displacement_atr,
            "body_ratio": round(body_ratio, 3),
            "upper_wick_ratio": round(upper_wick, 3),
            "lower_wick_ratio": round(lower_wick, 3),
        }
        reasons: list[str] = []

        direction = Direction.NEUTRAL
        strength = 0.0
        base = 0.30
        if broke_up and break_is_recent and (bullish_structure or lower_highs):
            direction = Direction.CALL
            strength = base
            reasons.append(f"break of structure above {break_up_level:.5f}")
            if bullish_structure:
                strength += 0.20
                reasons.append("confirmed higher highs and higher lows")
            if lower_highs and not bullish_structure:
                strength += 0.12
                reasons.append("change of character: prior lower-high series broken")
            if body_ratio >= 0.6:
                strength += 0.08
                reasons.append("displacement candle with dominant body")
        elif broke_down and break_down_is_recent and (bearish_structure or higher_lows):
            direction = Direction.PUT
            strength = base
            reasons.append(f"break of structure below {break_down_level:.5f}")
            if bearish_structure:
                strength += 0.20
                reasons.append("confirmed lower highs and lower lows")
            if higher_lows and not bearish_structure:
                strength += 0.12
                reasons.append("change of character: prior higher-low series broken")
            if body_ratio >= 0.6:
                strength += 0.08
                reasons.append("displacement candle with dominant body")
        elif bullish_structure and lower_wick >= 0.55 and body_ratio <= 0.45:
            direction = Direction.CALL
            strength = base + 0.10
            reasons.append("bullish structure with a rejection wick into demand")
        elif bearish_structure and upper_wick >= 0.55 and body_ratio <= 0.45:
            direction = Direction.PUT
            strength = base + 0.10
            reasons.append("bearish structure with a rejection wick into supply")

        if direction is Direction.NEUTRAL:
            return self._abstain(
                context,
                "no_decisive_structure",
                conditions=conditions,
            )

        strength += 0.10 * min(
            1.0,
            abs(price - (break_up_level if direction is Direction.CALL else break_down_level))
            / (2 * atr_value),
        )
        reference_level = break_up_level if direction is Direction.CALL else break_down_level
        invalidators = [
            f"close back inside structure beyond {reference_level:.5f}",
            "opposing swing formed within the next two bars",
        ]
        conditions["distance_to_level_atr"] = round(
            abs(price - (break_up_level if direction is Direction.CALL else break_down_level)) / atr_value,
            3,
        )
        return self._evaluation(
            context,
            direction=direction,
            strength=min(0.9, strength),
            reasons=reasons,
            conditions=conditions,
            invalidators=invalidators,
        )


def swing_summary(context: MarketContext) -> dict[str, float | int]:
    """Diagnostics helper used by the GUI strategy monitor."""
    highs, lows = context.confirmed_swings()
    return {
        "swing_highs": len(highs),
        "swing_lows": len(lows),
        "last_high": highs[-1].price if highs else float("nan"),
        "last_low": lows[-1].price if lows else float("nan"),
        "atr": context.atr_value if np.isfinite(context.atr_value) else float("nan"),
    }
