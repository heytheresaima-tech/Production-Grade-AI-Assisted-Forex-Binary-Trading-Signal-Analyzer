"""Deterministic replay of a historical dataset.

Replay exists so the full application (including the GUI and the signal
pipeline) can be exercised without a live terminal, and so research can verify
that the live code path behaves as expected. It is **never** silent:

* the data source reports ``server = "replay"`` and ``source = "replay"`` on
  every tick, and the GUI shows a persistent banner;
* signals generated in replay mode are stored with ``data_mode = 'replay'`` and
  excluded from live statistics.

Ticks are derived from stored candle closes — they are historical, not
simulated live prices, and are labelled as such.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta
from pathlib import Path

from binary_bot.core.exceptions import DataUnavailableError
from binary_bot.data.historical_data import align_symbols, load_bars
from binary_bot.data.models import BarSeries, Tick
from binary_bot.data.mt5_connector import ConnectionState, SymbolMeta, TerminalDiagnostics
from binary_bot.synchronization.clock import Clock, SystemClock
from binary_bot.synchronization.time_sync import TimeSync
from binary_bot.utils.logging import get_logger
from binary_bot.utils.timeutil import ensure_utc, floor_minute

MINUTE_SECONDS = 60


class ReplayFinishedError(DataUnavailableError):
    """The replay cursor passed the end of the dataset."""


class ReplayDataSource:
    """Market data source that replays stored M1 bars."""

    def __init__(
        self,
        *,
        dataset_path: str | Path,
        symbols: tuple[str, ...],
        clock: Clock | None = None,
        start_utc: datetime | None = None,
        speed: float = 1.0,
        warmup_bars: int = 300,
    ) -> None:
        if speed <= 0:
            raise ValueError("speed must be positive")
        self._warmup_bars = max(0, int(warmup_bars))
        self._dataset_path = Path(dataset_path)
        self._symbols = tuple(symbols)
        self._clock: Clock = clock or SystemClock()
        self._speed = speed
        self.time_sync = TimeSync()
        self._lock = threading.RLock()
        self._series: dict[str, BarSeries] = {}
        self._cursor: datetime | None = ensure_utc(start_utc) if start_utc else None
        self._state = ConnectionState.UNKNOWN
        self._started_at: datetime | None = None
        self._manifest: dict[str, object] = {}
        self._log = get_logger("market_data")

    # ------------------------------------------------------------------ start
    def start(self) -> ConnectionState:
        try:
            loaded = load_bars(self._dataset_path)
            self._series = align_symbols(loaded, self._symbols)
            self._manifest = self._read_manifest()
        except DataUnavailableError as exc:
            self._log.error("Replay dataset unavailable: %s", exc.user_message())
            self._state = ConnectionState.ERROR
            return self._state
        firsts = [series.first_time_utc for series in self._series.values() if series.first_time_utc]
        if not firsts:
            self._state = ConnectionState.ERROR
            return self._state
        with self._lock:
            if self._cursor is None:
                # Start far enough in for strategies to have history.
                self._cursor = min(firsts) + timedelta(minutes=self._warmup_bars)
            self._started_at = self._clock.now_utc()
            self._state = ConnectionState.CONNECTED
        self._log.info(
            "Replay started: %d symbols from %s",
            len(self._series),
            self._dataset_path,
            extra={"extra_fields": {"symbols": sorted(self._series)}},
        )
        return self._state

    def stop(self, *, quiet: bool = False) -> None:
        with self._lock:
            self._state = ConnectionState.STOPPED
        if not quiet and self._started_at is not None:
            self._log.info("Replay stopped")

    # ------------------------------------------------------------------ state
    @property
    def state(self) -> ConnectionState:
        with self._lock:
            return self._state

    @property
    def symbols(self) -> dict[str, str]:
        return {symbol: symbol for symbol in self._series}

    @property
    def missing_symbols(self) -> tuple[str, ...]:
        return tuple(symbol for symbol in self._symbols if symbol not in self._series)

    @property
    def is_replay(self) -> bool:
        return True

    def current_time_utc(self) -> datetime:
        """The replay clock's "now" (the boundary of the candle being formed)."""
        with self._lock:
            return self._cursor or self._clock.now_utc()

    @property
    def cursor(self) -> datetime | None:
        with self._lock:
            return self._cursor

    @property
    def dataset_path(self) -> Path:
        return self._dataset_path

    def is_healthy(self) -> bool:
        return self.state == ConnectionState.CONNECTED

    def verify_connection(self) -> bool:
        return self.is_healthy()

    def try_reconnect(self, *, now_monotonic: float | None = None) -> bool:
        del now_monotonic
        return self.start() == ConnectionState.CONNECTED

    def symbol_meta(self, canonical: str) -> SymbolMeta | None:
        series = self._series.get(canonical)
        if series is None or series.is_empty:
            return None
        last_close = float(series.close[-1])
        digits = 3 if canonical.endswith("JPY") else 5
        point = 10 ** (-digits)
        del last_close
        return SymbolMeta(canonical=canonical, broker_symbol=canonical, point=point, digits=digits)

    # ----------------------------------------------------------------- cursor
    def advance(self, minutes: int = 1) -> None:
        with self._lock:
            if self._cursor is None:
                return
            self._cursor = self._cursor + timedelta(minutes=minutes * self._speed)

    def set_cursor(self, value: datetime) -> None:
        with self._lock:
            self._cursor = ensure_utc(value)

    def dataset_range(self) -> tuple[datetime | None, datetime | None]:
        if not self._series:
            return None, None
        starts = [series.first_time_utc for series in self._series.values() if series.first_time_utc]
        ends = [series.last_time_utc for series in self._series.values() if series.last_time_utc]
        return min(starts), max(ends)

    def is_finished(self) -> bool:
        _, end = self.dataset_range()
        cursor = self.cursor
        if end is None or cursor is None:
            return True
        return cursor > end

    # -------------------------------------------------------------------- data
    def _series_for(self, canonical: str) -> BarSeries:
        series = self._series.get(canonical)
        if series is None:
            raise DataUnavailableError(f"Symbol {canonical} is not present in the replay dataset")
        return series

    def bars(self, canonical: str, count: int = 1500) -> BarSeries:
        """Bars up to the cursor, including the candle currently being formed.

        The monitor removes the forming candle before analysis, exactly as it
        does for MT5 data, so both sources take the same code path.
        """
        series = self._series_for(canonical)
        cursor = self.cursor
        if cursor is None:
            return BarSeries.empty(canonical)
        cutoff = int(ensure_utc(cursor).timestamp())
        return series.upto(cutoff, inclusive=True).tail(count)

    def history(self, canonical: str, start: datetime, end: datetime) -> BarSeries:
        series = self._series_for(canonical)
        lower = series.upto(int(ensure_utc(start).timestamp()), inclusive=True)
        upper_index = len(lower)
        return series.slice(0, upper_index).upto(int(ensure_utc(end).timestamp()), inclusive=True)

    def latest_tick(self, canonical: str) -> Tick:
        """Reference tick at the playhead, derived from the last known close.

        The timestamp is the playhead itself (never the candle's close time, which
        would sit in the future) so tick-age gates and entry-tick matching behave
        exactly as they do for live quotes.
        """
        series = self._series_for(canonical)
        cursor = self.cursor
        if cursor is None:
            raise ReplayFinishedError("Replay cursor is not initialised")
        # Only fully closed candles are observable: the forming candle's close
        # is the future, and using it would leak the outcome into the entry.
        cutoff = int(floor_minute(ensure_utc(cursor)).timestamp())
        available = series.upto(cutoff, inclusive=False)
        if available.is_empty:
            raise ReplayFinishedError("Replay cursor is before the first candle")
        close = float(available.close[-1])
        spread_points = float(available.spread_points[-1]) if len(available.spread_points) else 10.0
        point = 0.001 if canonical.endswith("JPY") else 0.00001
        spread = max(spread_points, 1.0) * point
        half = spread / 2.0
        return Tick(
            symbol=canonical,
            bid=close - half,
            ask=close + half,
            time_utc=ensure_utc(cursor),
            volume=0.0,
            received_at=self._clock.now_utc(),
            source="replay",
        )

    def diagnostics(self) -> TerminalDiagnostics:
        return TerminalDiagnostics(
            state=self.state,
            checked_at=self._clock.now_utc(),
            terminal_path=None,
            terminal_build=None,
            terminal_company="Replay dataset (historical data, not live)",
            server="replay",
            terminal_connected=self.state == ConnectionState.CONNECTED,
            python_version="",
            mt5_package_version=None,
            symbols=self.symbols,
            missing_symbols=self.missing_symbols,
            last_error=None,
            time_sync={"offset_hours": 0.0, "synchronised": True, "replay": True},
            reconnect_attempts=0,
        )

    def _read_manifest(self) -> dict[str, object]:
        path = self._dataset_path / "manifest.json"
        if not path.is_file():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self._log.warning("Replay dataset manifest unreadable: %s", path)
            return {}
        return payload if isinstance(payload, dict) else {}

    @property
    def synthetic(self) -> bool:
        """Whether the loaded dataset is artificial (must be labelled as such)."""
        return bool(self._manifest.get("synthetic", False))

    def describe_dataset(self) -> dict[str, object]:
        start, end = self.dataset_range()
        return {
            "path": str(self._dataset_path),
            "symbols": sorted(self._series),
            "start_utc": start.isoformat() if start else None,
            "end_utc": end.isoformat() if end else None,
            "cursor_utc": self.cursor.isoformat() if self.cursor else None,
            "synthetic": self.synthetic,
        }
