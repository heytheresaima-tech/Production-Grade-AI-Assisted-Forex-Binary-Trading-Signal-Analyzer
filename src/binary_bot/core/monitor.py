"""Concurrent five-symbol monitoring engine.

Thread layout
-------------
* **feed thread** — polls the data source, validates ticks/bars, drives the
  candle scheduler and triggers publication. It never runs heavy maths.
* **analysis pool** — a ``ThreadPoolExecutor`` with more workers than symbols,
  so a slow pair cannot delay the others. Each task is a pure function of an
  immutable bar snapshot.
* **publication path** — executed synchronously inside the feed thread at the
  candle boundary (it is sub-millisecond work: gates + one INSERT), which keeps
  the observed boundary and the published timestamp as close as possible.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from binary_bot.core.event_bus import EventBus, Topics
from binary_bot.core.exceptions import BinaryBotError
from binary_bot.data.data_validator import assess_quality
from binary_bot.data.models import BarSeries, DataQuality, Tick
from binary_bot.data.replay_source import ReplayDataSource
from binary_bot.monitoring.health import HealthRegistry, HealthState
from binary_bot.monitoring.metrics import Metrics
from binary_bot.signals.conflict_resolver import ConflictPolicy
from binary_bot.signals.deduplicator import CooldownTracker, DuplicateGuard
from binary_bot.signals.generator import CandidateGenerator
from binary_bot.signals.models import (
    Signal,
    SignalCandidate,
    Suppression,
    SuppressionReason,
)
from binary_bot.signals.publisher import PublicationRequest, SignalPublisher
from binary_bot.signals.validator import SignalValidator
from binary_bot.storage.repositories import (
    MarketSnapshotRepository,
    SignalRepository,
    StrategyEvaluationRepository,
)
from binary_bot.strategies.strategy_manager import StrategyManager, StrategySet
from binary_bot.strategies.types import MarketRegime, RegimeAssessment, StrategyEvaluation
from binary_bot.synchronization.candle_scheduler import BoundaryEvent, CandleScheduler
from binary_bot.synchronization.clock import Clock, SystemClock
from binary_bot.synchronization.time_sync import TimeSync
from binary_bot.utils.logging import get_logger
from binary_bot.utils.timeutil import ensure_utc, floor_minute, utc_now

MINUTE_SECONDS = 60
SNAPSHOT_CLOSES = 60


@dataclass
class SymbolState:
    """Mutable per-symbol context, guarded by its own lock."""

    symbol: str
    broker_symbol: str | None = None
    point: float = 0.00001
    digits: int = 5
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    tick: Tick | None = None
    bars: BarSeries = field(default_factory=lambda: BarSeries.empty(""))
    forming_open_epoch: int | None = None
    forming_open_price: float | None = None
    quality: DataQuality | None = None
    regime: RegimeAssessment | None = None
    evaluations: tuple[StrategyEvaluation, ...] = ()
    strategy_set: StrategySet | None = None
    candidate: SignalCandidate | None = None
    candidate_bar_epoch: int | None = None
    last_signal: Signal | None = None
    last_suppression: Suppression | None = None
    last_analysis_at: datetime | None = None
    last_analysis_ms: float | None = None
    analysis_bar_epoch: int | None = None
    pending_boundary: datetime | None = None
    pending_observed_at: datetime | None = None
    pending_started_monotonic: float | None = None
    forming_seen_monotonic: float | None = None
    last_tick_at: datetime | None = None
    error: str | None = None
    closes: list[float] = field(default_factory=list)
    analysis_running: bool = False

    def reset(self, symbol: str) -> None:
        self.symbol = symbol
        self.broker_symbol = None
        self.tick = None
        self.bars = BarSeries.empty(symbol)
        self.forming_open_epoch = None
        self.quality = None
        self.regime = None
        self.evaluations = ()
        self.strategy_set = None
        self.candidate = None
        self.candidate_bar_epoch = None
        self.last_analysis_at = None
        self.analysis_bar_epoch = None
        self.pending_boundary = None
        self.pending_observed_at = None
        self.pending_started_monotonic = None
        self.forming_seen_monotonic = None
        self.error = None
        self.closes.clear()
        self.analysis_running = False


@dataclass(frozen=True, slots=True)
class MonitorConfig:
    """Runtime knobs resolved from :class:`~binary_bot.config.settings.Settings`."""

    symbols: tuple[str, ...]
    bars_window: int = 1500
    poll_interval_s: float = 0.25
    bar_refresh_s: float = 0.35
    max_tick_age_s: float = 5.0
    min_history_bars: int = 500
    max_spread_points: int = 30
    max_publication_latency_s: float = 3.0
    max_clock_drift_s: float = 2.0
    max_missed_boundaries: int = 2
    cooldown_candles: int = 0
    data_mode: str = "mt5"
    persist_evaluations: bool = True
    replay_speed: float = 12.0


class MarketMonitor:
    """Owns the live analysis loop for all monitored symbols."""

    def __init__(
        self,
        *,
        config: MonitorConfig,
        source: Any,
        strategy_manager: StrategyManager,
        generator: CandidateGenerator,
        validator: SignalValidator,
        publisher: SignalPublisher,
        signal_repository: SignalRepository,
        evaluation_repository: StrategyEvaluationRepository | None = None,
        snapshot_repository: MarketSnapshotRepository | None = None,
        bus: EventBus | None = None,
        health: HealthRegistry | None = None,
        metrics: Metrics | None = None,
        clock: Clock | None = None,
        time_sync: TimeSync | None = None,
    ) -> None:
        self.config = config
        self.source = source
        self.strategy_manager = strategy_manager
        self.generator = generator
        self.validator = validator
        self.publisher = publisher
        self.signals = signal_repository
        self.evaluations_repo = evaluation_repository
        self.snapshots_repo = snapshot_repository
        self.bus = bus or EventBus()
        self.health = health or HealthRegistry()
        self.metrics = metrics or Metrics()
        self.clock: Clock = clock or SystemClock()
        self.time_sync = time_sync or getattr(source, "time_sync", None) or TimeSync()
        self.scheduler = CandleScheduler(config.symbols, max_missed_boundaries=config.max_missed_boundaries)
        self._states: dict[str, SymbolState] = {
            symbol: SymbolState(symbol=symbol) for symbol in config.symbols
        }
        self._executor = ThreadPoolExecutor(
            max_workers=max(2, len(config.symbols)), thread_name_prefix="analysis"
        )
        self._futures: dict[str, Future[None]] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._running = threading.Event()
        self._paused_reason: str | None = None
        self._bar_fetch_at: dict[str, float] = {}
        self._analysis_bar: dict[str, int | None] = dict.fromkeys(config.symbols)
        self._log = get_logger("market_data")
        self._replay_started_wall: float | None = None
        self._replay_start_cursor: datetime | None = None
        self._recent_suppressions: list[Suppression] = []
        self._last_tick_metric = 0.0

    # ------------------------------------------------------------------ status
    @property
    def running(self) -> bool:
        return self._running.is_set()

    @property
    def paused_reason(self) -> str | None:
        return self._paused_reason

    def state_for(self, symbol: str) -> SymbolState | None:
        return self._states.get(symbol)

    def set_paused(self, reason: str | None) -> None:
        """Suspend or resume signal eligibility (data health, user action)."""
        self._paused_reason = reason
        if reason:
            self.scheduler.suspend()
            self._log.warning("Signal eligibility suspended: %s", reason)
        else:
            self.scheduler.resume()
            self._log.info("Signal eligibility resumed")

    # ------------------------------------------------------------------- start
    def start(self) -> None:
        if self.running:
            return
        self.health.register("feed")
        self.health.register("scheduler")
        self.health.register("analysis")
        state = self.source.start()
        usable = getattr(state, "is_usable", False)
        if not usable:
            self.health.update("feed", HealthState.ERROR, self._feed_detail(state))
            self.health.update("scheduler", HealthState.ERROR, "no data source")
            self._paused_reason = "data source unavailable"
            self._log.error("Market monitor started without a usable data source")
        else:
            self.health.update("feed", HealthState.OK, "data source connected")
            self.health.update("scheduler", HealthState.OK, "waiting for the first boundary")
            self.health.update("analysis", HealthState.OK, "idle")
            self._load_initial_state()
            if isinstance(self.source, ReplayDataSource):
                self._replay_started_wall = self.clock.monotonic()
                self._replay_start_cursor = self.source.cursor
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="market-feed", daemon=True)
        self._thread.start()
        self._running.set()

    def _load_initial_state(self) -> None:
        baseline: dict[str, int] = {}
        for symbol in self.config.symbols:
            try:
                bars = self.source.bars(symbol, self.config.bars_window)
            except BinaryBotError as exc:
                self._log.warning("Initial history unavailable for %s: %s", symbol, exc.user_message())
                continue
            state = self._states[symbol]
            meta = getattr(self.source, "symbol_meta", lambda _s: None)(symbol)
            with state.lock:
                state.broker_symbol = getattr(self.source, "symbols", {}).get(symbol)
                if meta is not None:
                    state.point = meta.point or state.point
                    state.digits = meta.digits
                state.bars = bars.upto(
                    int(self._source_now(self.clock.now_utc()).timestamp()), inclusive=False
                )
                state.closes = [float(value) for value in state.bars.close[-SNAPSHOT_CLOSES:]]
                if len(state.bars):
                    baseline[symbol] = int(state.bars.time_utc[-1])
            self.metrics.increment("bars_loaded", len(state.bars))
        if baseline:
            self.scheduler.sync_baseline(baseline)
            self._log.info("Loaded initial history for %d symbols", len(baseline))

    # -------------------------------------------------------------------- stop
    def stop(self, *, timeout: float = 5.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        self._running.clear()
        self._executor.shutdown(wait=False, cancel_futures=True)
        try:
            self.source.stop()
        except Exception:
            self._log.exception("data source shutdown failed")
        self.health.update("feed", HealthState.UNKNOWN, "stopped")
        self.health.update("scheduler", HealthState.UNKNOWN, "stopped")

    # ------------------------------------------------------------- feed thread
    def _run(self) -> None:
        self._log.info("Market feed thread started")
        while not self._stop.is_set():
            started = self.clock.monotonic()
            try:
                self._iteration()
            except Exception:
                self.metrics.increment("feed_errors")
                self._log.exception("market feed iteration failed")
                self.health.update("feed", HealthState.DEGRADED, "iteration error (see log)")
                self._stop.wait(1.0)
            elapsed = self.clock.monotonic() - started
            remaining = self.config.poll_interval_s - elapsed
            if remaining > 0:
                self._stop.wait(remaining)
        self._log.info("Market feed thread stopped")

    def _iteration(self) -> None:
        if not self._ensure_source_health():
            return
        self._advance_replay()
        # "now" follows the data source: the wall clock for MT5, the replay
        # cursor for historical playback. Timing gates therefore behave the same
        # way in both modes without ever comparing unrelated timelines.
        now = self._source_now(self.clock.now_utc())
        observed: dict[str, int] = {}
        for symbol in self.config.symbols:
            state = self._states[symbol]
            self._update_symbol(symbol, state, now, observed)
        event = self.scheduler.update(observed, observed_at=now)
        if event is not None:
            self._handle_boundary(event, now)
        self._try_publish_pending(now)
        self._publish_symbol_snapshot(now)

    def _ensure_source_health(self) -> bool:
        state = getattr(self.source, "state", None)
        healthy = False
        try:
            healthy = bool(getattr(state, "is_usable", False)) and self.source.verify_connection()
        except Exception:
            healthy = False
        if healthy:
            if self._paused_reason == "data source unavailable":
                self.set_paused(None)
            self.health.update("feed", HealthState.OK, "data source connected")
            return True
        self.metrics.increment("reconnects")
        self.set_paused("data source unavailable")
        try:
            reconnected = self.source.try_reconnect(now_monotonic=self.clock.monotonic())
        except Exception:
            reconnected = False
        if reconnected:
            self._log.info("Data source reconnected")
            self._load_initial_state()
            self.health.update("feed", HealthState.OK, "reconnected")
            self.set_paused(None)
            return True
        self.health.update("feed", HealthState.ERROR, self._feed_detail(state))
        self._stop.wait(1.0)
        return False

    @staticmethod
    def _feed_detail(state: Any) -> str:
        """Human-readable feed failure: state label plus the actionable hint."""
        label = getattr(state, "label", None) or getattr(state, "value", str(state))
        guidance = getattr(state, "guidance", "") or ""
        return f"{label} — {guidance}" if guidance else str(label)

    def _advance_replay(self) -> None:
        if not isinstance(self.source, ReplayDataSource):
            return
        if self._replay_started_wall is None or self._replay_start_cursor is None:
            return
        elapsed = self.clock.monotonic() - self._replay_started_wall
        cursor = self._replay_start_cursor + timedelta(seconds=elapsed * max(0.1, self.config.replay_speed))
        end = self.source.dataset_range()[1]
        if end is not None and cursor > end:
            cursor = end
            if not self._paused_reason:
                self.set_paused("replay finished")
        self.source.set_cursor(cursor)

    def _update_symbol(
        self,
        symbol: str,
        state: SymbolState,
        now: datetime,
        observed: dict[str, int],
    ) -> None:
        tick: Tick | None = None
        try:
            tick = self.source.latest_tick(symbol)
        except BinaryBotError as exc:
            with state.lock:
                state.error = exc.user_message()
            self.metrics.increment("tick_errors")
        except Exception as exc:
            with state.lock:
                state.error = f"unexpected tick error: {exc}"
            self.metrics.increment("tick_errors")
            self._log.exception("tick fetch failed for %s", symbol)

        meta = getattr(self.source, "symbol_meta", lambda _s: None)(symbol)
        source_now = self._source_now(now)
        monotonic_now = self.clock.monotonic()
        refresh_bars = monotonic_now - self._bar_fetch_at.get(symbol, 0.0) >= self.config.bar_refresh_s
        bars: BarSeries | None = None
        if refresh_bars:
            try:
                bars = self.source.bars(symbol, self.config.bars_window)
                self._bar_fetch_at[symbol] = monotonic_now
            except BinaryBotError as exc:
                with state.lock:
                    state.error = exc.user_message()
                self.metrics.increment("bar_errors")
            except Exception:
                self.metrics.increment("bar_errors")
                self._log.exception("bar fetch failed for %s", symbol)

        with state.lock:
            if meta is not None:
                state.point = meta.point or state.point
                state.digits = meta.digits
                state.broker_symbol = meta.broker_symbol
            if tick is not None:
                state.tick = tick
                state.last_tick_at = now
                self._last_tick_metric += 1
                if tick.source == "mt5":
                    with suppress(Exception):  # pragma: no cover - defensive
                        self.time_sync.observe(tick.time_utc.timestamp(), local_utc=now)
            if bars is not None:
                # Only candles that have fully closed are analysable. Using the
                # raw cursor (which sits inside the forming candle) would leak
                # the in-progress bar into the decision and repaint results.
                completed = bars.upto(int(floor_minute(source_now).timestamp()), inclusive=False)
                state.bars = completed
                state.closes = [float(value) for value in completed.close[-SNAPSHOT_CLOSES:]]
                last_epoch = int(bars.time_utc[-1]) if len(bars) else None
                current_minute = int(floor_minute(source_now).timestamp())
                if last_epoch is not None and last_epoch == current_minute:
                    if state.forming_open_epoch != last_epoch:
                        # First sighting of this candle: the reference point for
                        # honest publication latency.
                        state.forming_seen_monotonic = monotonic_now
                    state.forming_open_epoch = last_epoch
                    state.forming_open_price = float(bars.open[-1])
                else:
                    state.forming_open_epoch = None
                    state.forming_open_price = None
                    state.forming_seen_monotonic = None
            quality = assess_quality(
                state.bars,
                tick=state.tick,
                now_utc=source_now,
                max_tick_age_s=self.config.max_tick_age_s,
                min_history_bars=self.config.min_history_bars,
                max_spread_points=self.config.max_spread_points,
                point_size=state.point,
            )
            state.quality = quality
            if state.forming_open_epoch is not None:
                observed[symbol] = state.forming_open_epoch
            bars_ready = len(state.bars) > 0
            last_completed = int(state.bars.time_utc[-1]) if bars_ready else None
            state.error = None if tick is not None else state.error

        if refresh_bars and bars_ready and self._should_analyze(symbol, last_completed):
            self._submit_analysis(symbol, state)

    def _source_now(self, fallback: datetime) -> datetime:
        """The data source's own notion of "now" (replay cursor vs UTC clock)."""
        provider = getattr(self.source, "current_time_utc", None)
        if callable(provider):
            try:
                return ensure_utc(provider())
            except Exception:  # pragma: no cover - defensive
                return fallback
        return fallback

    def _should_analyze(self, symbol: str, last_completed: int | None) -> bool:
        if last_completed is None:
            return False
        if self._analysis_bar.get(symbol) == last_completed:
            return False
        with self._states[symbol].lock:
            if self._states[symbol].analysis_running:
                return False
        return True

    def _submit_analysis(self, symbol: str, state: SymbolState) -> None:
        with state.lock:
            if state.analysis_running:
                return
            state.analysis_running = True
            bars = state.bars
            spread_points = state.quality.spread_points if state.quality else None
            quality_ok = bool(state.quality.healthy) if state.quality else False
            point = state.point
            digits = state.digits
            bar_epoch = int(bars.time_utc[-1]) if len(bars) else None
        if bar_epoch is None:
            with state.lock:
                state.analysis_running = False
            return
        self._analysis_bar[symbol] = bar_epoch
        future = self._executor.submit(
            self._analyse,
            symbol,
            bars,
            spread_points=spread_points,
            quality_ok=quality_ok,
            point=point,
            digits=digits,
            bar_epoch=bar_epoch,
        )
        self._futures[symbol] = future

    def _analyse(
        self,
        symbol: str,
        bars: BarSeries,
        *,
        spread_points: float | None,
        quality_ok: bool,
        point: float,
        digits: int,
        bar_epoch: int,
    ) -> None:
        state = self._states[symbol]
        started = time.perf_counter()
        try:
            context = self.strategy_manager.build_context(
                symbol,
                bars,
                point=point,
                digits=digits,
                spread_points=spread_points,
                data_quality_ok=quality_ok,
            )
            strategy_set = self.strategy_manager.evaluate(context)
            outcome = self.generator.generate(strategy_set, context)
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            with state.lock:
                state.strategy_set = strategy_set
                state.evaluations = strategy_set.evaluations
                state.regime = strategy_set.regime
                state.candidate = outcome.candidate
                state.candidate_bar_epoch = bar_epoch if outcome.candidate else None
                state.last_analysis_at = self.clock.now_utc()
                state.last_analysis_ms = elapsed_ms
                state.analysis_bar_epoch = bar_epoch
            self.metrics.increment("analyses")
            self.metrics.analysis_latency.record(elapsed_ms / 1000.0)
            if self.config.persist_evaluations and self.evaluations_repo is not None:
                try:
                    self.evaluations_repo.insert_many(list(strategy_set.evaluations))
                except Exception:
                    self.metrics.increment("evaluation_write_errors")
                    self._log.exception("failed to persist evaluations for %s", symbol)
            if self.snapshots_repo is not None:
                try:
                    atr_value = context.atr_value
                    self.snapshots_repo.upsert(
                        symbol=symbol,
                        candle_open_utc=bars.last_time_utc or self.clock.now_utc(),
                        close=context.price,
                        regime=strategy_set.regime.regime.value,
                        atr=float(atr_value) if np.isfinite(atr_value) else None,
                        adx=context.last_valid(context.adx_series),
                        rsi=context.last_valid(context.rsi_series),
                        spread_points=spread_points,
                        data_quality="ok" if quality_ok else "degraded",
                    )
                except Exception:
                    self.metrics.increment("snapshot_write_errors")
            if self.health.status("analysis").state is not HealthState.OK:
                self.health.update("analysis", HealthState.OK, "evaluating")
        except Exception as exc:
            self.metrics.increment("analysis_errors")
            self._log.exception("analysis failed for %s", symbol)
            self.health.update("analysis", HealthState.DEGRADED, f"{symbol}: {exc}")
        finally:
            with state.lock:
                state.analysis_running = False

    # -------------------------------------------------------------- boundaries
    def _handle_boundary(self, event: BoundaryEvent, now: datetime | None = None) -> None:
        reference = now or self._source_now(self.clock.now_utc())
        self.metrics.increment("boundaries")
        self.bus.publish(Topics.SYNC_BOUNDARY, event)
        if event.status == "degraded":
            self.health.update(
                "scheduler",
                HealthState.DEGRADED,
                f"symbols lagging: {', '.join(event.missed_symbols)}",
            )
        else:
            self.health.update(
                "scheduler", HealthState.OK, f"boundary confirmed at {event.boundary_utc:%H:%M}Z"
            )

        # Queue publication for the symbols that observed the new candle. The
        # decision uses the candle that has just closed (boundary - 60s); the
        # candidate becomes available a few milliseconds later, when the
        # analysis worker finishes. Waiting here is what keeps the published
        # signal aligned with fresh data instead of one minute old data.
        started = self.clock.monotonic()
        for symbol in event.confirmed_symbols:
            state = self._states[symbol]
            self._try_publish(symbol, state, reference)
            with state.lock:
                if state.pending_boundary is not None and state.pending_boundary >= event.boundary_utc:
                    continue
                if state.pending_boundary is not None and state.pending_started_monotonic is not None:
                    deadline = state.pending_started_monotonic + self.config.max_publication_latency_s
                    if started <= deadline:
                        # The previous candle is still inside its latency budget;
                        # keep it rather than replacing it with a newer candle.
                        continue
                state.pending_boundary = event.boundary_utc
                state.pending_observed_at = event.observed_at
                # Deadlines are wall-clock (processing) deadlines. Replay runs
                # faster than the data timeline, so a data-time deadline would
                # expire before the analysis thread could finish.
                state.pending_started_monotonic = (
                    state.forming_seen_monotonic if state.forming_seen_monotonic is not None else started
                )
            self._try_publish(symbol, state, reference)
        if event.pending_symbols:
            for symbol in event.pending_symbols:
                self._record_suppression(
                    symbol,
                    event.boundary_utc,
                    SuppressionReason.BOUNDARY_UNCONFIRMED,
                    "the new candle was not confirmed for this symbol",
                )
        if event.missed_symbols:
            for symbol in event.missed_symbols:
                self._record_suppression(
                    symbol,
                    event.boundary_utc,
                    SuppressionReason.BOUNDARY_UNCONFIRMED,
                    "symbol is lagging more than the allowed number of boundaries",
                )

    def _try_publish_pending(self, now: datetime) -> None:
        """Publish queued candidates whose analysis has finished."""
        for symbol in self.config.symbols:
            self._try_publish(symbol, self._states[symbol], now)

    def _try_publish(self, symbol: str, state: SymbolState, now: datetime) -> None:
        monotonic_now = self.clock.monotonic()
        with state.lock:
            boundary = state.pending_boundary
            observed_at = state.pending_observed_at
            started = state.pending_started_monotonic
            if boundary is None or observed_at is None or started is None:
                return
            deadline = started + self.config.max_publication_latency_s
            target_epoch = int(boundary.timestamp()) - MINUTE_SECONDS
            analysed_epoch = state.analysis_bar_epoch
            candidate = state.candidate if state.candidate_bar_epoch == target_epoch else None
            strategy_set = state.strategy_set
            quality = state.quality or DataQuality.degraded(["no assessment"])
            tick = state.tick
            broker_symbol = state.broker_symbol
            bar_count = len(state.bars)

        self._log.debug(
            "publish attempt %s boundary=%s target=%s analysed=%s candidate=%s",
            symbol,
            boundary.isoformat(),
            target_epoch,
            analysed_epoch,
            candidate is not None,
        )
        if analysed_epoch != target_epoch:
            # Analysis for the closed candle has not finished yet.
            if monotonic_now > deadline:
                self._clear_pending(state)
                self._record_suppression(
                    symbol,
                    boundary,
                    SuppressionReason.LATE_PUBLICATION,
                    "analysis did not finish within the publication latency budget",
                )
            return

        if strategy_set is None:
            self._clear_pending(state)
            self._record_suppression(
                symbol,
                boundary,
                SuppressionReason.INSUFFICIENT_EVIDENCE,
                "no strategy evaluation available for the closed candle",
            )
            return

        if candidate is None:
            outcome = self.validator.validate(
                None,
                strategy_set,
                data_quality_ok=quality.healthy,
                data_quality_detail=quality.reason,
                insufficient_history=bar_count < self.config.min_history_bars,
                at=now,
            )
            self._clear_pending(state)
            for suppression in outcome.suppressions:
                self._record_suppression(
                    symbol,
                    boundary,
                    suppression.reason,
                    suppression.detail,
                    suppression=suppression,
                )
            self.publisher.record_suppressions(outcome.suppressions)
            return

        entry_tick = self._entry_tick(tick, boundary)
        if entry_tick is None and monotonic_now <= deadline:
            # The opening quote usually lands a poll or two after the boundary.
            # Waiting inside the latency budget avoids a spurious suppression
            # while still refusing to fabricate an entry price.
            return
        # Latency is real elapsed processing time. It is expressed on the data
        # timeline (boundary + elapsed) so stored timestamps stay coherent with
        # the candle they belong to; it is never backdated to the boundary.
        latency_s = max(0.0, monotonic_now - started)
        published_at = boundary + timedelta(seconds=latency_s)
        request = PublicationRequest(
            candidate=candidate,
            strategy_set=strategy_set,
            data_quality=quality,
            boundary_utc=boundary,
            observed_at=observed_at,
            published_at=published_at,
            entry_tick=entry_tick,
            data_mode=self.config.data_mode,
            broker_symbol=broker_symbol,
            clock_drift_s=self.time_sync.drift_seconds,
            paused=bool(self._paused_reason) or not quality.healthy,
            pause_reason=self._paused_reason or f"data quality: {quality.reason}",
        )
        result = self.publisher.publish(request)
        self._clear_pending(state)
        if result.published and result.signal is not None:
            signal = result.signal
            self.metrics.increment("signals_published")
            self.metrics.publication_latency.record(signal.publication_latency_s)
            with state.lock:
                state.last_signal = signal
                state.last_suppression = None
            self.health.update(
                "scheduler",
                HealthState.OK,
                f"published {symbol} {signal.direction.value} at {signal.publication_latency_s:.2f}s latency",
            )
        elif result.suppression is not None:
            self._record_suppression(
                symbol,
                boundary,
                result.suppression.reason,
                result.suppression.detail,
                suppression=result.suppression,
            )

    @staticmethod
    def _clear_pending(state: SymbolState) -> None:
        with state.lock:
            state.pending_boundary = None
            state.pending_observed_at = None
            state.pending_started_monotonic = None

    @staticmethod
    def _entry_tick(tick: Tick | None, boundary: datetime) -> Tick | None:
        """The entry observation must belong to the new candle, never the old one."""
        if tick is None:
            return None
        age = (ensure_utc(tick.time_utc) - boundary).total_seconds()
        if age < 0 or age >= MINUTE_SECONDS:
            return None
        return tick

    def _record_suppression(
        self,
        symbol: str,
        candle: datetime,
        reason: SuppressionReason,
        detail: str,
        *,
        suppression: Suppression | None = None,
    ) -> None:
        record = suppression or Suppression(
            symbol=symbol, candle_open_utc=candle, reason=reason, detail=detail, at_utc=self.clock.now_utc()
        )
        with self._states[symbol].lock:
            self._states[symbol].last_suppression = record
        self.metrics.increment(f"suppressed_{reason.value}")
        self._recent_suppressions.append(record)
        if len(self._recent_suppressions) > 200:
            del self._recent_suppressions[:-200]

    # ------------------------------------------------------------------ events
    def _publish_symbol_snapshot(self, now: datetime) -> None:
        self.metrics.set_gauge("symbols", len(self.config.symbols))
        self.metrics.set_gauge(
            "healthy_symbols",
            sum(1 for state in self._states.values() if state.quality and state.quality.healthy),
        )
        payload = {"at": now, "symbols": {symbol: self.symbol_summary(symbol) for symbol in self._states}}
        self.bus.publish(Topics.SYMBOL_STATE, payload)

    def symbol_summary(self, symbol: str) -> dict[str, Any]:
        state = self._states[symbol]
        with state.lock:
            tick = state.tick
            quality = state.quality
            regime = state.regime
            evaluations = state.evaluations
            candidate = state.candidate
            last_signal = state.last_signal
            suppression = state.last_suppression
            return {
                "symbol": symbol,
                "broker_symbol": state.broker_symbol,
                "bid": tick.bid if tick else None,
                "ask": tick.ask if tick else None,
                "mid": tick.mid if tick else None,
                "tick_time_utc": tick.time_utc.isoformat() if tick else None,
                "tick_age_s": quality.last_tick_age_s if quality else None,
                "spread_points": quality.spread_points if quality else None,
                "point": state.point,
                "digits": state.digits,
                "healthy": bool(quality.healthy) if quality else False,
                "quality_issues": list(quality.issues) if quality else ["no assessment"],
                "bars": len(state.bars),
                "last_bar_utc": state.bars.last_time_utc.isoformat() if len(state.bars) else None,
                "forming_candle_utc": (
                    datetime.fromtimestamp(state.forming_open_epoch).isoformat()
                    if state.forming_open_epoch
                    else None
                ),
                "regime": regime.regime.value if regime else None,
                "regime_label": regime.regime.label if regime else None,
                "regime_tradeable": regime.tradeable if regime else False,
                "atr": regime.atr if regime else None,
                "adx": regime.adx_value if regime else None,
                "evaluations": [
                    {
                        "strategy": evaluation.strategy_id,
                        "direction": evaluation.direction.value,
                        "strength": round(evaluation.strength, 3),
                        "abstain_reason": evaluation.abstain_reason,
                        "reasons": list(evaluation.reasons)[:3],
                    }
                    for evaluation in evaluations
                ],
                "candidate": candidate.to_dict() if candidate else None,
                "last_signal": last_signal.to_dict() if last_signal else None,
                "last_suppression": suppression.to_dict() if suppression else None,
                "last_analysis_at": state.last_analysis_at.isoformat() if state.last_analysis_at else None,
                "analysis_ms": round(state.last_analysis_ms, 1) if state.last_analysis_ms else None,
                "analysis_running": state.analysis_running,
                "pending_boundary_utc": (
                    state.pending_boundary.isoformat() if state.pending_boundary else None
                ),
                "error": state.error,
                "closes": list(state.closes),
            }

    def bars_snapshot(self) -> dict[str, BarSeries]:
        """Completed bars per symbol (used by the outcome resolver)."""
        result: dict[str, BarSeries] = {}
        for symbol, state in self._states.items():
            with state.lock:
                bars = state.bars
            if bars is not None and len(bars) > 0:
                result[symbol] = bars
        return result

    def snapshot(self) -> dict[str, Any]:
        """Plain-data snapshot for the GUI (cheap, no DB access)."""
        now = self.clock.now_utc()
        symbols = {symbol: self.symbol_summary(symbol) for symbol in self._states}
        replay_info: dict[str, Any] = {}
        if isinstance(self.source, ReplayDataSource):
            replay_info = self.source.describe_dataset()
        diagnostics = {}
        try:
            diagnostics = self.source.diagnostics().to_dict()
        except Exception:
            diagnostics = {"state": "unknown"}
        return {
            "running": self.running,
            "paused_reason": self._paused_reason,
            "data_mode": self.config.data_mode,
            "now_utc": now.isoformat(),
            "symbols": symbols,
            "source": diagnostics,
            "replay": replay_info,
            "scheduler": {
                "degraded": self.scheduler.degraded,
                "suspended": self.scheduler.suspended,
                "last_boundary": self.scheduler.last_emitted_boundary(),
            },
            "time_sync": self.time_sync.describe(),
            "suppressions": [item.to_dict() for item in self._recent_suppressions[-20:]],
        }

    def recent_signals(self, limit: int = 50) -> list[Signal]:
        try:
            return self.signals.recent(limit)
        except Exception:
            self._log.exception("unable to load recent signals")
            return []


