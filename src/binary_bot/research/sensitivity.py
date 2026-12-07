"""Parameter sensitivity analysis.

A strategy that only works for one exact threshold combination is fragile. This
module re-runs the backtest over a small, documented grid and reports how the
result moves. It is a robustness check, **not** a parameter search: the grid is
fixed in advance and the same thresholds are used live.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from binary_bot.data.models import BarSeries
from binary_bot.research.backtester import BacktestConfig, Backtester, BacktestResult


@dataclass(frozen=True, slots=True)
class SensitivityVariant:
    label: str
    overrides: dict[str, Any]
    signals: int
    win_rate: float | None
    edge: float | None
    resolved: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "overrides": self.overrides,
            "signals": self.signals,
            "resolved": self.resolved,
            "win_rate": round(self.win_rate, 4) if self.win_rate is not None else None,
            "edge": round(self.edge, 4) if self.edge is not None else None,
        }


@dataclass(frozen=True, slots=True)
class SensitivityResult:
    variants: tuple[SensitivityVariant, ...]
    baseline: SensitivityVariant

    @property
    def win_rate_spread(self) -> float | None:
        rates = [variant.win_rate for variant in self.variants if variant.win_rate is not None]
        if len(rates) < 2:
            return None
        return max(rates) - min(rates)

    @property
    def stable(self) -> bool:
        spread = self.win_rate_spread
        return spread is not None and spread <= 0.10

    def to_dict(self) -> dict[str, Any]:
        return {
            "baseline": self.baseline.to_dict(),
            "variants": [variant.to_dict() for variant in self.variants],
            "win_rate_spread": round(self.win_rate_spread, 4) if self.win_rate_spread is not None else None,
            "stable": self.stable,
        }


def default_grid(base: BacktestConfig) -> list[tuple[str, BacktestConfig]]:
    """A small, pre-registered grid around the live thresholds."""
    grid: list[tuple[str, BacktestConfig]] = []
    for score in (base.min_score - 0.05, base.min_score, base.min_score + 0.05):
        for agreeing in (base.min_agreeing, base.min_agreeing + 1):
            if score <= 0 or agreeing < 1:
                continue
            grid.append(
                (
                    f"min_score={score:.2f},min_agreeing={agreeing}",
                    replace(base, min_score=round(score, 2), min_agreeing=agreeing),
                )
            )
    return grid


def analyse(
    backtester: Backtester,
    series_by_symbol: dict[str, BarSeries],
    config: BacktestConfig,
    *,
    grid: list[tuple[str, BacktestConfig]] | None = None,
) -> SensitivityResult:
    variants: list[SensitivityVariant] = []
    baseline_variant: SensitivityVariant | None = None
    baseline_key = f"min_score={config.min_score:.2f},min_agreeing={config.min_agreeing}"
    for label, variant_config in grid or default_grid(config):
        result: BacktestResult = backtester.run(series_by_symbol, variant_config)
        performance = result.performance
        variant = SensitivityVariant(
            label=label,
            overrides={
                "min_score": variant_config.min_score,
                "min_agreeing": variant_config.min_agreeing,
            },
            signals=performance.total_signals,
            win_rate=performance.win_rate,
            edge=performance.edge,
            resolved=performance.resolved,
        )
        variants.append(variant)
        if label == baseline_key:
            baseline_variant = variant
    baseline = baseline_variant or SensitivityVariant(
        label=baseline_key,
        overrides={"min_score": config.min_score, "min_agreeing": config.min_agreeing},
        signals=0,
        win_rate=None,
        edge=None,
        resolved=0,
    )
    return SensitivityResult(variants=tuple(variants), baseline=baseline)
