# Architecture

## 1. Overview

Binary Bot is a layered, event-driven desktop application.

```
┌──────────────────────────────────────────────────────────────────────────┐
│ Presentation         PySide6 (main thread only, non-blocking)            │
│   gui/app.py, gui/pages/*, gui/components/*, gui/theme/*                 │
└───────────────▲──────────────────────────────────────┬───────────────────┘
                │ Qt signals (queued, thread-safe)      │ user actions
┌───────────────┴──────────────────────────────────────▼───────────────────┐
│ Application core     core/application.py, core/lifecycle.py, EventBus    │
│   starts/stops services, owns the clock, routes events, health registry  │
└──────┬──────────────┬───────────────┬──────────────┬────────────────────┘
       │              │               │              │
┌──────▼─────┐ ┌──────▼──────┐ ┌──────▼──────┐ ┌─────▼──────┐ ┌────────────┐
│ Data layer │ │Synchroniser │ │ Analysis    │ │ Signal     │ │ Storage    │
│ mt5_        │ │ clock.py    │ │ indicators/ │ │ pipeline   │ │ SQLite     │
│ connector,  │ │ candle_     │ │ strategies/ │ │ signals/   │ │ repositories│
│ market_feed │ │ scheduler   │ │ strategy_   │ │ validator  │ │ migrations │
│ data_       │ │ time_sync   │ │ manager.py  │ │ conflict   │ │            │
│ validator   │ │ latency_    │ │             │ │ dedup/pub  │ │            │
│ candle_     │ │ monitor     │ │             │ │            │ │            │
│ builder     │ │             │ │             │ │            │ │            │
└────────────┘ └─────────────┘ └─────────────┘ └────────────┘ └────────────┘
       │                                    │
┌──────▼────────────────────────────────────▼──────────────────────────────┐
│ Research (offline, same decision code)   monitoring/ (health, metrics)   │
│ research/backtester.py, walk_forward.py, calibration.py, reporting.py    │
└──────────────────────────────────────────────────────────────────────────┘
```

Dependency rule: **downward only**. GUI → core → services → domain/utilities.
No module imports the GUI. `data` never imports `gui` or `signals`; strategies
never import `storage`; the signal pipeline never talks to MT5 directly.

## 2. Module map

| Package | Responsibility | Key types |
|---|---|---|
| `core` | application composition, lifecycle, thread-safe event bus, exception taxonomy | `Application`, `ServiceState`, `EventBus`, `BinaryBotError` |
| `config` | layered TOML + defaults + env overrides, Pydantic validation | `Settings`, `load_settings` |
| `data` | market-data abstraction, MT5 read-only adapter, symbol mapping, validation, candle construction, historical loading | `MarketDataSource`, `MT5DataSource`, `Tick`, `Candle`, `SymbolMapper` |
| `synchronization` | clock/timezone handling, M1 boundary scheduling, drift/latency measurement | `Clock`, `CandleScheduler`, `LatencyMonitor` |
| `indicators` | vectorised, side-effect-free numeric functions | `atr`, `rsi`, `adx`, `bollinger`, `realized_volatility`, `swing_points`, … |
| `strategies` | five independent engines + manager, pure decision functions | `Strategy`, `StrategyEvaluation`, `StrategyManager` |
| `signals` | candidates → validated signal record; conflict resolution; dedup; publication | `SignalCandidate`, `Signal`, `SignalPipeline`, `ConflictResolver` |
| `research` | backtest, walk-forward, calibration, performance, reporting, CLI | `Backtester`, `WalkForwardAnalyzer`, `PerformanceReport` |
| `storage` | SQLite connection, migrations, repositories, retention, backup | `Database`, `SignalRepository`, `MigrationRunner` |
| `monitoring` | health registry, metrics counters, diagnostics bundle | `HealthRegistry`, `Metrics`, `Diagnostics` |
| `gui` | PySide6 shell, pages, components, theme | `BinaryBotWindow`, `DashboardPage` |
| `utils` | logging, paths, time helpers, redaction | `configure_logging`, `AppPaths` |

## 3. Concurrency model

