"""Composition root and application lifecycle.

``Application`` is the only place that knows how the pieces fit together. The
GUI receives an ``Application`` and only calls its public API; it never builds
repositories, data sources or strategies itself.
"""

from __future__ import annotations

import threading
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from binary_bot import VERSION
from binary_bot.config.settings import Settings
from binary_bot.core.event_bus import EventBus, Topics
from binary_bot.core.exceptions import BinaryBotError, ConfigError, StorageError
from binary_bot.core.lifecycle import ServiceState
from binary_bot.core.monitor import (
    MarketMonitor,
    build_monitor_config,
    build_pipeline,
    make_publisher,
)
from binary_bot.data.mt5_connector import MT5DataSource
from binary_bot.data.replay_source import ReplayDataSource
from binary_bot.monitoring.diagnostics import DiagnosticsCollector
from binary_bot.monitoring.health import HealthRegistry, HealthState
from binary_bot.monitoring.metrics import Metrics
from binary_bot.research.outcomes import OutcomeResolver
from binary_bot.research.performance import PerformanceSummary, compute_performance, summarise_outcome_counts
from binary_bot.signals.deduplicator import CooldownTracker, DuplicateGuard
from binary_bot.storage.database import Database
from binary_bot.storage.repositories import (
    AppEventRepository,
    ConnectionEventRepository,
    MarketSnapshotRepository,
    ResearchRunRepository,
    SettingsOverrideRepository,
    SignalFilter,
    SignalRepository,
    StrategyEvaluationRepository,
)
from binary_bot.strategies.strategy_manager import StrategyManager, strategy_catalog
from binary_bot.strategies.types import StrategyParams
from binary_bot.synchronization.clock import Clock, SystemClock
from binary_bot.utils.logging import get_logger
from binary_bot.utils.paths import AppPaths

REPLAY_SPEED = 1.0


@dataclass
class ApplicationInfo:
    version: str = VERSION
    started_at: datetime | None = None
    data_mode: str = "mt5"
    friendly_name: str = "Binary Bot"


