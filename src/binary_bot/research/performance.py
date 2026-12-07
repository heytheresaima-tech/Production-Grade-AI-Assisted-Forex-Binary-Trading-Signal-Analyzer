"""Performance metrics.

Honesty rules encoded here:

* a *resolved* outcome is strictly separated from *pending*/unresolved signals;
* ties are reported and excluded from the win rate denominator (documented);
* every win rate carries a Wilson confidence interval and its sample size;
* profitability is never asserted from a win rate alone — the break-even win
  rate for the stated payout ratio is always shown next to it.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from binary_bot.indicators.statistics import wilson_interval

OUTCOME_WIN = "win"
OUTCOME_LOSS = "loss"
OUTCOME_TIE = "tie"


@dataclass(frozen=True, slots=True)
class GroupPerformance:
    """Aggregated performance for one grouping key."""

    key: str
    signals: int
    wins: int
    losses: int
    ties: int
    win_rate: float | None
    win_rate_ci: tuple[float, float] | None
    sample_ok: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "signals": self.signals,
            "wins": self.wins,
            "losses": self.losses,
            "ties": self.ties,
            "win_rate": round(self.win_rate, 4) if self.win_rate is not None else None,
            "win_rate_ci": [round(value, 4) for value in self.win_rate_ci] if self.win_rate_ci else None,
            "sample_ok": self.sample_ok,
        }


@dataclass(frozen=True, slots=True)
class CalibrationBucket:
    lower: float
    upper: float
    signals: int
    wins: int
    win_rate: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "range": f"{self.lower:.2f}-{self.upper:.2f}",
            "signals": self.signals,
            "wins": self.wins,
            "win_rate": round(self.win_rate, 4) if self.win_rate is not None else None,
        }


@dataclass(frozen=True, slots=True)
class PerformanceSummary:
    """Complete performance picture for a scope (live or research)."""

    total_signals: int
    call_signals: int
    put_signals: int
    resolved: int
    wins: int
    losses: int
    ties: int
    unresolved: int
    win_rate: float | None
    win_rate_ci: tuple[float, float] | None
    breakeven_win_rate: float
    edge: float | None
    expectancy: float | None
    max_losing_streak: int
    max_winning_streak: int
    average_strength: float | None
    signals_per_day: float | None
    first_signal_utc: datetime | None
    last_signal_utc: datetime | None
    by_symbol: dict[str, GroupPerformance] = field(default_factory=dict)
    by_strategy: dict[str, GroupPerformance] = field(default_factory=dict)
    by_regime: dict[str, GroupPerformance] = field(default_factory=dict)
    by_direction: dict[str, GroupPerformance] = field(default_factory=dict)
    calibration: tuple[CalibrationBucket, ...] = ()
    min_sample: int = 100

    @property
    def statistically_meaningful(self) -> bool:
        return self.resolved >= self.min_sample

    @property
    def sample_warning(self) -> str | None:
        """Plain-language caveat shown wherever the numbers are displayed."""
        if self.resolved >= self.min_sample:
            return None
        return (
            f"only {self.resolved} resolved signal(s); at least {self.min_sample} are required "
            "before any of these numbers should be treated as evidence"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_signals": self.total_signals,
            "call_signals": self.call_signals,
            "put_signals": self.put_signals,
            "resolved": self.resolved,
            "wins": self.wins,
            "losses": self.losses,
            "ties": self.ties,
            "unresolved": self.unresolved,
            "win_rate": round(self.win_rate, 4) if self.win_rate is not None else None,
            "win_rate_ci": [round(value, 4) for value in self.win_rate_ci] if self.win_rate_ci else None,
            "breakeven_win_rate": round(self.breakeven_win_rate, 4),
            "edge": round(self.edge, 4) if self.edge is not None else None,
            "expectancy": round(self.expectancy, 4) if self.expectancy is not None else None,
            "max_losing_streak": self.max_losing_streak,
            "max_winning_streak": self.max_winning_streak,
            "average_strength": round(self.average_strength, 4)
            if self.average_strength is not None
            else None,
            "signals_per_day": round(self.signals_per_day, 2) if self.signals_per_day is not None else None,
            "first_signal_utc": self.first_signal_utc.isoformat() if self.first_signal_utc else None,
            "last_signal_utc": self.last_signal_utc.isoformat() if self.last_signal_utc else None,
            "statistically_meaningful": self.statistically_meaningful,
            "min_sample": self.min_sample,
            "by_symbol": {key: value.to_dict() for key, value in self.by_symbol.items()},
            "by_strategy": {key: value.to_dict() for key, value in self.by_strategy.items()},
            "by_regime": {key: value.to_dict() for key, value in self.by_regime.items()},
            "by_direction": {key: value.to_dict() for key, value in self.by_direction.items()},
            "calibration": [bucket.to_dict() for bucket in self.calibration],
        }


def _group(key: str, rows: list[dict[str, Any]], min_sample: int) -> GroupPerformance:
    wins = sum(1 for row in rows if row["outcome"] == OUTCOME_WIN)
    losses = sum(1 for row in rows if row["outcome"] == OUTCOME_LOSS)
    ties = sum(1 for row in rows if row["outcome"] == OUTCOME_TIE)
    decisive = wins + losses
    win_rate = wins / decisive if decisive else None
    interval = wilson_interval(wins, decisive) if decisive >= 10 else None
    return GroupPerformance(
        key=key,
        signals=len(rows),
        wins=wins,
        losses=losses,
        ties=ties,
        win_rate=win_rate,
        win_rate_ci=interval,
        sample_ok=decisive >= min_sample,
    )


def _streaks(rows: list[dict[str, Any]]) -> tuple[int, int]:
    """(max winning streak, max losing streak) in chronological order."""
    max_win = max_loss = current_win = current_loss = 0
    for row in rows:
        outcome = row["outcome"]
        if outcome == OUTCOME_WIN:
            current_win += 1
            current_loss = 0
        elif outcome == OUTCOME_LOSS:
            current_loss += 1
            current_win = 0
        else:
            current_win = 0
            current_loss = 0
        max_win = max(max_win, current_win)
        max_loss = max(max_loss, current_loss)
    return max_win, max_loss


def _calibration(rows: list[dict[str, Any]], buckets: int = 5) -> tuple[CalibrationBucket, ...]:
    grouped: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        strength = row.get("strength")
        if strength is None:
            continue
        index = min(buckets - 1, max(0, int(float(strength) * buckets)))
        grouped[index].append(row)
    result: list[CalibrationBucket] = []
    for index in range(buckets):
        rows_in_bucket = grouped.get(index, [])
        wins = sum(1 for row in rows_in_bucket if row["outcome"] == OUTCOME_WIN)
        decisive = sum(1 for row in rows_in_bucket if row["outcome"] in (OUTCOME_WIN, OUTCOME_LOSS))
        result.append(
            CalibrationBucket(
                lower=index / buckets,
                upper=(index + 1) / buckets,
                signals=len(rows_in_bucket),
                wins=wins,
                win_rate=wins / decisive if decisive else None,
            )
        )
    return tuple(result)


def compute_performance(
    rows: list[dict[str, Any]],
    *,
    total_signals: int | None = None,
    unresolved: int = 0,
    payout_ratio: float = 0.85,
    min_sample: int = 100,
) -> PerformanceSummary:
    """Compute the performance summary from resolved signal rows.

    ``rows`` must contain ``direction``, ``outcome`` (win/loss/tie), ``symbol``,
    ``trigger_strategy``, ``regime``, ``strength`` and ``published_at_utc``.
    Rows must be sorted chronologically for streak calculation.
    """
    ordered = sorted(rows, key=lambda row: str(row.get("published_at_utc", "")))
    resolved_rows = [row for row in ordered if row["outcome"] in (OUTCOME_WIN, OUTCOME_LOSS, OUTCOME_TIE)]
    wins = sum(1 for row in resolved_rows if row["outcome"] == OUTCOME_WIN)
    losses = sum(1 for row in resolved_rows if row["outcome"] == OUTCOME_LOSS)
    ties = sum(1 for row in resolved_rows if row["outcome"] == OUTCOME_TIE)
    decisive = wins + losses
    win_rate = wins / decisive if decisive else None
    interval = wilson_interval(wins, decisive) if decisive >= 10 else None
    breakeven = 1.0 / (1.0 + payout_ratio) if payout_ratio > 0 else 1.0
    edge = win_rate - breakeven if win_rate is not None else None
    expectancy = None
    if decisive:
        expectancy = win_rate * payout_ratio - (1.0 - win_rate)

    by_symbol: dict[str, GroupPerformance] = {}
    by_strategy: dict[str, GroupPerformance] = {}
    by_regime: dict[str, GroupPerformance] = {}
    by_direction: dict[str, GroupPerformance] = {}
    for column, target in (
        ("symbol", by_symbol),
        ("trigger_strategy", by_strategy),
        ("regime", by_regime),
        ("direction", by_direction),
    ):
        buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in resolved_rows:
            buckets[str(row.get(column) or "unknown")].append(row)
        for key, grouped_rows in sorted(buckets.items()):
            target[key] = _group(key, grouped_rows, min_sample)

    max_win_streak, max_loss_streak = _streaks(resolved_rows)
    strengths = [float(row["strength"]) for row in resolved_rows if row.get("strength") is not None]
    first = ordered[0].get("published_at_utc") if ordered else None
    last = ordered[-1].get("published_at_utc") if ordered else None
    span_days = None
    if first and last:
        try:
            start = datetime.fromisoformat(str(first))
            end = datetime.fromisoformat(str(last))
            span_days = max(1.0, (end - start).total_seconds() / 86400.0)
        except ValueError:
            span_days = None
    call_signals = sum(1 for row in ordered if str(row.get("direction")) == "CALL")
    put_signals = sum(1 for row in ordered if str(row.get("direction")) == "PUT")
    total = total_signals if total_signals is not None else len(ordered) + unresolved

    return PerformanceSummary(
        total_signals=total,
        call_signals=call_signals,
        put_signals=put_signals,
        resolved=len(resolved_rows),
        wins=wins,
        losses=losses,
        ties=ties,
        unresolved=unresolved,
        win_rate=win_rate,
        win_rate_ci=interval,
        breakeven_win_rate=breakeven,
        edge=edge,
        expectancy=expectancy,
        max_losing_streak=max_loss_streak,
        max_winning_streak=max_win_streak,
        average_strength=sum(strengths) / len(strengths) if strengths else None,
        signals_per_day=(len(ordered) / span_days) if span_days else None,
        first_signal_utc=datetime.fromisoformat(str(first)) if first else None,
        last_signal_utc=datetime.fromisoformat(str(last)) if last else None,
        by_symbol=by_symbol,
        by_strategy=by_strategy,
        by_regime=by_regime,
        by_direction=by_direction,
        calibration=_calibration(resolved_rows),
        min_sample=min_sample,
    )


def summarise_outcome_counts(counts: dict[str, int], payout_ratio: float) -> dict[str, Any]:
    """Small helper for the dashboard cards (no confidence claims)."""
    wins = counts.get("win", 0)
    losses = counts.get("loss", 0)
    ties = counts.get("tie", 0)
    unresolved = counts.get("unresolved", 0)
    decisive = wins + losses
    return {
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "unresolved": unresolved,
        "win_rate": (wins / decisive) if decisive else None,
        "breakeven_win_rate": 1.0 / (1.0 + payout_ratio) if payout_ratio > 0 else 1.0,
        "resolved": decisive + ties,
    }
