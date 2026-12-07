"""Time helpers.

Conventions used across the project:

* ``datetime`` objects are always timezone-aware and normally UTC.
* MT5 returns broker-server timestamps as epoch seconds. They are *not* UTC
  unless the broker server runs on UTC; :class:`~binary_bot.synchronization.time_sync.TimeSync`
  converts them using a measured offset.
* Naive datetimes are rejected at the boundaries of the system.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

SECONDS_PER_MINUTE = 60
MINUTE = timedelta(minutes=1)
SECOND = timedelta(seconds=1)


def utc_now() -> datetime:
    """Current UTC time (aware)."""
    return datetime.now(tz=UTC)


def ensure_utc(value: datetime) -> datetime:
    """Return ``value`` as an aware UTC datetime.

    Naive datetimes are interpreted as UTC, which is the project-wide storage
    convention, and are explicitly re-tagged rather than shifted.
    """
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def floor_minute(value: datetime) -> datetime:
    """Floor an aware datetime to the start of its minute in UTC."""
    utc_value = ensure_utc(value)
    return utc_value.replace(second=0, microsecond=0)


def floor_minute_epoch(epoch_seconds: float) -> float:
    """Floor an epoch timestamp (anything) to the start of its UTC minute."""
    return float(int(epoch_seconds) // SECONDS_PER_MINUTE * SECONDS_PER_MINUTE)


def next_minute_boundary(value: datetime) -> datetime:
    """Smallest minute boundary strictly greater than ``value``."""
    return floor_minute(value) + MINUTE


def epoch_to_utc(epoch_seconds: float) -> datetime:
    """Epoch seconds to aware UTC datetime."""
    return datetime.fromtimestamp(float(epoch_seconds), tz=UTC)


def utc_to_epoch(value: datetime) -> float:
    """Aware datetime to epoch seconds."""
    return ensure_utc(value).timestamp()


def to_local(value: datetime, tz: object | None = None) -> datetime:
    """Convert to the local display timezone (Windows local time by default)."""
    utc_value = ensure_utc(value)
    if tz is None:
        return utc_value.astimezone()
    return utc_value.astimezone(tz)  # type: ignore[arg-type]


def format_local(value: datetime | None, *, with_seconds: bool = True) -> str:
    """Human-readable local time, or an em dash when unknown."""
    if value is None:
        return "—"
    fmt = "%H:%M:%S" if with_seconds else "%H:%M"
    return to_local(value).strftime(fmt)


def format_utc(value: datetime | None, *, with_seconds: bool = True) -> str:
    """Human-readable UTC timestamp."""
    if value is None:
        return "—"
    fmt = "%Y-%m-%d %H:%M:%S" if with_seconds else "%Y-%m-%d %H:%M"
    return ensure_utc(value).strftime(fmt) + "Z"


def format_local_datetime(value: datetime | None) -> str:
    if value is None:
        return "—"
    return to_local(value).strftime("%Y-%m-%d %H:%M:%S")


def seconds_between(later: datetime, earlier: datetime) -> float:
    """Signed difference in seconds, ``later - earlier``."""
    return (ensure_utc(later) - ensure_utc(earlier)).total_seconds()


def date_range_days(end: date, days: int) -> tuple[date, date]:
    """Inclusive ``(start, end)`` covering ``days`` days ending at ``end``."""
    if days <= 0:
        raise ValueError("days must be positive")
    return end - timedelta(days=days - 1), end