| Thread | Runs | Never runs |
|---|---|---|
| Qt main thread | GUI, `QtBridge` slot dispatch | MT5 calls, strategy maths, DB writes |
| Data feed thread | `MarketFeed` polling loop: ticks + latest bars per symbol | GUI, signal publication |
| Scheduler thread | `CandleScheduler`: boundary detection + publication trigger | heavy maths |
| Analysis pool (`ThreadPoolExecutor`, `max_workers = symbols * 2`) | per-symbol indicator + strategy evaluation | GUI |
| DB writer | called from scheduler / analysis threads under a connection-per-thread policy | GUI painting |
| Research CLI | backtests | GUI |

Rules:
- **Per-symbol isolation**: each `SymbolContext` has its own lock and its own
  analysis task; one slow pair cannot starve the others. The pool has more
  workers than symbols so at most one symbol waits behind another.
- **Bounded queues**: tick queues use `maxsize` + "drop oldest with a metric
  increment" so latency never grows unboundedly; history buffers use
  `deque(maxlen)`.
- **Events cross threads only through the `EventBus`** (thread-safe subscriber
  registry, callbacks invoked outside the lock) and, for the GUI, through
  `QtBridge`, which converts bus events into `Signal` emissions with
  `Qt.QueuedConnection`.
- **Shutdown**: `Application.stop()` sets a stop flag, closes queues (sentinels),
  joins threads with timeout, shuts down the executor with `cancel_futures`,
  flushes and closes the database. MT5 `shutdown()` is called only by the
  connector owner, exactly once.

## 4. Market data flow

```
MT5 terminal ──copy_rates_from_pos/copy_rates_range/symbol_info_tick──►
MT5DataSource ──► DataValidator (NaN, ordering, duplicates, staleness, spread)
             ──► CandleBuilder (M1 aggregation for tick-derived bars)
             ──► SymbolContext.replace_bars()  [immutable snapshot handed to analysis]
             ──► AnalysisTask (indicators + 5 strategies)  ──► StrategyEvaluation[]
             ──► SignalCandidate[]  (prepared before boundary)
             ──► CandleScheduler.at_boundary()  ──► SignalPipeline.evaluate()
             ──► Signal record  ──► SignalRepository.insert()  ──► EventBus
```

`SymbolContext` is the single source of truth per pair and is only mutated by
its owning worker under `ctx.lock`; readers receive copies (numpy arrays are
replaced, never mutated in place).

## 5. Candle synchronisation (critical path)

1. `CandleScheduler` computes the next UTC M1 boundary from the **last broker
   bar timestamp** observed by the feed (`last_bar_open + 60s`), not from the
   wall clock. Wall clock is used only to know *when to look*.
2. Between boundaries (`t+5s … t+55s`) analysis is pre-computed for the
   completed candle `t`.
3. At the boundary the scheduler waits for the feed to observe a bar with
   `open_time == expected_boundary`. When it appears:
   - the first tick of the new candle provides the entry observation price
     (a missing tick ⇒ no publication, never a fabricated price);
   - freshness, spread and drift gates are re-checked;
   - the prepared candidate is published (or suppressed) with real timestamps.
4. `publication_latency = published_at_utc - observed_boundary_utc`, persisted
   as-is. If it exceeds `timing.max_publication_latency_s`, the signal is
   recorded as `suppressed` with reason `late_publication`, never back-dated.
5. If no new bar is observed within `2 × M1`, the scheduler raises
   `SyncDegraded` and signal eligibility is suspended until recovery.

## 6. Signal model and lifecycle

```
candidate ──► validation gates ──► conflict resolution ──► dedup ──► published
   │                │                     │                  │
   └── rejected (reason recorded, never shown as a signal) ─┘
```

Stages, each producing an auditable record:

| Stage | Module | Failure → outcome |
|---|---|---|
| Data quality | `signals/validator.py` | `suppressed:data_quality` |
| Market regime | `strategies/volatility_strategy.py` | strategy abstains / `suppressed:regime` |
| Reliability / min sample | `signals/validator.py` | `suppressed:insufficient_evidence` |
| Directional conflict | `signals/conflict_resolver.py` | `suppressed:conflict` |
| Timing / freshness | `signals/publisher.py` | `suppressed:stale` / `late` |
| Duplicate | `signals/deduplicator.py` + DB UNIQUE | silently skipped (idempotent) |

