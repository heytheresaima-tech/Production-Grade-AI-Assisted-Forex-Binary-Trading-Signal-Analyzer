"""Strength calibration diagnostics.

The application never presents its strength score as a probability. This module
checks the weaker, honest claim: *do higher-strength signals actually win more
often?* If the monotonicity/ordering check fails, the score is not informative
and must not be shown as if it were.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Any

from binary_bot.indicators.statistics import wilson_interval
from binary_bot.research.backtester import Trade


@dataclass(frozen=True, slots=True)
class CalibrationRow:
    lower: float
    upper: float
    signals: int
    wins: int
    losses: int
    win_rate: float | None
    interval: tuple[float, float] | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "range": f"{self.lower:.2f}-{self.upper:.2f}",
            "signals": self.signals,
            "wins": self.wins,
            "losses": self.losses,
            "win_rate": round(self.win_rate, 4) if self.win_rate is not None else None,
            "interval": [round(value, 4) for value in self.interval] if self.interval else None,
        }


def calibration_table(trades: list[Trade] | tuple[Trade, ...], *, buckets: int = 5) -> list[CalibrationRow]:
    if buckets <= 0:
        raise ValueError("buckets must be positive")
    grouped: dict[int, list[Trade]] = {}
    for trade in trades:
        index = min(buckets - 1, max(0, int(trade.strength * buckets)))
        grouped.setdefault(index, []).append(trade)
    rows: list[CalibrationRow] = []
    for index in range(buckets):
        members = grouped.get(index, [])
        wins = sum(1 for trade in members if trade.outcome == "win")
        losses = sum(1 for trade in members if trade.outcome == "loss")
        decisive = wins + losses
        rows.append(
            CalibrationRow(
                lower=index / buckets,
                upper=(index + 1) / buckets,
                signals=len(members),
                wins=wins,
                losses=losses,
                win_rate=wins / decisive if decisive else None,
                interval=wilson_interval(wins, decisive) if decisive >= 10 else None,
            )
        )
    return rows


def is_ordered(rows: list[CalibrationRow], *, min_sample: int = 20) -> bool:
    """True when win rates are non-decreasing across strength buckets.

    Buckets with fewer than ``min_sample`` decisive outcomes are ignored so the
    check is not driven by noise.
    """
    rates = [
        row.win_rate for row in rows if row.win_rate is not None and (row.wins + row.losses) >= min_sample
    ]
    if len(rates) < 3:
        return False
    return all(later >= earlier - 0.02 for earlier, later in itertools.pairwise(rates))


def summarise(rows: list[CalibrationRow]) -> str:
    lines = ["strength bucket | signals | wins | losses | win rate | 95% interval"]
    for row in rows:
        rate = f"{row.win_rate:.1%}" if row.win_rate is not None else "—"
        interval = f"{row.interval[0]:.1%}–{row.interval[1]:.1%}" if row.interval else "—"
        lines.append(
            f"{row.lower:.2f}-{row.upper:.2f} | {row.signals} | {row.wins} | {row.losses} "
            f"| {rate} | {interval}"
        )
    return "\n".join(lines)
