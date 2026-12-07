# Risk Register

Severity = impact × likelihood. Owner: development agent unless stated.

| ID | Risk | Sev | Mitigation | Residual |
|---|---|---|---|---|
| R-01 | User treats signals as guaranteed profit and loses money | High | README/UI risk disclosure, no win-rate promises, strength score ≠ probability, explicit "signal only, manual execution" | Accepted (documented) |
| R-02 | Look-ahead bias inflates backtest results | High | Strategies are pure functions over a snapshot ending at decision time; dedicated no-look-ahead tests; live/backtest share code | Low |
| R-03 | Broker symbol suffix differences break data collection | Med | Runtime symbol discovery with suffix probing + explicit config mapping + clear diagnostics | Low |
| R-04 | MT5 server clock ≠ UTC ≠ Windows clock | High | All storage in UTC; broker timestamps used for boundaries; drift monitor with suppression threshold | Low |
| R-05 | Publication latency makes a 1-min signal useless | Med | Pre-computation before the boundary; latency measured and stored; late signals suppressed, never back-dated | Medium |
| R-06 | Signal flood / duplicates on reconnect | Med | Boundary-idempotent dedup + DB UNIQUE(pair, candle) + cooldown | Low |
| R-07 | MT5 API unavailable in CI / Linux | Med | `MarketDataSource` protocol, fake module tests, replay source for research; live checks marked blocked | Accepted |
| R-08 | Windows EXE packaging breakage (missing Qt plugins, DLLs) | High | `packaging/binary_bot.spec` with explicit hidden imports/plugin collection; `validate_release.py` smoke-launch on Windows runner | Medium until runner evidence |
| R-09 | Dependency supply-chain compromise | Med | Pinned lock file, `pip-audit`, secret scanning, no post-install hooks | Low |
| R-10 | Statistical strategy overfits (multiple testing) | High | Strategy disabled by default; pre-registered acceptance gate; walk-forward + bootstrap; documented failure | Low |
| R-11 | Over-claimed "AI" in marketing | Med | README states the exact methods used; no black-box claims; ML only with documented validation | Low |
| R-12 | GUI freeze during MT5 stalls | Med | No MT5 call on the Qt thread; bounded queues; watchdog + stale badges | Low |
| R-13 | Data loss on crash | Low | WAL, transactional writes, startup backup, migration guards | Low |
| R-14 | Binary platform price ≠ MT5 price | High | Reference feed disclosed; entry price recorded from MT5; no external execution claims; optional manual outcome entry kept separate from MT5 statistics | Accepted (inherent) |
| R-15 | Branch protection / Actions permissions unavailable to the agent | Low | Documented in `REPOSITORY_DISCOVERY.md`; owner applies settings; PR opened for review | Accepted |
| R-16 | Long-run DB growth (snapshots/evaluations) | Low | Retention policy + `prune()` + indexes | Low |
| R-17 | Time zone/DST confusion in the UI | Med | Store UTC, render local with explicit label; tests around DST | Low |
| R-18 | Windows Defender SmartScreen warning (unsigned EXE) | Med | Documented as unsigned; checksums published; signing certificate is a release-owner action | Accepted |
