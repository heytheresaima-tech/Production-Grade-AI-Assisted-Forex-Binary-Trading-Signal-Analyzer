# Security Policy

## Supported versions

| Version | Supported |
|---------|-----------|
| 1.x     | Yes       |

## Reporting a vulnerability

Please **do not** open a public issue for a security problem. Report it privately
with GitHub's *Report a vulnerability* feature (Security → Advisories) or by
contacting the maintainer listed in `pyproject.toml`.

Include: affected version, platform, reproduction steps, and impact assessment.
You can expect an initial response within 5 working days.

## Security model of this application

* **Read-only market data.** The application never sends orders. It uses only
  MT5 read APIs: `initialize`, `terminal_info`, `account_info`, `symbol_info`,
  `symbol_info_tick`, `copy_rates_from_pos`, `copy_rates_range`, `shutdown`.
  No `order_send`, no trade objects, no GUI automation of any trading terminal.
* **No credentials stored.** The application does not need — and must never
  receive — a broker login, password or investor password. MT5 keeps its own
  session; this app piggybacks on the running terminal.
* **No network listener.** The desktop application opens no inbound socket.
  It talks to the local MT5 terminal via the `MetaTrader5` python package IPC.
* **No remote code execution surface.** No plugin loading from the network, no
  `eval`, no downloads at runtime.
* **Local data only.** SQLite database and logs live under
  `%LOCALAPPDATA%\BinaryBot`. Logs are filtered for secrets by a redaction
  filter (`binary_bot/utils/logging.py`).
* **Supply chain.** Dependencies are pinned in `requirements.lock`; CI runs
  `pip-audit` and secret scanning.

## Hardening checklist for developers

1. Never commit `.env`, tokens, broker credentials or personal MT5 data.
2. Never add an order-execution API call. CI fails the build if
   `order_send` / `order_check` appear in `src/` (see `scripts/validate_release.py`).
3. Treat all external strings (symbol names, broker names, file paths) as
   untrusted input and validate before use.
