"""Walk-forward / out-of-sample evaluation.

Important honesty note: the shipped strategies have **fixed** parameters. They
are not fitted on a training window, so the "train" segment is reported as an
in-sample reference only; the out-of-sample verdict comes from the test
segments, which are never used to choose anything. This is stated explicitly in
the generated reports so nobody mistakes the windows for parameter optimisation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from binary_bot.research.backtester import BacktestResult, Trade
from binary_bot.research.performance import PerformanceSummary, compute_performance


@dataclass(frozen=True, slots=True)
class Window:
    index: int
    train_start: datetime
    train_end: datetime
    test_start: datetime
    test_end: datetime
    train_performance: PerformanceSummary
    test_performance: PerformanceSummary

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "train_start_utc": self.train_start.isoformat(),
            "train_end_utc": self.train_end.isoformat(),
            "test_start_utc": self.test_start.isoformat(),
            "test_end_utc": self.test_end.isoformat(),
            "train": self.train_performance.to_dict(),
            "test": self.test_performance.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class WalkForwardResult:
    windows: tuple[Window, ...]
    aggregate_test: PerformanceSummary
    payout_ratio: float
    train_days: int
    test_days: int
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "train_days": self.train_days,
            "test_days": self.test_days,
            "payout_ratio": self.payout_ratio,
            "aggregate_test": self.aggregate_test.to_dict(),
            "windows": [window.to_dict() for window in self.windows],
            "notes": list(self.notes),
        }

    @property
    def positive_windows(self) -> int:
        return sum(
            1
            for window in self.windows
            if window.test_performance.win_rate is not None
            and window.test_performance.win_rate > window.test_performance.breakeven_win_rate
        )

    @property
    def windows_with_sample(self) -> int:
        return sum(1 for window in self.windows if window.test_performance.resolved >= 30)


class WalkForwardAnalyzer:
    """Partitions backtest trades into rolling train/test windows."""

    def __init__(self, *, train_days: int = 60, test_days: int = 20) -> None:
        if train_days <= 0 or test_days <= 0:
            raise ValueError("window sizes must be positive")
        self.train_days = train_days
        self.test_days = test_days

    def run(self, result: BacktestResult) -> WalkForwardResult:
        trades = list(result.trades)
        if not trades:
            empty = compute_performance([], payout_ratio=result.config.payout_ratio)
            return WalkForwardResult(
                windows=(),
                aggregate_test=empty,
                payout_ratio=result.config.payout_ratio,
                train_days=self.train_days,
                test_days=self.test_days,
                notes=("no trades were produced by the backtest",),
            )
        cursor = min(trade.entry_time_utc for trade in trades)
        end = max(trade.entry_time_utc for trade in trades)
        test_span = timedelta(days=self.test_days)
        train_span = timedelta(days=self.train_days)
        windows: list[Window] = []
        index = 0
        test_rows: list[dict[str, Any]] = []
        while cursor + test_span <= end + test_span:
            test_start = cursor
            test_end = test_start + test_span
            train_start = test_start - train_span
            train_trades = [trade for trade in trades if train_start <= trade.entry_time_utc < test_start]
            test_trades = [trade for trade in trades if test_start <= trade.entry_time_utc < test_end]
            if not test_trades:
                cursor = test_end
                index += 1
                continue
            windows.append(
                Window(
                    index=index,
                    train_start=train_start,
                    train_end=test_start,
                    test_start=test_start,
                    test_end=test_end,
                    train_performance=_metrics(train_trades, result.config.payout_ratio),
                    test_performance=_metrics(test_trades, result.config.payout_ratio),
                )
            )
            test_rows.extend(_rows(test_trades))
            cursor = test_end
            index += 1
            if cursor > end:
                break
        aggregate = compute_performance(test_rows, payout_ratio=result.config.payout_ratio)
        return WalkForwardResult(
            windows=tuple(windows),
            aggregate_test=aggregate,
            payout_ratio=result.config.payout_ratio,
            train_days=self.train_days,
            test_days=self.test_days,
            notes=(
                "strategy parameters are fixed; train windows are in-sample reference only",
                "test windows are never used for any selection decision",
            ),
        )


def _rows(trades: list[Trade]) -> list[dict[str, Any]]:
    return [
        {
            "symbol": trade.symbol,
            "direction": trade.direction.value,
            "trigger_strategy": trade.trigger_strategy,
            "regime": trade.regime.value,
            "strength": trade.strength,
            "published_at_utc": trade.entry_time_utc.isoformat(),
            "outcome": trade.outcome,
        }
        for trade in trades
    ]


def _metrics(trades: list[Trade], payout_ratio: float) -> PerformanceSummary:
    return compute_performance(_rows(trades), payout_ratio=payout_ratio)
