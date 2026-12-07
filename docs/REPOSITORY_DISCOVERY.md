# Phase 0 — Repository & Environment Discovery

Recorded at project start (2026-12-07) by the development agent.

## Repository

| Item | Value |
|---|---|
| Repository | `heytheresaima-tech/Production-Grade-AI-Assisted-Forex-Binary-Trading-Signal-Analyzer` |
| Default branch | `main` (at commit `57039e3`, "Initial commit") |
| Working branch for this session | `arena/890326b1-production-grade-ai-assisted-f` (must not be renamed) |
| Visibility | Public |
| Contents at start | `README.md` (one heading line) only — no code, no CI, no license |
| Issues | Enabled |
| Merge strategies allowed | merge commit, squash, rebase (all enabled) |
| Branch protection | None configured at start (no rules returned by the API) |
| Viewer permission | `ADMIN` for the authenticated GitHub account (push/maintain/admin) |
| GitHub Actions permission API | `403 Resource not accessible by integration` for the
  token scope used here — CI workflow *files* can be committed, but this agent
  cannot read/alter repository Actions settings. Actions therefore must be
  enabled/observed by the repository owner in the GitHub UI. |

## Development environment used by the agent

| Item | Value |
|---|---|
| OS | Linux x86_64 (sandbox) — **not** Windows |
| Python | 3.11.2 |
| Installed for validation | numpy 2.4.6, pandas 3.1.2, pydantic 2.14.4, PySide6 6.10.x, pytest, ruff, mypy, pyinstaller |
| MetaTrader 5 | **Not available** — `MetaTrader5` is a Windows-only package and needs a running terminal. All live-market verification is therefore BLOCKED in this environment and is delegated to the Windows CI runner / end user (documented in the final report). |
| GUI validation | PySide6 runs head-less via `QT_QPA_PLATFORM=offscreen`; real screenshots are produced for the dashboard. |

## Consequences and decisions

1. **Every MT5 interaction is behind an interface** (`MarketDataSource`). The
   MT5 implementation is exercised with a fake `MetaTrader5` module in tests;
   the real terminal path is only reachable on Windows. No live data is faked
   anywhere in the product.
2. **A deterministic `ReplayDataSource`** is provided for research and for
   demonstrable GUI behaviour. It is always labelled `REPLAY` in the UI and in
   the database; it can never be mistaken for live data.
3. **Windows packaging cannot be produced from the Linux sandbox.**
   `packaging/binary_bot.spec` + `.github/workflows/release.yml` build the EXE on
   `windows-latest`; that pipeline is the authoritative artifact producer.
4. **Branch protection cannot be configured** by this token (403 on the
   protection API). The PR workflow is defined in `docs/RELEASE_PROCESS.md` and
   recommended settings are listed there for the owner to apply.