## 7. Database design (SQLite, WAL)

| Table | Purpose | Key columns / indexes |
|---|---|---|
| `schema_migrations` | applied migration ids | `version` PK |
| `signals` | published signals | `id` PK, `symbol, candle_open_utc` UNIQUE, `published_at_utc`, `direction`, `status` |
| `signal_evidence` | per-strategy evidence for a signal | `signal_id` FK, `strategy`, `direction`, `strength`, `details_json` |
| `strategy_evaluations` | every evaluation cycle (sampled by policy) | `symbol`, `evaluated_at_utc`, `strategy`, `direction`, `strength`, `abstain_reason` |
| `market_snapshots` | latest per-candle snapshot per symbol | `symbol, candle_open_utc` UNIQUE, `regime`, `atr`, `spread_points`, `close` |
| `connection_events` | MT5 lifecycle/diagnostic events | `occurred_at_utc`, `kind`, `detail` |
| `app_events` | structured application log mirror | `category`, `level`, `message_json` |
| `performance_snapshots` | computed research/roll-up metrics | `computed_at_utc`, `scope`, `metrics_json` |
| `settings_overrides` | GUI-edited settings | `key` PK, `value_json`, `updated_at_utc` |

Concurrency: WAL + `busy_timeout=5000`; each thread uses its own connection
(`check_same_thread=True`); writes are short transactions. The schema is
created by numbered migrations (`storage/migrations.py`) executed inside a
transaction and recorded in `schema_migrations`; a failed migration rolls back.

Data location: `%LOCALAPPDATA%\BinaryBot\data\binary_bot.db` (Windows),
`~/.local/share/BinaryBot/...` (Linux/macOS), overridable via `storage.database_path`.

## 8. Error handling and recovery

- Exception taxonomy in `core/exceptions.py`: `ConfigError`, `DataUnavailable`,
  `DataValidationError`, `SyncError`, `StorageError`, `MT5Error`,
  `StrategyError`, `SignalRejected`.
- Worker loops wrap each iteration: expected domain errors → log + health
  event + continue; unexpected exceptions → log with traceback, increment
  `worker_errors`, mark the symbol degraded, and restart the loop after
  backoff (bounded). No bare `except: pass`.
- MT5 loss ⇒ feed marks all symbols `stale`, eligibility suspended, reconnect
  loop with exponential backoff (1,2,4,8,16,30 s cap), then history
  resynchronisation and duplicate-bar rejection.
- DB failure ⇒ retry once, then surface a blocking GUI error; signals are
  buffered in memory (bounded) so a short DB outage does not lose them.

## 9. Security architecture

- Read-only MT5 API surface, enforced by an allow-list test.
- No inbound listeners, no auto-update, no dynamic code loading.
- Logs pass through a redaction filter (passwords/tokens/login patterns).
- Config file is loaded from user-owned paths only; TOML parsing uses the
  standard library and strict Pydantic validation with bounded ranges.

## 10. Key architectural decisions (ADR summary)

1. **stdlib `sqlite3` instead of SQLAlchemy.** Zero extra runtime dependency,
   smaller PyInstaller bundle, explicit SQL and explicit migrations. Trade-off:
   hand-written mapping code, mitigated by typed repositories and tests.
2. **Custom QPainter charts instead of pyqtgraph.** Removes a dependency and
   its OpenGL assumptions on older Windows GPUs; charts here are simple lines,
   bars and candles. Trade-off: more GUI code, covered by GUI tests.
3. **No SciPy.** Wilson intervals, bootstrap and normal quantiles are
   implemented in NumPy (well-tested). Saves ~40 MB in the EXE and avoids a
   second BLAS stack.
4. **Strategies are pure functions over an immutable snapshot** so that the
   live path and the backtester are literally the same code — the strongest
   practical defence against look-ahead bias.
5. **A `MarketDataSource` protocol** keeps MT5 optional at import time (so
   research, tests and CI can run on Linux) without ever simulating live data.
