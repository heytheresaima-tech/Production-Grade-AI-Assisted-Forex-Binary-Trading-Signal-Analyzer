# Testing Strategy

## Principles

1. **Determinism.** All market data in tests is generated from seeded, explicit
   fixtures. No network, no wall-clock dependence (`Clock` is injectable).
2. **Same code path.** Strategy and pipeline tests use the production types;
   the backtester test asserts the backtester and the live pipeline produce the
   same decision for the same snapshot.
3. **Bias tests are first-class.** Dedicated tests assert that evaluating bar
   `i` never reads bar `i+1` (future-leak detection by mutating the future and
   expecting no change in the decision).
4. **Honest skips.** Tests requiring Windows + MT5 use the `windows` marker and
   skip with a reason elsewhere; the reason is surfaced in CI output.

## Layers

| Layer | Location | What it covers |
|---|---|---|
| Unit | `tests/unit` | indicators vs hand-computed references, candle builder, validator, clock/timezones, config precedence, storage/migrations, dedup, conflict resolver, latency math, redaction |
| Strategies | `tests/strategies` | each engine: normal case, abstain case, invalidating case, no-look-ahead, determinism, parameter sanity |
| Research | `tests/research` | backtester metrics, payout break-even, Wilson interval, walk-forward split integrity, calibration bins, report rendering |
| Integration | `tests/integration` | fake-MT5 connector lifecycle, feed→analysis→pipeline→DB end-to-end, reconnection, DB recovery, application start/stop |
| GUI | `tests/gui` | offscreen Qt: window construction, all pages, resize matrix, filters/search/export, theme load, graceful close |
| Static | CI | Ruff, mypy, architecture rules, security AST scan |

## Edge-case matrix (mandatory)

| # | Scenario | Test |
|---|---|---|
| 1 | MT5 not installed | `test_connector_reports_not_installed` |
| 2 | Installed but not running | `test_connector_reports_not_running` |
| 3 | Terminal disconnected | `test_connector_reports_disconnected` |
| 4 | One symbol missing | `test_symbol_mapper_partial_resolution` |
| 5 | No recent ticks | `test_data_validator_stale_tick` |
| 6 | Insufficient history | `test_gate_insufficient_history` |
| 7 | Late tick | `test_late_tick_rejected_and_counted` |
| 8 | Opposite strategy signals | `test_conflict_resolver_suppresses` |
| 9 | All strategies trigger | `test_all_agree_publishes` |
| 10 | Duplicate candle events | `test_deduplicator_idempotent`, DB unique test |
| 11 | Windows clock change | `test_clock_jump_detected` |
| 12 | Restart after crash | `test_db_recovers_from_partial_transaction` |
| 13 | Database failure | `test_repository_error_surfaces_storage_error` |
| 14 | Worker crash | `test_worker_exception_isolated` |
| 15 | Boundary during analysis | `test_boundary_waits_for_prepared_candidate` |

## Coverage policy

`pytest --cov=binary_bot` runs in CI; GUI painting code and `main()` bootstrap
are excluded by explicit `pragma: no cover`. Target ≥ 85 % of non-GUI core.
Coverage is measured, never assumed, and the CI job fails below 80 %.

## Manual / platform validation

Windows-only checks (real MT5, real broker session, clean-VM EXE launch,
DPI scaling 125/150 %) are scripted in `scripts/validate_release.py` and
recorded in `docs/RELEASE_ACCEPTANCE.md`; they are never reported as passed
without evidence.
