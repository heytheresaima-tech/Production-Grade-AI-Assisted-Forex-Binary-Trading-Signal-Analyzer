# Binary Bot

**A signal-only desktop analyzer for one-minute Forex binary contracts.**
Reads MetaTrader 5 (or a local historical dataset), evaluates five independent
strategies at every M1 candle boundary, and publishes a signal **only** when the
evidence agrees and every data-quality gate passes. It never places an order.

<p align="center">
  <img src="assets/icons/app.png" width="96" alt="Binary Bot icon">
</p>

![Dashboard in replay mode](docs/screenshots/01-dashboard.png)

<p align="center"><sub>Replay mode: historical bars, synthetic dataset, every label says so.</sub></p>

---

## What this is

* A **research and monitoring tool** for 1-minute binary signals, with a
  desktop UI, an audit trail in SQLite, a backtester that reuses the live
  decision code, and diagnostics that explain why *no* signal was published.
* **Deterministic.** No machine-learning model, no hidden heuristics, no
  "AI sentiment" layer. Every rejection is a named reason with a stored detail.
* **Honest about its limits.** The bundled demo backtest loses to break-even
  and the application says so, in the README, in the report and in the UI.

## What this is not

* **Not an execution system.** There is no buy/sell button, no order API, no
  ticket management, no account credentials. The MT5 integration is read-only.
* **Not a predictor.** Strategies emit a *score*, never a probability. The UI
  labels it "strength" precisely because it is not calibrated.
* **No LLM or ML model at runtime.** Despite the repository name, every
  decision comes from documented rules and indicators. Nothing is sent to a
  third-party service; the application works fully offline.
