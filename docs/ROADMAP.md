# Development roadmap

Status is evidence-based: a phase is complete only when implementation, tests
and documentation exist in this repository. Where a claim cannot be verified in
this environment it is marked as such instead of being ticked.

Last updated: 2026-12-07.

| Phase | Scope | Exit criteria | Status |
|---|---|---|---|
| 0 | Discovery, SRS, architecture, roadmap, risk register | planning committed | ✅ Complete |
| 1 | Package skeleton, config, logging, storage, CI, foundation tests | clean install, tests green | ✅ Complete |
| 2 | MT5 integration (discovery, lifecycle, symbols, ticks, history, validation, reconnection) | read-only adapter covered by fakes; live terminal verified on Windows | ⚠️ Code + fake-module tests complete; **live verification requires a Windows terminal and was not possible here** |
| 3 | Time and candle synchronisation, five-pair concurrent monitoring | boundary/drift tests green | ✅ Complete |
| 4 | Five strategy engines with specifications and unit tests | each documented with activation status | ✅ Complete (`statistical` research-only) |
| 5 | Signal pipeline (validation, consensus, conflict, dedup, publication) | end-to-end replay test green | ✅ Complete |
| 6 | Research: backtester, walk-forward, calibration, reporting, CLI | reproducible reports; no unverified claims | ✅ Complete |
| 7 | Desktop GUI (dashboard, signals, strategies, performance, diagnostics, settings, logs) | functional, screenshot-verified | ✅ Complete (screenshots in `docs/screenshots/`) |
| 8 | Integration and stabilisation (lifecycle, recovery, resource management) | integration tests green | ✅ Complete |
| 9 | Windows packaging (PyInstaller spec, build script, docs) | EXE built and smoke-tested on Windows | ⚠️ Spec + scripts committed; **no Windows runner available here, so the artifact is unverified** |
| 10 | Release automation (versioning, notes, checksums, provenance) | GitHub Release with artifacts | ⛔ Not started |

## Known gaps (not hidden)

1. **Live MT5 verification.** The adapter is exercised against a fake module;
   a real terminal on Windows still has to confirm symbol suffixes, history
   availability, `copy_ticks_range` latency and reconnect behaviour. The
   Diagnostics page is built to make that verification quick.
2. **Packaged executable.** `packaging/binary_bot.spec` and both build scripts
   are reviewed but were not executed: this environment lacks a Windows host
   and even the Linux host lacks the shared `libpython` PyInstaller needs.
   `packaging/README.md` documents the exact command and smoke test.
3. **Soak testing.** No 24/7 run has been performed; memory growth, log
   rotation across days and SQLite growth under retention are reasoned about
   but not measured.
4. **Statistical engine.** Implemented and disabled; its acceptance gate is
   documented in [`STRATEGIES.md`](STRATEGIES.md) and is not met.
5. **No demonstrated edge.** The synthetic backtest finishes below break-even;
   the application reports that verdict rather than hiding it.

## Milestone detail

### M1 — Research baseline (phases 4/6)

* Strategy specifications in [`STRATEGIES.md`](STRATEGIES.md).
* Backtest, walk-forward, sensitivity and calibration share the live decision
  code; reports are reproducible from a dataset hash.
* The acceptance gate is applied mechanically: a run below break-even is
  reported as `NOT ACCEPTED`.

### M2 — Operational readiness (phases 5/7/8)

* Every suppression has a reason code, a metric and a UI surface.
* Diagnostics answers: why no signal, why disconnected, why stale, why paused.
* Replay exercises the same timing path with a real latency budget.

### M3 — Distribution (phase 9/10)

* Windows bundle: spec + PowerShell build script + smoke test documented.
* Remaining: execute the build on Windows, sign the binary, publish checksums
  and release notes. None of that can be completed from this repository alone.