def build_monitor_config(settings: Any, *, data_mode: str) -> MonitorConfig:
    """Translate validated settings into a monitor configuration."""
    return MonitorConfig(
        symbols=tuple(settings.symbols.monitored),
        bars_window=max(settings.symbols.min_history_bars + 100, 800),
        max_tick_age_s=settings.symbols.max_tick_age_s,
        min_history_bars=settings.symbols.min_history_bars,
        max_spread_points=settings.symbols.max_spread_points,
        max_publication_latency_s=settings.timing.max_publication_latency_s,
        max_clock_drift_s=settings.timing.max_clock_drift_s,
        max_missed_boundaries=settings.timing.max_missed_boundaries,
        cooldown_candles=settings.signals.cooldown_candles,
        data_mode=data_mode,
        poll_interval_s=0.25 if data_mode == "mt5" else 0.05,
        replay_speed=settings.app.replay_speed,
    )


def build_pipeline(
    settings: Any, strategy_manager: StrategyManager
) -> tuple[CandidateGenerator, SignalValidator, ConflictPolicy]:
    """Create the generator/validator pair from settings (shared with research).

    Weights come from the strategy manager so the live pipeline and the
    backtester resolve conflicts identically.
    """
    policy = ConflictPolicy(
        min_agreeing=settings.signals.min_agreeing_strategies,
        min_score=settings.signals.min_consensus_score,
        max_conflict_ratio=settings.signals.max_conflict_ratio,
    )
    resolver = ConflictResolverFactory.create(strategy_manager.weights or settings.signals.weights)
    generator = CandidateGenerator(resolver, policy)
    validator = SignalValidator(
        min_agreeing=policy.min_agreeing,
        min_score=policy.min_score,
        max_conflict_ratio=policy.max_conflict_ratio,
    )
    return generator, validator, policy


class ConflictResolverFactory:
    """Tiny factory so the monitor and the backtester build identical resolvers."""

    @staticmethod
    def create(weights: dict[str, float]):
        from binary_bot.signals.conflict_resolver import ConflictResolver

        return ConflictResolver(weights)


def default_guard_and_cooldown(settings: Any) -> tuple[DuplicateGuard, CooldownTracker]:
    return DuplicateGuard(), CooldownTracker(settings.signals.cooldown_candles)


def make_publisher(settings: Any, repository: SignalRepository, bus: EventBus | None) -> SignalPublisher:
    guard, cooldown = default_guard_and_cooldown(settings)
    return SignalPublisher(
        writer=repository,
        guard=guard,
        cooldown=cooldown,
        max_latency_s=settings.timing.max_publication_latency_s,
        max_tick_age_s=settings.symbols.max_tick_age_s,
        max_drift_s=settings.timing.max_clock_drift_s,
        bus=bus,
    )


def utc_today_start() -> datetime:
    """Start of the current UTC day (used by the GUI performance card)."""
    now = utc_now()
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def regime_or_unknown(value: MarketRegime | None) -> str:
    return value.value if value is not None else "unknown"
