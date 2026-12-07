"""Five independent strategy engines.

Strategies are pure functions of a :class:`~binary_bot.strategies.types.MarketContext`
that ends at the decision bar. They never mutate state and never see the future,
which is what allows the live engine and the backtester to share the same code.
"""

from binary_bot.strategies.types import (
    Direction,
    MarketContext,
    MarketRegime,
    RegimeAssessment,
    StrategyEvaluation,
    StrategyParams,
)

__all__ = [
    "Direction",
    "MarketContext",
    "MarketRegime",
    "RegimeAssessment",
    "StrategyEvaluation",
    "StrategyParams",
]