class Application:
    """Owns configuration, services and lifecycle."""

    def __init__(
        self,
        settings: Settings,
        paths: AppPaths,
        *,
        clock: Clock | None = None,
        bus: EventBus | None = None,
        source: Any | None = None,
    ) -> None:
        self.settings = settings
        self.paths = paths
        self.clock: Clock = clock or SystemClock()
        self.bus = bus or EventBus(on_error=self._on_bus_error)
        self.health = HealthRegistry(("application", "feed", "scheduler", "analysis", "storage"))
        self.metrics = Metrics()
        self.info = ApplicationInfo(data_mode=settings.app.data_mode)
        self.state = ServiceState.CREATED
        self._state_lock = threading.RLock()
        self._log = get_logger("lifecycle")

        self.paths.ensure_directories()
        self.database = Database(
            Path(settings.storage.database_path) if settings.storage.database_path else paths.database_path,
            backup_on_startup=settings.storage.backup_on_startup,
            backup_keep=settings.storage.backup_keep,
        )
        self.signals = SignalRepository(self.database)
        self.evaluations = StrategyEvaluationRepository(self.database)
        self.snapshots = MarketSnapshotRepository(self.database)
        self.connection_events = ConnectionEventRepository(self.database)
        self.app_events = AppEventRepository(self.database)
        self.research_runs = ResearchRunRepository(self.database)
        self.outcome_resolver = OutcomeResolver(self.signals)
        self.overrides = SettingsOverrideRepository(self.database)

        self._source_override = source
        self.source: Any | None = None
        self.strategy_manager = self._build_strategy_manager(settings)
        self.generator, self.validator, self.policy = build_pipeline(settings, self.strategy_manager)
        self.guard, self.cooldown = DuplicateGuard(), CooldownTracker(settings.signals.cooldown_candles)
        self.publisher = self._build_publisher()
        self.monitor: MarketMonitor | None = None
        self._resolver_stop = threading.Event()
        self._resolver_thread: threading.Thread | None = None
        self._cache: dict[str, tuple[float, Any]] = {}
        self.diagnostics = DiagnosticsCollector(
            paths=paths,
            health=self.health,
            metrics=self.metrics,
            app_info={"version": VERSION, "data_mode": settings.app.data_mode},
        )

    # ------------------------------------------------------------------ build
    @staticmethod
    def _build_strategy_manager(settings: Settings) -> StrategyManager:
        params = StrategyParams(**settings.strategies.params.model_dump())
        return StrategyManager(
            params=params,
            enabled=settings.strategies.enabled(),
            weights=settings.signals.weights,
        )

    def _build_publisher(self):
        return make_publisher(self.settings, self.signals, self.bus)

    def _build_source(self) -> Any:
        if self._source_override is not None:
            return self._source_override
        settings = self.settings
        if settings.app.data_mode == "replay":
            dataset = settings.app.replay_dataset.strip()
            if not dataset:
                raise ConfigError(
                    "Replay mode selected but app.replay_dataset is empty.",
                    hint="Set app.replay_dataset to a CSV/Parquet file or a folder of CSVs",
                )
            return ReplayDataSource(
                dataset_path=dataset,
                symbols=tuple(settings.symbols.monitored),
                clock=self.clock,
                speed=REPLAY_SPEED,
                warmup_bars=settings.symbols.min_history_bars + 60,
            )
        return MT5DataSource(
            symbols=settings.symbols.monitored,
            symbol_mapping=settings.symbols.mapping,
            terminal_path=settings.mt5.terminal_path,
            auto_start_terminal=settings.mt5.auto_start_terminal,
            startup_timeout_s=settings.mt5.startup_timeout_s,
            clock=self.clock,
        )

    def build(self) -> None:
        """Create the data source and the monitor without starting them."""
        self.source = self._build_source()
        monitor_config = build_monitor_config(self.settings, data_mode=self.settings.app.data_mode)
        self.monitor = MarketMonitor(
            config=monitor_config,
            source=self.source,
            strategy_manager=self.strategy_manager,
            generator=self.generator,
            validator=self.validator,
            publisher=self.publisher,
            signal_repository=self.signals,
            evaluation_repository=self.evaluations,
            snapshot_repository=self.snapshots,
            bus=self.bus,
            health=self.health,
            metrics=self.metrics,
            clock=self.clock,
            time_sync=getattr(self.source, "time_sync", None),
        )

    # --------------------------------------------------------------- lifecycle
    def start(self) -> None:
        with self._state_lock:
            if self.state.is_active:
                return
            self.state = ServiceState.STARTING
        self.bus.publish(Topics.APP_STARTING, None)
        self._log.info("Application starting (mode=%s)", self.settings.app.data_mode)
        try:
            self.database.connect()
            self.health.update("storage", HealthState.OK, f"schema v{self.database.schema_version}")
        except StorageError as exc:
            self._fail(exc)
            raise
        if self.monitor is None:
            self.build()
        assert self.monitor is not None
        try:
            self.monitor.start()
        except BinaryBotError as exc:
            self._fail(exc)
            raise
        self.info.started_at = self.clock.now_utc()
        with self._state_lock:
            self.state = ServiceState.RUNNING
        self.health.update("application", HealthState.OK, "running")
        self._start_outcome_resolver()
        self.bus.publish(Topics.APP_READY, {"started_at": self.info.started_at, "version": VERSION})
        self._log.info("Application ready")

    def _start_outcome_resolver(self) -> None:
        if self._resolver_thread is not None and self._resolver_thread.is_alive():
            return
        self._resolver_stop.clear()
        self._resolver_thread = threading.Thread(
            target=self._resolve_outcomes_loop, name="outcome-resolver", daemon=True
        )
        self._resolver_thread.start()

    def _stop_outcome_resolver(self) -> None:
        self._resolver_stop.set()
        thread = self._resolver_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)
        self._resolver_thread = None

    def _resolve_outcomes_loop(self) -> None:
        """Settle matured signals against the reference feed every couple of seconds."""
        while not self._resolver_stop.wait(2.0):
            monitor = self.monitor
            if monitor is None:
                continue
            try:
                bars = monitor.bars_snapshot()
                pending = self.signals.unresolved(limit=200)
                if not bars or not pending:
                    continue
                self.outcome_resolver.resolve_pending(bars, source=self.settings.app.data_mode)
            except Exception:
                self._log.exception("outcome resolution failed")

    def stop(self) -> None:
        self._stop_outcome_resolver()
        with self._state_lock:
            if self.state in (ServiceState.STOPPED, ServiceState.CREATED):
                return
            self.state = ServiceState.STOPPING
        self.bus.publish(Topics.APP_STOPPING, None)
        self._log.info("Application stopping")
        if self.monitor is not None:
            self.monitor.stop()
        try:
            self.connection_events.record(kind="shutdown", state="stopped", detail="application stopped")
        except Exception:
            self._log.exception("failed to record shutdown event")
        try:
            self.database.close()
        except Exception:
            self._log.exception("database close failed")
        with self._state_lock:
            self.state = ServiceState.STOPPED
        self.bus.publish(Topics.APP_STOPPED, None)
        self._log.info("Application stopped")

    def pause(self, reason: str = "paused by user") -> None:
        if self.monitor is None:
            return
        self.monitor.set_paused(reason)
        with self._state_lock:
            if self.state is ServiceState.RUNNING:
                self.state = ServiceState.PAUSED
        self.bus.publish(Topics.HEALTH_CHANGED, self.health.snapshot())

    def resume(self) -> None:
        if self.monitor is None:
            return
        self.monitor.set_paused(None)
        with self._state_lock:
            if self.state is ServiceState.PAUSED:
                self.state = ServiceState.RUNNING

    def _fail(self, exc: BaseException) -> None:
        with self._state_lock:
            self.state = ServiceState.FAILED
        self.health.update("application", HealthState.ERROR, str(exc))
        self.bus.publish(Topics.APP_ERROR, exc)
        self._log.error("Application failed: %s", exc)
        with suppress(Exception):
            self.app_events.record(category="lifecycle", level="ERROR", message=str(exc))

    def restart_monitor(self) -> None:
        """Rebuild and restart the market monitor (used after settings changes)."""
        if self.monitor is not None:
            self.monitor.stop()
        self.strategy_manager = self._build_strategy_manager(self.settings)
        self.generator, self.validator, self.policy = build_pipeline(self.settings, self.strategy_manager)
        self.guard, self.cooldown = DuplicateGuard(), CooldownTracker(self.settings.signals.cooldown_candles)
        self.publisher = self._build_publisher()
        self.source = self._build_source()
        self.build()
        assert self.monitor is not None
        self.monitor.start()

    # ---------------------------------------------------------------- settings
    def apply_settings(self, new_settings: Settings) -> dict[str, Any]:
        """Apply settings that can change live; report what needs a restart."""
        requires_restart: list[str] = []
        live_applied: list[str] = []
        if new_settings.symbols.monitored != self.settings.symbols.monitored:
            requires_restart.append("symbols.monitored")
        if new_settings.symbols.mapping != self.settings.symbols.mapping:
            requires_restart.append("symbols.mapping")
        if new_settings.app.data_mode != self.settings.app.data_mode:
            requires_restart.append("app.data_mode")
        if new_settings.app.replay_dataset != self.settings.app.replay_dataset:
            requires_restart.append("app.replay_dataset")
        if new_settings.mt5.model_dump() != self.settings.mt5.model_dump():
            requires_restart.append("mt5")
        if new_settings.storage.database_path != self.settings.storage.database_path:
            requires_restart.append("storage.database_path")

        previous = self.settings
        self.settings = new_settings
        if not requires_restart:
            self.strategy_manager = self._build_strategy_manager(new_settings)
            self.generator, self.validator, self.policy = build_pipeline(new_settings, self.strategy_manager)
            self.guard, self.cooldown = (
                DuplicateGuard(),
                CooldownTracker(new_settings.signals.cooldown_candles),
            )
            self.publisher = self._build_publisher()
            if self.monitor is not None:
                self.monitor.strategy_manager = self.strategy_manager
                self.monitor.generator = self.generator
                self.monitor.validator = self.validator
                self.monitor.publisher = self.publisher
                self.monitor.config = build_monitor_config(
                    new_settings, data_mode=self.settings.app.data_mode
                )
            live_applied.append("strategies/signals/timing")
        else:
            self.settings = previous
        self.bus.publish(Topics.SETTINGS_CHANGED, {"live": live_applied, "restart": requires_restart})
        return {"applied": live_applied, "requires_restart": requires_restart}

    def save_settings(self, new_settings: Settings) -> None:
        from binary_bot.config.settings import save_settings

        save_settings(new_settings, self.paths.config_path)

    # ---------------------------------------------------------------- snapshots
    def snapshot(self) -> dict[str, Any]:
        monitor_snapshot = self.monitor.snapshot() if self.monitor is not None else {}
        return {
            "recent_signals": self._cached_recent_signals(),
            "dashboard": self._cached_dashboard(),
            "performance": self._cached_performance(),
            "state": self.state.value,
            "version": self.info.version,
            "data_mode": self.settings.app.data_mode,
            "started_at": self.info.started_at.isoformat() if self.info.started_at else None,
            "now_utc": self.clock.now_utc().isoformat(),
            "health": self.health.snapshot(),
            "metrics": self.metrics.snapshot(),
            "monitor": monitor_snapshot,
            "strategies": self.strategy_manager.metadata(),
            "settings_summary": self.settings_summary(),
            "outcomes": self.safe_outcome_summary(),
            "disclaimer": "signal-only · no order execution",
            "dataset": self._dataset_info(),
        }

    def _dataset_info(self) -> dict[str, Any]:
        """Provenance of the active data source (empty for a live terminal)."""
        source = self.source
        describe = getattr(source, "describe_dataset", None)
        if describe is None:
            return {}
        try:
            return dict(describe())
        except Exception:
            return {}

    # ------------------------------------------------------------------ caches
    def _cache_get(self, key: str, ttl_s: float) -> Any | None:
        now = self.clock.monotonic()
        entry = self._cache.get(key)
        if entry is None or now - entry[0] > ttl_s:
            return None
        return entry[1]

    def _cache_set(self, key: str, value: Any) -> Any:
        self._cache[key] = (self.clock.monotonic(), value)
        return value

    def _cached_recent_signals(self, limit: int = 40) -> list[Any]:
        cached = self._cache_get("recent_signals", 1.5)
        if cached is not None:
            return cached
        return self._cache_set("recent_signals", self.latest_signals(limit))

    def _cached_dashboard(self) -> dict[str, Any]:
        cached = self._cache_get("dashboard", 2.0)
        if cached is not None:
            return cached
        return self._cache_set("dashboard", self.dashboard_stats())

    def _cached_performance(self) -> dict[str, Any]:
        cached = self._cache_get("performance", 5.0)
        if cached is not None:
            return cached
        return self._cache_set("performance", self.performance().to_dict())

    def settings_summary(self) -> dict[str, Any]:
        settings = self.settings
        return {
            "symbols": list(settings.symbols.monitored),
            "enabled_strategies": settings.strategies.enabled(),
            "min_agreeing": settings.signals.min_agreeing_strategies,
            "min_score": settings.signals.min_consensus_score,
            "max_conflict": settings.signals.max_conflict_ratio,
            "max_latency_s": settings.timing.max_publication_latency_s,
            "min_history_bars": settings.symbols.min_history_bars,
            "payout_ratio": settings.research.net_payout_ratio,
            "database": str(self.database.path),
            "config_path": str(self.paths.config_path),
        }

    def safe_outcome_summary(self) -> dict[str, Any]:
        try:
            counts = self.signals.outcome_summary(data_mode=self.settings.app.data_mode)
        except Exception:
            return {"win": 0, "loss": 0, "tie": 0, "unresolved": 0}
        return counts

    def performance(self, *, data_mode: str | None = None) -> PerformanceSummary:
        data_mode = data_mode or self.settings.app.data_mode
        rows: list[dict[str, Any]] = []
        try:
            rows = self.signals.resolved_with_metadata(data_mode=data_mode)
            counts = self.signals.outcome_summary(data_mode=data_mode)
            total = self.signals.count(SignalFilter(data_modes=(data_mode,), limit=1))
        except Exception:
            self._log.exception("performance query failed")
            counts, total = {"unresolved": 0}, 0
        return compute_performance(
            rows,
            total_signals=max(total, len(rows)),
            unresolved=counts.get("unresolved", 0),
            payout_ratio=self.settings.research.net_payout_ratio,
            min_sample=100,
        )

    def dashboard_stats(self) -> dict[str, Any]:
        counts = self.safe_outcome_summary()
        summary = summarise_outcome_counts(counts, self.settings.research.net_payout_ratio)
        summary["today_signals"] = self._session_signal_count()
        summary["today_scope"] = "session" if self.settings.app.data_mode == "replay" else "today"
        return summary

    def _session_signal_count(self) -> int:
        """Signals produced by *this* application run (or today, in live mode).

        Replay publishes historical candle times, so the wall-clock instant the
        row was recorded is the only honest definition of "this session".
        """
        try:
            mode = self.settings.app.data_mode
            if mode == "replay":
                started = self.info.started_at
                if started is None:
                    return 0
                return self.signals.count_recorded_since(started, data_mode=mode)
            start = self.clock.now_utc().replace(hour=0, minute=0, second=0, microsecond=0)
            return self.signals.count(SignalFilter(start_utc=start, data_modes=(mode,), limit=1))
        except Exception:
            return 0

    def query_signals(self, filters: SignalFilter) -> list[Any]:
        return self.signals.list(filters)

    def export_diagnostics(self, target: Path | None = None) -> Path:
        self.diagnostics.source_info = self.source.diagnostics().to_dict() if self.source is not None else {}
        return self.diagnostics.export(target=target)

    def catalog(self) -> list[dict[str, Any]]:
        return strategy_catalog()

    def latest_signals(self, limit: int = 50) -> list[Any]:
        try:
            return self.signals.recent(limit)
        except Exception:
            return []

    def prune(self) -> dict[str, int]:
        return self.database.prune(self.settings.app.retention_days)

    def _on_bus_error(self, event, exc) -> None:  # pragma: no cover - diagnostics path
        self._log.error("event handler error on %s: %s", event.topic, exc)
