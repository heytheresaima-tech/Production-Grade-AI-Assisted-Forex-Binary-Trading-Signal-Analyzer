"""Strategy 5 — Quantitative statistical pattern engine (**research only**).

Hypothesis
----------
Short-horizon return signs may show conditional dependence: after a bar with a
given direction and magnitude (relative to recent volatility), the probability
of the next bar closing up may differ from 50%. The engine estimates that
conditional probability from a *trailing* sample only, with Laplace smoothing,
and requires the Wilson confidence interval to exclude 50% before it emits
anything.

Status: **research only / disabled by default.**
The engine is implemented and unit-tested, but it has not passed the project's
out-of-sample acceptance gate (see ``docs/STRATEGIES.md``), therefore
``production_ready = False`` and ``config.default_config.toml`` disables it.
No machine-learning model is used; a model would need a documented feature set,
training window and retraining procedure before it could be enabled.
"""

from __future__ import annotations

from typing import Any, ClassVar

import numpy as np

from binary_bot.indicators.statistics import rolling_autocorrelation, wilson_interval
from binary_bot.strategies.base import Strategy
from binary_bot.strategies.types import Direction, MarketContext, StrategyEvaluation


class StatisticalStrategy(Strategy):
    """Conditional return-probability engine with statistical gating."""

    strategy_id: ClassVar[str] = "statistical"
    display_name: ClassVar[str] = "Statistical Pattern"
    summary: ClassVar[str] = (
        "Trailing conditional return probabilities with Wilson intervals, "
        "volatility-adjusted states and autocorrelation diagnostics. Research only."
    )
    min_bars: ClassVar[int] = 300
    production_ready: ClassVar[bool] = False

    lookback: ClassVar[int] = 3000
    min_samples: ClassVar[int] = 60
    probability_edge: ClassVar[float] = 0.02
    confidence: ClassVar[float] = 0.95

    def evaluate(self, context: MarketContext) -> StrategyEvaluation:
        required = max(self.min_bars, context.params.stat_min_samples)
        if context.length < required:
            return self._abstain(
                context,
                f"insufficient_samples ({context.length}<{required})",
                conditions={"required_bars": required},
            )
        prices = context.close
        if np.any(prices <= 0):
            return self._abstain(context, "invalid_prices")

        with np.errstate(divide="ignore", invalid="ignore"):
            returns = np.diff(np.log(prices))
        returns = returns[np.isfinite(returns)]
        if returns.size < required:
            return self._abstain(context, f"insufficient_samples ({returns.size}<{required})")

        window = returns[-self.lookback :]
        volatility = float(np.std(window, ddof=1))
        if volatility <= 0:
            return self._abstain(context, "zero_volatility")

        def bucket(value: float) -> tuple[int, int]:
            sign = 1 if value > 0 else (-1 if value < 0 else 0)
            magnitude = abs(value) / volatility
            level = 0 if magnitude < 0.5 else (1 if magnitude < 1.5 else 2)
            return sign, level

        current_state = bucket(window[-1])
        ups = 0
        samples = 0
        for index in range(len(window) - 1):
            if bucket(window[index]) != current_state:
                continue
            samples += 1
            if window[index + 1] > 0:
                ups += 1

        conditions: dict[str, Any] = {
            "state_sign": current_state[0],
            "state_magnitude": current_state[1],
            "samples": samples,
            "ups": ups,
            "volatility": round(volatility, 8),
            "lookback": len(window),
        }
        if samples < self.min_samples:
            return self._abstain(
                context,
                f"insufficient_state_samples ({samples}<{self.min_samples})",
                conditions=conditions,
            )

        probability_up = (ups + 1.0) / (samples + 2.0)
        lower, upper = wilson_interval(ups, samples, confidence=self.confidence)
        conditions.update(
            {
                "probability_up": round(probability_up, 4),
                "wilson_low": round(lower, 4),
                "wilson_high": round(upper, 4),
            }
        )

        autocorrelation = self._last(rolling_autocorrelation(window, lag=1, window=120))
        if autocorrelation is not None:
            conditions["autocorrelation_lag1"] = round(autocorrelation, 4)

        if lower > 0.5 + self.probability_edge:
            direction = Direction.CALL
            edge = lower - 0.5
            reasons = [
                f"conditional P(up) = {probability_up:.1%} over {samples} comparable bars",
                f"Wilson {self.confidence:.0%} lower bound {lower:.1%} exceeds 50%",
            ]
        elif upper < 0.5 - self.probability_edge:
            direction = Direction.PUT
            edge = 0.5 - upper
            reasons = [
                f"conditional P(up) = {probability_up:.1%} over {samples} comparable bars",
                f"Wilson {self.confidence:.0%} upper bound {upper:.1%} below 50%",
            ]
        else:
            return self._abstain(
                context,
                f"no_statistical_edge (interval {lower:.1%}–{upper:.1%} includes 50%)",
                conditions=conditions,
            )

        strength = min(0.7, 0.20 + 2.0 * edge + 0.10 * min(1.0, samples / 500.0))
        if autocorrelation is not None and abs(autocorrelation) > 0.02:
            agrees = autocorrelation > 0 if direction is Direction.CALL else autocorrelation < 0
            if agrees:
                strength += 0.05
                reasons.append(f"lag-1 autocorrelation {autocorrelation:+.3f} supports persistence")
            else:
                strength -= 0.05
                reasons.append(f"lag-1 autocorrelation {autocorrelation:+.3f} opposes persistence")
        reasons.append("research-only engine: not part of the validated production set")
        return self._evaluation(
            context,
            direction=direction,
            strength=strength,
            reasons=reasons,
            conditions=conditions,
            invalidators=[
                "fewer than 60 comparable bars",
                "volatility regime shift invalidates the sample",
            ],
        )
