"""Market-data validation.

Rules (all fail closed — bad data never reaches a strategy):

* prices finite and strictly positive
* ``high >= max(open, close)``, ``low <= min(open, close)``, ``high >= low``
* non-negative volume and spread
* timestamps aligned to the minute, strictly increasing (enforced by
  :class:`~binary_bot.data.models.BarSeries` as well)
* the most recent tick is younger than ``max_tick_age_s``
* spread is within ``max_spread_points``
* enough completed bars for the strategy set
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import numpy as np

from binary_bot.data.models import BarSeries, DataQuality, Tick
from binary_bot.utils.timeutil import ensure_utc, utc_now

MINUTE_SECONDS = 60


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    code: str
    detail: str


def validate_tick(
    tick: Tick | None,
    *,
    now_utc: datetime | None = None,
    max_age_s: float = 5.0,
) -> list[ValidationIssue]:
    """Validate a tick for freshness and sanity."""
    issues: list[ValidationIssue] = []
    if tick is None:
        return [ValidationIssue("no_tick", "no tick received for this symbol")]
    if not tick.is_valid():
        issues.append(
            ValidationIssue("invalid_prices", f"bid={tick.bid!r} ask={tick.ask!r} is not a valid quote")
        )
    age = tick.age_seconds(ensure_utc(now_utc) if now_utc is not None else utc_now())
    if age > max_age_s:
        issues.append(ValidationIssue("stale_tick", f"last tick is {age:.1f}s old (limit {max_age_s:.1f}s)"))
    return issues


def validate_bars(series: BarSeries) -> list[ValidationIssue]:
    """Structural validation of a bar series."""
    issues: list[ValidationIssue] = []
    if len(series) == 0:
        return [ValidationIssue("empty_history", "no completed candles available")]

    for name, array in (
        ("open", series.open),
        ("high", series.high),
        ("low", series.low),
        ("close", series.close),
        ("tick_volume", series.tick_volume),
        ("spread_points", series.spread_points),
    ):
        if not np.all(np.isfinite(array)):
            issues.append(ValidationIssue("non_finite", f"'{name}' contains NaN or infinite values"))
    if (
        np.any(series.open <= 0)
        or np.any(series.high <= 0)
        or np.any(series.low <= 0)
        or np.any(series.close <= 0)
    ):
        issues.append(ValidationIssue("non_positive_price", "prices must be strictly positive"))
    if np.any(series.high < series.low):
        issues.append(ValidationIssue("high_below_low", "high < low in at least one candle"))
    if np.any(series.high < np.maximum(series.open, series.close) - 1e-12):
        issues.append(ValidationIssue("invalid_high", "high < max(open, close) in at least one candle"))
    if np.any(series.low > np.minimum(series.open, series.close) + 1e-12):
        issues.append(ValidationIssue("invalid_low", "low > min(open, close) in at least one candle"))
    if np.any(series.tick_volume < 0):
        issues.append(ValidationIssue("negative_volume", "negative tick volume"))
    if np.any(series.spread_points < 0):
        issues.append(ValidationIssue("negative_spread", "negative spread"))
    if len(series) > 1:
        diffs = np.diff(series.time_utc)
        if np.any(diffs % MINUTE_SECONDS != 0):
            issues.append(ValidationIssue("misaligned_time", "candle timestamps are not minute-aligned"))
        if np.any(diffs <= 0):
            issues.append(
                ValidationIssue("non_monotonic_time", "candle timestamps are not strictly increasing")
            )
    return issues


def detect_gaps(series: BarSeries, *, max_gap_minutes: int = 10) -> list[tuple[int, int]]:
    """Return ``(start_epoch, missing_minutes)`` for unusually large gaps.

    Weekend and holiday gaps are normal in FX; this is diagnostic information
    only (used by the data-health view), never a signal gate.
    """
    if len(series) < 2:
        return []
    diffs = np.diff(series.time_utc) // MINUTE_SECONDS
    gaps: list[tuple[int, int]] = []
    for index, missing in enumerate(diffs):
        if missing > max_gap_minutes:
            gaps.append((int(series.time_utc[index]), int(missing - 1)))
    return gaps


def assess_quality(
    series: BarSeries,
    *,
    tick: Tick | None,
    now_utc: datetime | None = None,
    max_tick_age_s: float = 5.0,
    min_history_bars: int = 500,
    max_spread_points: int = 30,
    point_size: float | None = None,
    require_tick: bool = True,
) -> DataQuality:
    """Full pre-analysis quality assessment for one symbol."""
    reference = ensure_utc(now_utc) if now_utc is not None else utc_now()
    issues: list[str] = []

    if len(series) < min_history_bars:
        issues.append(f"insufficient_history:{len(series)}<{min_history_bars}")

    bar_issues = validate_bars(series)
    issues.extend(f"{issue.code}:{issue.detail}" for issue in bar_issues)

    last_tick_age: float | None = None
    spread_points: float | None = None
    if require_tick:
        tick_issues = validate_tick(tick, now_utc=reference, max_age_s=max_tick_age_s)
        issues.extend(f"{issue.code}:{issue.detail}" for issue in tick_issues)
        if tick is not None:
            last_tick_age = tick.age_seconds(reference)
            spread_points = tick.spread / point_size if point_size and point_size > 0 else tick.spread
            if max_spread_points and spread_points is not None and spread_points > max_spread_points:
                issues.append(f"spread_too_wide:{spread_points:.1f}>{max_spread_points} points")

    bars = len(series)
    if issues:
        return DataQuality.degraded(
            issues, last_tick_age_s=last_tick_age, spread_points=spread_points, bars=bars
        )
    return DataQuality.ok(
        last_tick_age_s=last_tick_age if last_tick_age is not None else 0.0,
        spread_points=spread_points if spread_points is not None else 0.0,
        bars=bars,
    )


def reject_duplicate_or_out_of_order(
    series: BarSeries,
    reference_epoch: int,
) -> bool:
    """True when ``reference_epoch`` is newer than the series' last bar."""
    if series.is_empty:
        return True
    return int(reference_epoch) > int(series.time_utc[-1])
