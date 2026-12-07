"""MetaTrader 5 adapter — read-only market data.

Design rules
------------
* **Read-only.** Only the calls in :data:`ALLOWED_MT5_CALLS` may be used. There
  is no order-send path anywhere in this project, and a test asserts that the
  allow-list contains no trading function.
* **Lazy import.** ``MetaTrader5`` is imported inside methods so that research,
  tests and CI work on machines without the terminal.
* **Explicit states.** "Not installed", "not running", "not connected" and
  "symbol missing" are different states with different user guidance.
* **Broker clock.** Bar/tick times are broker-server epochs; they are converted
  to true UTC through :class:`~binary_bot.synchronization.time_sync.TimeSync`.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

import numpy as np

from binary_bot.core.exceptions import (
    DataUnavailableError,
    MT5Error,
    MT5InitializationError,
    MT5NotInstalledError,
    SymbolUnavailableError,
)
from binary_bot.data.models import BarSeries, Tick
from binary_bot.data.symbol_mapper import SymbolResolution, map_symbols
from binary_bot.synchronization.clock import Clock, SystemClock
from binary_bot.synchronization.time_sync import TimeSync
from binary_bot.utils.logging import get_logger
from binary_bot.utils.timeutil import ensure_utc, utc_now

#: Every MT5 API this application is permitted to call (read-only market data).
ALLOWED_MT5_CALLS: frozenset[str] = frozenset(
    {
        "initialize",
        "shutdown",
        "last_error",
        "version",
        "terminal_info",
        "symbols_get",
        "symbol_info",
        "symbol_info_tick",
        "symbol_select",
        "copy_rates_from_pos",
        "copy_rates_range",
        "copy_ticks_from",
        "account_info",
    }
)

#: Calls that must never appear anywhere in the source tree.
FORBIDDEN_MT5_CALLS: frozenset[str] = frozenset(
    {"order_send", "order_check", "orders_get", "positions_get", "history_deals_get"}
)

M1_TIMEFRAME = 1


_GUIDANCE: dict[ConnectionState, str] = {}


class ConnectionState(StrEnum):
    """Coarse connection state, mapped to user-facing guidance."""

    UNKNOWN = "unknown"
    NOT_INSTALLED = "not_installed"
    NOT_RUNNING = "not_running"
    INITIALIZING = "initializing"
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    SYMBOLS_MISSING = "symbols_missing"
    ERROR = "error"
    STOPPED = "stopped"

    @property
    def is_usable(self) -> bool:
        return self in (ConnectionState.CONNECTED, ConnectionState.SYMBOLS_MISSING)

    @property
    def label(self) -> str:
        return {
            ConnectionState.UNKNOWN: "Unknown",
            ConnectionState.NOT_INSTALLED: "MT5 not installed",
            ConnectionState.NOT_RUNNING: "MT5 not running",
            ConnectionState.INITIALIZING: "MT5 initialising",
            ConnectionState.CONNECTED: "Connected",
            ConnectionState.DISCONNECTED: "Broker disconnected",
            ConnectionState.SYMBOLS_MISSING: "Symbols unavailable",
            ConnectionState.ERROR: "MT5 error",
            ConnectionState.STOPPED: "Stopped",
        }[self]

    @property
    def guidance(self) -> str:
        return _GUIDANCE[self]


_GUIDANCE.update(
    {
        ConnectionState.NOT_INSTALLED: (
            "Install MetaTrader 5 and log in to your broker, or set mt5.terminal_path."
        ),
        ConnectionState.NOT_RUNNING: "Start MetaTrader 5, or enable mt5.auto_start_terminal.",
        ConnectionState.INITIALIZING: "Waiting for the terminal to finish starting.",
        ConnectionState.CONNECTED: "Reading market data.",
        ConnectionState.DISCONNECTED: (
            "The terminal is running but not connected to its trade server. Check the MT5 status bar."
        ),
        ConnectionState.SYMBOLS_MISSING: (
            "Some monitored pairs are not offered by this broker. See Diagnostics for the exact symbol names."
        ),
        ConnectionState.ERROR: "See the Diagnostics page and the log file for details.",
        ConnectionState.STOPPED: "Market data collection is stopped.",
        ConnectionState.UNKNOWN: "No connection attempt has been made yet.",
    }
)


@dataclass(frozen=True, slots=True)
class SymbolMeta:
    """Static instrument properties needed for price/spread maths."""

    canonical: str
    broker_symbol: str
    point: float
    digits: int
    contract_size: float = 100_000.0

    @property
    def pip(self) -> float:
        """One pip in price terms (10 points on 3/5-digit brokers)."""
        if self.digits in (3, 5):
            return self.point * 10
        return self.point


@dataclass(frozen=True, slots=True)
class TerminalDiagnostics:
    """Snapshot of the MT5 integration state for the Diagnostics page."""

    state: ConnectionState
    checked_at: datetime
    terminal_path: str | None = None
    terminal_build: int | None = None
    terminal_company: str | None = None
    server: str | None = None
    terminal_connected: bool = False
    dlls_allowed: bool | None = None
    python_version: str = ""
    mt5_package_version: str | None = None
    symbols: dict[str, str] = field(default_factory=dict)
    missing_symbols: tuple[str, ...] = ()
    last_error: str | None = None
    time_sync: dict[str, Any] = field(default_factory=dict)
    reconnect_attempts: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state.value,
            "state_label": self.state.label,
            "guidance": self.state.guidance,
            "checked_at_utc": self.checked_at.isoformat(),
            "terminal_path": self.terminal_path,
            "terminal_build": self.terminal_build,
            "terminal_company": self.terminal_company,
            "server": self.server,
            "terminal_connected": self.terminal_connected,
            "python_version": self.python_version,
            "mt5_package_version": self.mt5_package_version,
            "symbols": dict(self.symbols),
            "missing_symbols": list(self.missing_symbols),
            "last_error": self.last_error,
            "time_sync": dict(self.time_sync),
            "reconnect_attempts": self.reconnect_attempts,
        }


def _windows_terminal_candidates() -> list[Path]:
    """Common installation locations for ``terminal64.exe`` on Windows."""
    candidates: list[Path] = []
    env_override = os.environ.get("MT5_TERMINAL_PATH")
    if env_override:
        candidates.append(Path(env_override))
    roots = [
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")),
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")),
    ]
    for root in roots:
        direct = root / "MetaTrader 5" / "terminal64.exe"
        candidates.append(direct)
        with contextlib.suppress(OSError):
            if root.is_dir():
                for child in sorted(root.iterdir()):
                    name = child.name.lower()
                    if child.is_dir() and ("metatrader" in name or "mt5" in name):
                        candidates.append(child / "terminal64.exe")
    roaming = os.environ.get("APPDATA")
    if roaming:
        metaquotes = Path(roaming) / "MetaQuotes" / "Terminal"
        with contextlib.suppress(OSError):
            if metaquotes.is_dir():
                for child in sorted(metaquotes.iterdir()):
                    candidates.append(child / "terminal64.exe")
    return candidates


def discover_terminals(configured_path: str | Path | None = None) -> list[Path]:
    """Return existing terminal executables, de-duplicated, configured path first."""
    found: list[Path] = []
    seen: set[str] = set()

    def add(path: Path) -> None:
        try:
            resolved = path.expanduser()
        except (OSError, RuntimeError):
            return
        key = str(resolved).lower()
        if key in seen:
            return
        seen.add(key)
        if resolved.is_file():
            found.append(resolved)

    if configured_path:
        add(Path(configured_path))
    if sys.platform == "win32":
        for candidate in _windows_terminal_candidates():
            add(candidate)
    return found


def terminal_process_running() -> bool:
    """Best-effort check whether a ``terminal64.exe`` process exists (Windows)."""
    if sys.platform != "win32":
        return False
    try:
        result = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq terminal64.exe", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return "terminal64.exe" in result.stdout.lower()


class MT5DataSource:
    """Read-only MetaTrader 5 market data source."""

    def __init__(
        self,
        *,
        symbols: Sequence[str],
        symbol_mapping: dict[str, str] | None = None,
        terminal_path: str = "",
        auto_start_terminal: bool = True,
        startup_timeout_s: float = 30.0,
        time_sync: TimeSync | None = None,
        clock: Clock | None = None,
        module: Any | None = None,
    ) -> None:
        self._symbols = tuple(symbols)
        self._configured_mapping = dict(symbol_mapping or {})
        self._terminal_path = terminal_path
        self._auto_start = auto_start_terminal
        self._startup_timeout = startup_timeout_s
        self._clock: Clock = clock or SystemClock()
        self.time_sync = time_sync or TimeSync()
        self._module = module
        self._module_lock = threading.RLock()
        self._lock = threading.RLock()
        self._state = ConnectionState.UNKNOWN
        self._resolution = SymbolResolution()
        self._symbol_meta: dict[str, SymbolMeta] = {}
        self._last_error: str | None = None
        self._initialized = False
        self._reconnect_attempts = 0
        self._backoff_until: float = 0.0
        self._connected_at: datetime | None = None
        self._log = get_logger("mt5")

    # ------------------------------------------------------------------ module
    def _load_module(self) -> Any:
        if self._module is not None:
            return self._module
        with self._module_lock:
            if self._module is not None:
                return self._module
            try:
                import MetaTrader5 as mt5  # noqa: N813 - the package is published under this name
            except ImportError as exc:  # pragma: no cover - platform dependent
                raise MT5NotInstalledError(
                    "The MetaTrader5 Python package is not installed.",
                    hint="Install it on Windows with: pip install MetaTrader5",
                ) from exc
            except OSError as exc:  # pragma: no cover - DLL load failure
                raise MT5InitializationError(
                    f"The MetaTrader5 package could not load: {exc}",
                    hint="Install the 64-bit MetaTrader 5 terminal and use 64-bit Python",
                ) from exc
            self._module = mt5
            return mt5

    def _call(self, name: str, *args: Any, **kwargs: Any) -> Any:
        """Invoke an allow-listed MT5 function."""
        if name not in ALLOWED_MT5_CALLS:
            raise MT5Error(f"MT5 call '{name}' is not permitted (read-only market data only)")
        module = self._load_module()
        function = getattr(module, name, None)
        if function is None:
            raise MT5Error(f"MT5 function '{name}' is unavailable in this package version")
        return function(*args, **kwargs)

    def _last_error_text(self) -> str:
        try:
            error = self._call("last_error")
        except Exception:
            return "unknown MT5 error"
        if isinstance(error, (tuple, list)) and len(error) >= 2:
            return f"{error[0]}: {error[1]}"
        return str(error)

    # -------------------------------------------------------------------- state
    @property
    def state(self) -> ConnectionState:
        with self._lock:
            return self._state

    @property
    def symbols(self) -> dict[str, str]:
        with self._lock:
            return dict(self._resolution.mapping)

    @property
    def missing_symbols(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._resolution.missing)

    @property
    def terminal_path(self) -> str | None:
        return self._terminal_path or None

    @property
    def reconnect_attempts(self) -> int:
        return self._reconnect_attempts

    def _set_state(self, state: ConnectionState, *, error: str | None = None) -> None:
        with self._lock:
            changed = state != self._state
            self._state = state
            if error is not None:
                self._last_error = error
            elif state.is_usable:
                self._last_error = None
        if changed:
            level = "info" if state.is_usable else "warning"
            log = getattr(self._log, level)
            log(
                "MT5 state changed to %s",
                state.value,
                extra={"extra_fields": {"state": state.value}},
            )

    # -------------------------------------------------------------------- start
    def start(self) -> ConnectionState:
        """Discover the terminal, attach to it and resolve symbols."""
        self._set_state(ConnectionState.INITIALIZING)
        try:
            module = self._load_module()
        except MT5Error as exc:
            self._set_state(ConnectionState.NOT_INSTALLED, error=exc.user_message())
            return self._state

        candidates = discover_terminals(self._terminal_path)
        running = terminal_process_running()
        if not candidates and not running:
            self._set_state(
                ConnectionState.NOT_INSTALLED,
                error="No MetaTrader 5 terminal executable was found.",
            )
            return self._state

        if not running and not self._auto_start:
            self._set_state(
                ConnectionState.NOT_RUNNING,
                error="MetaTrader 5 is installed but not running (auto-start disabled).",
            )
            return self._state

        path = str(candidates[0]) if candidates else None
        if path:
            self._terminal_path = path
        if not running and path:
            self._log.info("Starting MetaTrader 5 terminal: %s", path)
            try:
                subprocess.Popen([path], close_fds=True)
            except OSError as exc:
                self._set_state(ConnectionState.ERROR, error=f"Unable to start the terminal: {exc}")
                return self._state

        timeout_ms = int(max(1.0, self._startup_timeout) * 1000)
        arguments: dict[str, Any] = {"timeout": timeout_ms, "portable": False}
        if path:
            arguments["path"] = path
        try:
            initialized = bool(self._call("initialize", **arguments))
        except MT5Error as exc:
            self._set_state(ConnectionState.ERROR, error=exc.user_message())
            return self._state
        if not initialized:
            message = self._last_error_text()
            state = ConnectionState.NOT_RUNNING if not running else ConnectionState.ERROR
            self._set_state(state, error=f"MetaTrader5.initialize failed: {message}")
            return self._state

        self._initialized = True
        self._connected_at = self._clock.now_utc()
        self._reconnect_attempts = 0
        self._backoff_until = 0.0
        self._log.info(
            "MetaTrader 5 initialised",
            extra={
                "extra_fields": {
                    "terminal_path": path,
                    "module": getattr(module, "__version__", None),
                }
            },
        )
        self._refresh_symbols()
        return self._state

    def _terminal_info(self) -> Any:
        try:
            return self._call("terminal_info")
        except MT5Error:
            return None

    def _refresh_symbols(self) -> None:
        info = self._terminal_info()
        connected = bool(getattr(info, "connected", False)) if info is not None else False
        try:
            raw_symbols = self._call("symbols_get")
        except MT5Error as exc:
            self._set_state(ConnectionState.ERROR, error=exc.user_message())
            return
        available = [getattr(item, "name", "") for item in (raw_symbols or [])]
        resolution = map_symbols(available, self._symbols, self._configured_mapping)
        with self._lock:
            self._resolution = resolution
            self._symbol_meta = {}
        self._ensure_selected(resolution)

        if not connected:
            self._set_state(
                ConnectionState.DISCONNECTED,
                error="The terminal is running but not connected to a trade server.",
            )
            return
        if resolution.missing or resolution.ambiguous:
            self._set_state(
                ConnectionState.SYMBOLS_MISSING,
                error="; ".join(resolution.issues()) or "Some symbols are unavailable",
            )
            return
        self._set_state(ConnectionState.CONNECTED)

    def _ensure_selected(self, resolution: SymbolResolution) -> None:
        """Subscribe resolved symbols in Market Watch so ticks are delivered."""
        for canonical, broker_symbol in resolution.mapping.items():
            meta = self._symbol_info(canonical)
            if meta is None:
                continue
            try:
                self._call("symbol_select", broker_symbol, True)
            except MT5Error as exc:  # pragma: no cover - broker dependent
                self._log.warning("Unable to select symbol %s: %s", broker_symbol, exc.user_message())

    def _symbol_info(self, canonical: str) -> SymbolMeta | None:
        with self._lock:
            cached = self._symbol_meta.get(canonical)
            broker_symbol = self._resolution.mapping.get(canonical)
        if cached is not None:
            return cached
        if broker_symbol is None:
            return None
        try:
            info = self._call("symbol_info", broker_symbol)
        except MT5Error:
            return None
        if info is None:
            return None
        meta = SymbolMeta(
            canonical=canonical,
            broker_symbol=broker_symbol,
            point=float(getattr(info, "point", 0.0) or 0.0),
            digits=int(getattr(info, "digits", 5) or 5),
            contract_size=float(getattr(info, "trade_contract_size", 100_000.0) or 100_000.0),
        )
        with self._lock:
            self._symbol_meta[canonical] = meta
        return meta

    def symbol_meta(self, canonical: str) -> SymbolMeta | None:
        return self._symbol_info(canonical)

    def current_time_utc(self) -> datetime:
        """Current UTC time on the same timeline as converted bar timestamps."""
        return self._clock.now_utc()

    # ------------------------------------------------------------------ health
    def is_healthy(self) -> bool:
        state = self.state
        if not state.is_usable:
            return False
        info = self._terminal_info()
        return bool(getattr(info, "connected", False)) if info is not None else True

    def verify_connection(self) -> bool:
        """Re-check the terminal connection and refresh symbols when needed."""
        if not self._initialized:
            return False
        info = self._terminal_info()
        connected = bool(getattr(info, "connected", False)) if info is not None else False
        if not connected:
            self._set_state(ConnectionState.DISCONNECTED)
            return False
        if not self._resolution.mapping:
            self._refresh_symbols()
        return self.state.is_usable

    def try_reconnect(self, *, now_monotonic: float | None = None) -> bool:
        """Attempt a reconnection respecting exponential backoff."""
        monotonic_now = now_monotonic if now_monotonic is not None else self._clock.monotonic()
        if monotonic_now < self._backoff_until:
            return False
        self._reconnect_attempts += 1
        delay = min(30.0, 1.0 * (2 ** min(self._reconnect_attempts - 1, 5)))
        self._backoff_until = monotonic_now + delay
        self._log.warning("MT5 reconnect attempt %d (next in %.0fs)", self._reconnect_attempts, delay)
        self.stop(quiet=True)
        state = self.start()
        if state.is_usable:
            self._reconnect_attempts = 0
            self._backoff_until = 0.0
            return True
        return False

    # -------------------------------------------------------------------- data
    def _require_symbol(self, canonical: str) -> str:
        with self._lock:
            broker_symbol = self._resolution.mapping.get(canonical)
        if broker_symbol is None:
            raise SymbolUnavailableError(
                f"Symbol {canonical} is not available for this broker.",
                hint="Open Settings → Symbols and verify the broker symbol name",
            )
        return broker_symbol

    def latest_tick(self, canonical: str) -> Tick:
        """Return the newest tick, converted to UTC."""
        broker_symbol = self._require_symbol(canonical)
        raw = self._call("symbol_info_tick", broker_symbol)
        if raw is None:
            raise DataUnavailableError(f"No tick available for {canonical}.")
        broker_time = float(getattr(raw, "time_msc", 0) or 0) / 1000.0
        if broker_time <= 0:
            broker_time = float(getattr(raw, "time", 0) or 0)
        if broker_time <= 0:
            raise DataUnavailableError(f"Tick for {canonical} has no timestamp.")
        self.time_sync.observe(broker_time, local_utc=self._clock.now_utc())
        return Tick(
            symbol=canonical,
            bid=float(getattr(raw, "bid", 0.0)),
            ask=float(getattr(raw, "ask", 0.0)),
            time_utc=ensure_utc(_epoch_to_datetime(self.time_sync.broker_to_utc_epoch(broker_time))),
            volume=float(getattr(raw, "volume", 0.0) or 0.0),
            received_at=self._clock.now_utc(),
            source="mt5",
        )

    def bars(self, canonical: str, count: int = 1500) -> BarSeries:
        """Most recent ``count`` M1 bars (UTC), including the forming candle."""
        broker_symbol = self._require_symbol(canonical)
        raw = self._call("copy_rates_from_pos", broker_symbol, M1_TIMEFRAME, 0, int(count))
        return self._to_series(canonical, raw)

    def history(self, canonical: str, start: datetime, end: datetime) -> BarSeries:
        """Historical M1 bars between ``start`` and ``end`` (UTC)."""
        broker_symbol = self._require_symbol(canonical)
        start_broker = self.time_sync.utc_to_broker_epoch(ensure_utc(start).timestamp())
        end_broker = self.time_sync.utc_to_broker_epoch(ensure_utc(end).timestamp())
        raw = self._call(
            "copy_rates_range",
            broker_symbol,
            M1_TIMEFRAME,
            _epoch_to_datetime(start_broker),
            _epoch_to_datetime(end_broker),
        )
        return self._to_series(canonical, raw)

    def _to_series(self, canonical: str, raw: Any) -> BarSeries:
        if raw is None or len(raw) == 0:
            return BarSeries.empty(canonical)
        times = np.asarray([int(item[0]) for item in raw], dtype=np.int64)
        utc_times = np.asarray([self.time_sync.broker_to_utc_epoch(value) for value in times], dtype=np.int64)
        open_prices = np.asarray([float(item[1]) for item in raw], dtype=np.float64)
        high_prices = np.asarray([float(item[2]) for item in raw], dtype=np.float64)
        low_prices = np.asarray([float(item[3]) for item in raw], dtype=np.float64)
        close_prices = np.asarray([float(item[4]) for item in raw], dtype=np.float64)
        volume = np.asarray([float(item[5]) for item in raw], dtype=np.float64)
        try:
            spread = np.asarray([float(item[6]) for item in raw], dtype=np.float64)
        except (IndexError, ValueError):  # pragma: no cover - defensive
            spread = np.zeros(len(times), dtype=np.float64)
        return _build_series(
            canonical, utc_times, open_prices, high_prices, low_prices, close_prices, volume, spread
        )

    # ------------------------------------------------------------------- stats
    def diagnostics(self) -> TerminalDiagnostics:
        info = self._terminal_info()
        module = self._module
        return TerminalDiagnostics(
            state=self.state,
            checked_at=self._clock.now_utc(),
            terminal_path=self._terminal_path or None,
            terminal_build=int(getattr(info, "build", 0) or 0) if info is not None else None,
            terminal_company=getattr(info, "company", None) if info is not None else None,
            server=getattr(info, "server", None) if info is not None else None,
            terminal_connected=bool(getattr(info, "connected", False)) if info is not None else False,
            dlls_allowed=bool(getattr(info, "dlls_allowed", False)) if info is not None else None,
            python_version=sys.version.split()[0],
            mt5_package_version=getattr(module, "__version__", None) if module is not None else None,
            symbols=self.symbols,
            missing_symbols=self.missing_symbols,
            last_error=self._last_error,
            time_sync=self.time_sync.describe(),
            reconnect_attempts=self._reconnect_attempts,
        )

    # -------------------------------------------------------------------- stop
    def stop(self, *, quiet: bool = False) -> None:
        with self._lock:
            was_initialized = self._initialized
            self._initialized = False
        if was_initialized:
            try:
                self._call("shutdown")
            except Exception as exc:
                if not quiet:
                    self._log.warning("MT5 shutdown failed: %s", exc)
        if not quiet:
            self._set_state(ConnectionState.STOPPED)


def _epoch_to_datetime(epoch_seconds: float) -> datetime:
    from datetime import UTC

    return datetime.fromtimestamp(float(epoch_seconds), tz=UTC)


def _build_series(
    symbol: str,
    *,
    times: np.ndarray,
    open_prices: np.ndarray,
    high_prices: np.ndarray,
    low_prices: np.ndarray,
    close_prices: np.ndarray,
    volume: np.ndarray,
    spread: np.ndarray,
) -> BarSeries:
    """Sort/deduplicate MT5 output and construct a validated series."""
    if len(times) == 0:
        return BarSeries.empty(symbol)
    order = np.argsort(times, kind="stable")
    times = times[order]
    open_prices = open_prices[order]
    high_prices = high_prices[order]
    low_prices = low_prices[order]
    close_prices = close_prices[order]
    volume = volume[order]
    spread = spread[order]
    unique_mask = np.concatenate(([True], np.diff(times) != 0))
    return BarSeries.from_arrays(
        symbol,
        time_utc=times[unique_mask],
        open=open_prices[unique_mask],
        high=high_prices[unique_mask],
        low=low_prices[unique_mask],
        close=close_prices[unique_mask],
        tick_volume=volume[unique_mask],
        spread_points=spread[unique_mask],
    )


def enumerate_symbols(source: MT5DataSource, pairs: Iterable[str]) -> dict[str, str]:
    """Convenience helper used by the diagnostics page."""
    available = source.symbols
    return {pair: available.get(pair, "—") for pair in pairs}


__all__ = [
    "ALLOWED_MT5_CALLS",
    "FORBIDDEN_MT5_CALLS",
    "ConnectionState",
    "MT5DataSource",
    "SymbolMeta",
    "TerminalDiagnostics",
    "discover_terminals",
    "terminal_process_running",
    "utc_now",
]
