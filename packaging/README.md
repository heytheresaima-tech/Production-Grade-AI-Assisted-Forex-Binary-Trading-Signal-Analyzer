# Packaging

The desktop application is shipped as a PyInstaller **one-directory** bundle.

## Windows (the supported target)

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
dist\BinaryBot\BinaryBot.exe
```

The script creates `.venv-build`, installs the project with the `mt5` extra,
runs the test suite and then invokes PyInstaller with
[`binary_bot.spec`](binary_bot.spec). Output: `dist\BinaryBot\BinaryBot.exe`.

### Why one-directory instead of one-file

| | one-directory | one-file |
| --- | --- | --- |
| Cold start | ~1 s | 3–8 s (unpacks Qt to `%TEMP%` every launch) |
| Antivirus | one signed folder | self-extracting stub, frequently quarantined |
| Support | `config/default_config.toml` is inspectable | hidden inside the archive |

Signal analysis runs on a one-minute schedule; a slow first launch is a
support problem, not a feature, so the bundle is one-directory.

### Signing

The produced executable is **unsigned**. Windows SmartScreen will show an
"unknown publisher" warning on first launch. Sign `BinaryBot.exe` (and the
`_internal` DLLs, or the installer wrapping them) with your organisation's
code-signing certificate before distributing it. Nothing in this repository
includes a certificate or a private key.

### MetaTrader 5 is optional

`MetaTrader5` is imported lazily. A bundle built on a machine without the
terminal starts normally and reports `MT5 package: not installed` on the
Diagnostics page. Install it with `pip install ".[mt5]"` in the build
environment to ship a build that can connect.

## Linux / macOS (development builds only)

```bash
./packaging/build_unix.sh            # output: packaging/dist/BinaryBot/BinaryBot
```

PyInstaller cannot cross-compile: a Linux build is a Linux binary, not a
Windows `.exe`. On Debian/Ubuntu the build additionally needs the shared
Python library (`apt install libpython3.12`) or it stops with
`Python shared library ('libpython3.x.so.1.0') was not found`.

## Runtime files

* Read-only: bundled `config/default_config.toml` and `assets/icons/app.ico`
  (loaded through `binary_bot.utils.paths.resource_root`, which understands
  `sys._MEIPASS`).
* Mutable: `%LOCALAPPDATA%\BinaryBot\{binary_bot.db, logs\, exports\, backups\}`.
  Override the location with `BINARY_BOT_HOME` (used by the test suite and by
  the screenshot tooling).

## Verifying a build

```powershell
dist\BinaryBot\BinaryBot.exe --version
dist\BinaryBot\BinaryBot.exe --data-mode replay `
  --replay-dataset C:\path\to\dataset `
  --diagnostics C:\Temp\bundle.zip
```

`--diagnostics` writes the support bundle and exits, which is the quickest
smoke test of a packaged build.
