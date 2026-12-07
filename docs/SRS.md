# Software Requirements Specification (SRS)

**Product:** Binary Bot — Advanced Forex Binary Trading Signal Analyzer
**Version:** 1.0.0
**Status of this document:** implementation baseline (requirements are
traceable to code and tests; see `docs/TRACEABILITY.md`).

## 1. Purpose and scope

Binary Bot is a Windows desktop application that reads real-time and historical
Forex market data from an existing MetaTrader 5 (MT5) terminal, analyses five
currency pairs concurrently, and publishes **informational** CALL/PUT signals for
a one-minute horizon. It is a decision-support and research tool.

**Explicitly out of scope (and forbidden):** order placement, trade execution,
GUI automation of any trading platform, management of a customer's broker
account, copy-trading, and any claim of guaranteed performance.

## 2. Definitions

| Term | Meaning |
|---|---|
| M1 | One-minute candle on the MT5 server clock. |
| Signal | A structured record (pair, direction, entry observation, expiry, evidence) published at an M1 boundary. |
| Publication latency | Time between the observed M1 boundary and the signal record being persisted. |
| Consensus | Reliability-weighted agreement of independent strategies. |
| Replay | Deterministic playback of stored historical bars; never live data. |
| Payout ratio | Net profit per unit stake on a winning binary contract. |

## 3. Functional requirements

### FR-1 Market data acquisition (MT5, read-only)
- FR-1.1 Discover an installed `terminal64.exe` (configured path, common
  install roots, running process, registry hints).
- FR-1.2 Connect to a running terminal; start it only when
  `mt5.auto_start_terminal` is true; never spawn duplicate instances.
- FR-1.3 Verify terminal, connection, server, symbol and tick availability
  separately, and report distinct diagnostic states.
- FR-1.4 Resolve broker symbol suffixes automatically (`EURUSD`, `EURUSD.a`,
  `EURUSDm`, `EURUSD.raw`, …) and expose the resolved mapping.
- FR-1.5 Reconnect with exponential backoff, bounded retries and a
  resynchronisation of recent candles after recovery.
- FR-1.6 Read only: the set of allowed MT5 calls is enumerated in
  `binary_bot/data/mt5_connector.py` and enforced by a test.

### FR-2 Multi-symbol monitoring
- FR-2.1 Monitor EURUSD, GBPUSD, USDJPY, USDCHF, AUDUSD concurrently
  (configurable).
- FR-2.2 Slow analysis of one symbol must not delay another (independent
  contexts + worker pool).
- FR-2.3 Maintain per-symbol state: last tick, spread, candles, regime,
  indicator cache, strategy evaluations, data-quality status.

### FR-3 Time and candle synchronisation
- FR-3.1 Trust the MT5 server/broker timestamps for candle boundaries.
- FR-3.2 Detect a new M1 candle from observed bars/ticks, not from the Windows
  clock alone.
- FR-3.3 Pre-compute candidate signals before the boundary using only completed
  candles.
- FR-3.4 At the boundary, re-validate freshness and publish with the *real*
  observation and publication timestamps.
- FR-3.5 Suppress the signal when the boundary cannot be confirmed, when the
  opening tick is missing, or when latency/clock drift exceed limits.
- FR-3.6 Record every timing field listed in the specification (§7.4).

### FR-4 Strategies (five independent engines)
- FR-4.1 Structure / price action.
- FR-4.2 Trend, momentum and acceleration.
- FR-4.3 Volatility and market regime.
- FR-4.4 Liquidity and key-level behaviour.
- FR-4.5 Quantitative statistical pattern engine.
- FR-4.6 Each engine returns an evaluation with direction, strength, evidence,
  invalidating conditions, or an explicit abstain reason.
- FR-4.7 No engine may use information unavailable at decision time.

### FR-5 Signal pipeline
- FR-5.1 Data-quality gate, regime gate, reliability gate.
- FR-5.2 Reliability-weighted conflict resolution with documented abstain rules.
- FR-5.3 One published signal per pair per M1 candle (idempotent, enforced by a
  UNIQUE constraint in SQLite as well as in code).
- FR-5.4 Structured, reproducible signal record with human-readable reasons.
- FR-5.5 Strength score separated from calibrated probability; calibration only
  displayed when an out-of-sample calibration report exists.

### FR-6 Research
- FR-6.1 Reproducible backtest that reuses the live decision code path.
- FR-6.2 In-sample / out-of-sample / walk-forward evaluation.
- FR-6.3 Metrics: counts, win rate, Wilson confidence interval, streaks,
  per-strategy, per-pair, per-regime performance, break-even win rate for the
  stated payout.
- FR-6.4 Parameter sensitivity and bootstrap uncertainty.
- FR-6.5 Strategy acceptance gate with explicit, pre-registered criteria.

### FR-7 GUI
- FR-7.1 Header with branding, version, MT5 status, local time, health, settings.
- FR-7.2 Five pair cards (bid/ask, freshness, candle state, regime, strategies,
  latest signal, data health).
- FR-7.3 Live signal feed, searchable/filterable/exportable signal history.
- FR-7.4 Strategy monitor, performance dashboard (computed values only),
  MT5 diagnostics, settings, log viewer.
- FR-7.5 Responsive layouts at 1920×1080, 1600×900, 1366×768 and 125%/150%
  scaling; no clipping or overlap; no frozen UI during data processing.

### FR-8 Persistence
- FR-8.1 SQLite in the user-data directory with versioned migrations.
- FR-8.2 Transactional writes, indexes, retention pruning, backup/restore,
  crash recovery.

### FR-9 Operations
- FR-9.1 Structured, rotating, redacted logs by category.
- FR-9.2 Diagnostic bundle export.
- FR-9.3 Graceful startup/shutdown; worker exception boundaries; no silent
  exception swallowing.

## 4. Non-functional requirements

| ID | Requirement |
|---|---|
| NFR-1 | Per-pair evaluation completes in < 150 ms on a modern 4-core CPU for 20 000 bars (typical M1 window ≈ 1 500 bars). |
| NFR-2 | Publication latency p95 < 1.5 s after boundary on a healthy terminal. |
| NFR-3 | Idle memory < 400 MB; no unbounded queues (bounded `queue.Queue` / `deque(maxlen)`). |
| NFR-4 | GUI remains interactive while workers run (Qt event loop never blocked by MT5 calls). |
| NFR-5 | Graceful shutdown < 5 s including worker termination and DB close. |
| NFR-6 | No credential storage; read-only broker interaction; no inbound socket. |
| NFR-7 | Reproducible builds: pinned `requirements.lock`, deterministic UI assets. |
| NFR-8 | ≥ 85 % statement coverage of non-GUI core modules (measured in CI). |

## 5. Constraints

- Windows 10/11 64-bit; MT5 terminal installed separately by the user.
- Python 3.11–3.13; no paid or subscription services.
- The binary contract, its payout and its execution price are outside the
  system; outcomes are measured on the MT5 reference feed.

## 6. Acceptance criteria (summary)

The product is releasable when: CI is green (lint, types, tests, security,
build), the Windows artifact launches on a clean VM, the five pairs are
discovered, signals are only emitted with valid data and recorded timings, and
every research claim is reproducible from a committed script and dataset
manifest. Live-market verification requires a Windows machine with MT5 and is
tracked separately (see `docs/RELEASE_ACCEPTANCE.md`).