* **Not a profitability claim.** See [Research](#research-and-backtesting) and
  the [disclaimer](#disclaimer).

---

## Screenshots

| | |
|---|---|
| **Signals** — every published record with its evidence, gate results and latency | **Strategies** — per-pair verdict or explicit abstention |
| ![Signals](docs/screenshots/02-signals.png) | ![Strategies](docs/screenshots/03-strategies.png) |
| **Performance** — win rate with Wilson interval, break-even line, sample-size warning | **Diagnostics** — feed, scheduler, clock and hint export |
| ![Performance](docs/screenshots/04-performance.png) | ![Diagnostics](docs/screenshots/05-diagnostics.png) |
| **Settings** — validated configuration read back from disk | **Logs** — structured JSON, filtered, auto-refreshing |
| ![Settings](docs/screenshots/06-settings.png) | ![Logs](docs/screenshots/07-logs.png) |

All screenshots are produced by the application itself (offscreen Qt):

```bash
QT_QPA_PLATFORM=offscreen BINARY_BOT_HOME=/tmp/shot-demo PYTHONPATH=src \
  python -m binary_bot.main --data-mode replay --replay-dataset /tmp/demo_dataset \
  --screenshot-all /tmp/shots --screenshot-size 1920x1080 --screenshot-delay 70000
```

They are regenerated whenever the UI changes, so a stale image is a review flag,
not a marketing asset.

---

## Design principles

1. **Signal time is the candle boundary, not "whenever analysis finished".**
   A signal for the candle opening at `19:18:00Z` carries that timestamp, its
   entry is the first observed quote inside that candle, and its expiry is
   exactly one minute later. Nothing is backdated.
2. **Only closed candles are analysed.** The forming M1 bar is excluded from
   every strategy input *and* from the replay quote, which removes the two
   classic sources of look-ahead bias: self-inclusion and using a candle's
   final close as its entry price.
3. **Latency is measured, not assumed.** Publication latency is the wall-clock
   time from the moment the new candle was first observed to the moment the
   record was committed. In replay that is real processing time (typically
   50–300 ms); a boundary that misses the configurable budget is suppressed,
   never published late.
4. **Every gate is visible.** Insufficient history, stale ticks, wide spreads,
   clock drift, scheduler degradation, cold start, paused signals and missing
   MT5 each have a reason code, a metric counter and a UI surface.
5. **One decision code, two consumers.** The GUI monitor and the backtester
   call the same strategy manager and the same validator. Research cannot drift
   away from production behaviour without breaking tests.
6. **Replay can never be mistaken for live.** Replay carries a persistent
   banner, a `REPLAY` badge, `data_mode='replay'` on every row, a separate
   statistics scope, and the dataset's `synthetic` flag when applicable.

---

## Quick start

### Requirements

* Python **3.11–3.13**. The suite is verified here on 3.11; CI targets 3.11 and 3.12 on Linux and Windows.
* Windows 10/11 for live MT5 data; Linux/macOS work for the GUI and replay.
* MetaTrader 5 **optional**: the application starts without it and explains
  what is missing.

### Install (any OS)

```bash
git clone https://github.com/heytheresaima-tech/Production-Grade-AI-Assisted-Forex-Binary-Trading-Signal-Analyzer.git
cd Production-Grade-AI-Assisted-Forex-Binary-Trading-Signal-Analyzer
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -e ".[dev]"          # dev adds pytest/ruff; drop it for a plain install
```

On Windows, add live data support:

```powershell
pip install -e ".[mt5,dev]"
```

### Run — live (Windows + MT5 terminal)

```powershell
python -m binary_bot.main
```

The first run writes a user configuration to
`%LOCALAPPDATA%\BinaryBot\config.toml` (Linux: `~/.local/share/BinaryBot`).
Edit it, or use the Settings page to see the resolved values. The terminal must
be logged in; credentials are never requested or stored by this application.

### Run — replay (any OS, no terminal)

```bash
python scripts/generate_demo_dataset.py --output /tmp/demo_dataset --bars 1200
python -m binary_bot.main --data-mode replay --replay-dataset /tmp/demo_dataset
```

The generator writes a manifest with `"synthetic": true`. Any folder of
`SYMBOL_M1.csv` / Parquet files with a `time_utc` column works, including data
exported from MT5:

```bash
python -m binary_bot.research.cli export --output /path/to/dataset --days 180
```

Replay accelerates the data clock (`replay_speed = 12.0`, one M1 candle every
~5 s) while the publication latency budget stays in real time, which is what
makes replay a meaningful test of the timing path.

### Portable Windows build

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
dist\BinaryBot\BinaryBot.exe
```

See [`packaging/README.md`](packaging/README.md) for the one-directory
rationale, signing and runtime locations. The executable is unsigned.

---

## Configuration

Precedence: CLI flags → environment → user config → bundled defaults.

| File | Purpose |
|---|---|
| [`config/default_config.toml`](config/default_config.toml) | documented defaults, never edited in place |
| `%LOCALAPPDATA%\BinaryBot\config.toml` | per-user overrides |
| `BINARY_BOT_HOME` | relocates the whole data dir (tests, demos, portable use) |
| `--config`, `--data-mode`, `--replay-dataset`, `--log-level` | one-off CLI overrides |

### Key settings

| Section | Setting | Default | Meaning |
|---|---|---|---|
| `app` | `data_mode` | `mt5` | `mt5` or `replay` |
| | `replay_speed` | `12.0` | playback multiplier (12 → one candle / 5 s) |
| | `retention_days` | `365` | pruning horizon for signals and events |
| `symbols` | `monitored` | EURUSD, GBPUSD, USDJPY, USDCHF, AUDUSD | five majors |
| | `min_history_bars` | `500` | cold-start gate |
| | `max_tick_age_s` | `5.0` | staleness gate |
| | `max_spread_points` | `30` | spread gate (`0` disables) |
| `timing` | `max_publication_latency_s` | `3.0` | late boundaries are suppressed |
| | `max_clock_drift_s` | `2.0` | MT5 vs local clock |
| `signals` | `min_agreeing_strategies` | `2` | consensus floor |
| | `min_consensus_score` | `0.45` | weighted support floor |
| | `max_conflict_ratio` | `0.55` | opposition / support ceiling |
| | `cooldown_candles` | `0` | per-symbol cooldown after publication |
| `strategies` | `statistical` | `false` | research-only engine |
| `research` | `net_payout_ratio` | `0.85` | break-even 54.05 % |

Unknown keys are rejected at start-up instead of being silently ignored.

---

## How a signal is produced

```
t = 19:17:59.9   M1 candle 19:17 closes (last closed bar = 19:17)
t = 19:18:00.0   boundary seen → snapshot bars strictly < 19:18
t ≈ +20..80 ms   indicators + 5 strategies evaluate candle 19:17 (parallel per symbol)
                 validator: agreement, weighted score, conflict, regime, gates
t ≈ +50..300 ms  publisher: dedup, gate order, SQLite commit, GUI event
                 entry = mid of the first quote observed inside 19:18
                 expiry = 19:19:00Z, one minute after the boundary
t = 19:19:00.0   outcome resolved against the 19:18 close (win / loss / tie)
```

Pipeline stages, in order:

1. **Data quality** — connection, tick age, spread, history length, clock sync.
2. **Regime** — `trending_up`, `trending_down`, `ranging`, `volatility_contraction`,
   `volatile`, `abnormal`; `abnormal` blocks publication.
3. **Strategies** — five engines vote `CALL`, `PUT` or `NEUTRAL`, each with a
   strength score, reasons, conditions and invalidators.
4. **Consensus** — weighted `support / (support + 0.5·neutral)`, agreement count,
   conflict ratio.
5. **Publication** — duplicate guard, latency budget, boundary ownership; the
   record stores the evidence, the gate results and the measured latency.
6. **Resolution** — a background resolver settles each signal at expiry and
   stores the outcome; unresolved rows stay visible as such.

A signal is never shown without context: the pair cards plot the trailing
60 minutes, and the detail view reports the candle, the publication instant and
the expiry, so the minimum three-minute informational horizon is always
exceeded. The contract horizon itself stays at one minute — the tool does not
invent longer expiries.

Every suppression is written with a reason code (`insufficient_evidence`,
`conflict`, `regime_unsuitable`, `no_entry_tick`, `late_publication`,
`duplicate`, `paused`, …) and surfaced in the dashboard's *Why no signal?* card.

---

## Research and backtesting

Research reuses the production decision path; only the clock and the feed are
synthetic.

```bash
python -m binary_bot.research.cli describe   --dataset /tmp/demo_dataset
python -m binary_bot.research.cli backtest   --dataset /tmp/demo_dataset --report report.md --json result.json
python -m binary_bot.research.cli walkforward --dataset /tmp/demo_dataset
python -m binary_bot.research.cli sensitivity --dataset /tmp/demo_dataset
python -m binary_bot.research.cli export     --output dataset --days 180
```

### Result on the bundled synthetic dataset (2026-12-07)

| Metric | Value |
|---|---|
| Bars evaluated | 3 500 |
| Candidates / published | 943 / 943 |
| Resolved | 943 (CALL 410 / PUT 533) |
| Wins / losses / ties | 430 / 415 / 98 |
| Win rate | **50.89 %** (95 % Wilson 47.52–54.25 %) |
| Break-even at 0.85 payout | **54.05 %** |
| Edge | **−3.17 pp** |
| Acceptance gate | **NOT ACCEPTED** (win rate below break-even) |

Full report: [`docs/research/backtest-synthetic-2026-12-07.md`](docs/research/backtest-synthetic-2026-12-07.md).
The dataset is synthetic, so this proves reproducibility — not market behaviour.

### Why ties are reported separately

A binary contract settles win, loss, or exactly at the strike. A tie returns the
stake but is not a win; folding ties into either column would flatter or punish
the result. Ties are therefore excluded from the win-rate denominator and shown
next to it.

### Why the break-even line is the only honest benchmark

At payout `p`, a win returns `p·stake` and a loss costs the stake, so
`win_rate · p − (1 − win_rate) = 0` ⇒ `win_rate = 1 / (1 + p)`. For `p = 0.85`
that is **54.05 %**. Any comparison to "percentage of correct calls above 50 %"
ignores the payout and is meaningless.

### Limitations of these numbers

* Synthetic data with hand-set trend/volatility regimes — no broker, no spread
  dynamics, no gaps, no news.
* Entry at bar open, exit at bar close; a real platform has its own strike price
  and its own minute definition.
* No slippage, no missed fills, no payout changes, no stake limits.
* One dataset, one configuration; no out-of-sample claim is made.
* Walk-forward and sensitivity exist to make overfitting visible, not to
  certify an edge.

---

## Architecture

Layered, event-driven, downward-only dependencies (full diagrams in
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)):

| Layer | Package | Responsibility |
|---|---|---|
| Presentation | `gui/` | PySide6 shell, pages, theme; never blocks on I/O |
| Core | `core/` | composition, lifecycle, event bus, clock, health |
| Services | `data/`, `synchronization/`, `signals/`, `storage/`, `monitoring/` | market data, boundary scheduling, pipeline, SQLite, diagnostics |
| Domain | `indicators/`, `strategies/`, `research/` | pure maths, rules, evaluation |
| Utilities | `utils/` | logging, paths, time, redaction |

Threads: Qt main thread, market-feed thread, scheduler thread, per-symbol
analysis pool, DB resolver. Cross-thread communication goes through a
thread-safe `EventBus` and a queued `QtBridge`; shutdown joins with timeouts and
flushes the database.

Storage is SQLite with versioned migrations and per-thread connections:
`signals`, `signal_evidence`, `signal_outcomes`, `strategy_evaluations`,
`market_snapshots`, `connection_events`, `app_events`, `performance_snapshots`,
`research_runs`, `settings_overrides`, `schema_migrations`.

Operational features: retention/pruning, backup on start-up (kept 5 deep),
diagnostics bundle (JSON + log tail) from the UI or `--diagnostics`, CSV export
of the filtered signal table, structured JSON logs with redaction.

---

## Testing and quality

```bash
PYTHONPATH=src python -m pytest -q          # 145 tests
ruff check src tests scripts
ruff format --check src tests scripts
```

* Unit tests for indicators, strategies, consensus maths, outcome resolution,
  payout/Wilson performance maths, storage and migrations.
* Synchronisation tests for boundary detection, missed boundaries, deferred
  publication and clock drift.
* An **integration test** that runs the full replay pipeline (data source →
  monitor → strategies → SQLite → outcome resolver) and asserts structural
  facts: boundary alignment, entry time equal to candle open, expiry exactly
  one minute later, plausible latency, stored evidence, replay-only rows.
* A regression test that the replay quote never uses the forming candle.
* `tests/test_no_execution.py` asserts no execution API symbols exist.

CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs lint on Linux,
tests on Linux and Windows for Python 3.11/3.12, a headless replay smoke test,
and the research CLI.

**What is not covered here:** live MT5 behaviour (needs a Windows terminal),
multi-monitor DPI quirks, and long-running soak tests. Those are listed in the
[risk register](docs/RISK_REGISTER.md), not hidden.

---

## Troubleshooting

Without a terminal the application still opens and explains the problem instead
of failing silently:

![Dashboard without MT5](docs/screenshots/08-no-mt5.png)

| Symptom | Cause | Fix |
|---|---|---|
| "MT5 package not installed" on Diagnostics | `MetaTrader5` missing or non-Windows | live data requires Windows; replay works everywhere |
| Terminal not found | path not auto-detected | set `mt5.terminal_path` in the user config |
| No signals for minutes | goals are unmet, not broken | read *Why no signal?* on the dashboard |
| `late_publication` everywhere | slow machine or too-small budget | raise `timing.max_publication_latency_s`; do not expect backdated signals |
| `insufficient_history` | fewer bars than `min_history_bars` | wait for warm-up or use a longer dataset |
| `no_entry_tick` | no quote inside the first minute of the candle | check feed health; replay ticks follow the playhead |
| Qt "could not load the platform plugin" | headless environment | `QT_QPA_PLATFORM=offscreen` for screenshots/CI |
| Empty evidence table | old database schema | delete the database or let migrations run |

Logs live in `<data dir>/logs/` (`binary_bot.log`, `errors.log`). The
Diagnostics page exports both plus a JSON report.

---

## Trade-offs and decisions

| Decision | Alternative | Why |
|---|---|---|
| M1 boundary signals, 1-minute expiry | multi-timeframe / longer horizon | matches the contract type; keeps the comparison to break-even meaningful |
| Signal-only, read-only MT5 | broker execution | eliminates a class of catastrophic failure; keeps the tool deployable |
| SQLite | server database | single-user desktop, zero-install, crash-safe with WAL |
| Deterministic rules | ML classifier | explainable, testable, no silent drift; a model would need a documented training protocol |
| Synchronous commit before GUI event | fire-and-forget UI | the UI can never show a signal that is not persisted |
| Publication latency measured from candle sighting | latency from analysis start | the user cares about time-to-signal, not code-path timing |
| Replay speed decoupled from latency budget | accelerate everything | replay would otherwise "prove" a latency budget it never exercised |
| One-directory PyInstaller build | one-file EXE | fast start, inspectable config, fewer AV false positives |
| Statistical engine disabled | enable all five | it has not passed the out-of-sample gate; see [`docs/STRATEGIES.md`](docs/STRATEGIES.md) |

---

## Limitations and non-goals

* **No execution, no account access, no credentials.**
* No live-market validation in this repository's CI: MT5 requires Windows and a
  logged-in terminal.
* The bundled dataset is synthetic; results say nothing about real markets.
* Binary-option platforms differ from MT5 in strike, payout, expiry rules and
  quote construction. Outcomes measured on the MT5 reference feed can differ
  from platform outcomes.
* Five majors only by default; other symbols depend on broker suffixes and
  history availability.
* No mobile/web client.

---

## Disclaimer

This software is provided for research and educational purposes. It is **not
financial advice**, not a recommendation, and not a promise of results. Binary
options are high-risk products and are restricted or banned in many
jurisdictions; check the rules that apply to you. Past performance — including
every number in this README — does not predict future results. You are
responsible for anything you do with this code.

Licensed under the [MIT License](LICENSE).

---

## Documentation

| Document | Contents |
|---|---|
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | layers, threads, data flow, failure handling |
| [`docs/SRS.md`](docs/SRS.md) | requirements and acceptance criteria |
| [`docs/STRATEGIES.md`](docs/STRATEGIES.md) | rules, gates, abstentions, activation status |
| [`docs/TESTING_STRATEGY.md`](docs/TESTING_STRATEGY.md) | test levels, fixtures, coverage intent |
| [`docs/RISK_REGISTER.md`](docs/RISK_REGISTER.md) | known risks and mitigations |
| [`docs/ROADMAP.md`](docs/ROADMAP.md) | phase status and what remains |
| [`docs/research/`](docs/research/) | reproducible reports |
| [`packaging/README.md`](packaging/README.md) | Windows EXE, signing, runtime paths |
| [`SECURITY.md`](SECURITY.md) | supported versions and reporting |
