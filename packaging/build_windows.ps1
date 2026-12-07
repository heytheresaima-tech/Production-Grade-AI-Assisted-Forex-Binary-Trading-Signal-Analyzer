# Builds the Windows desktop bundle. Run from anywhere:
#   powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
#
# Requires Python 3.11+ on PATH. The MetaTrader 5 package is optional: install
# it only if this build is meant to trade against a local terminal.

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

Write-Host "==> Creating build virtual environment (.venv-build)"
if (-not (Test-Path ".venv-build")) {
    python -m venv .venv-build
}
$python = Join-Path $root ".venv-build\Scripts\python.exe"

& $python -m pip install --upgrade pip
& $python -m pip install -e ".[mt5]" pyinstaller

Write-Host "==> Running the test suite before packaging"
& $python -m pytest -q

Write-Host "==> Building dist/BinaryBot/BinaryBot.exe"
& $python -m PyInstaller --noconfirm --clean packaging\binary_bot.spec

Write-Host ""
Write-Host "Done. Launch with:"
Write-Host "  dist\BinaryBot\BinaryBot.exe"
Write-Host ""
Write-Host "The executable is unsigned. Windows SmartScreen will warn on first"
Write-Host "run; sign it with your organisation's code-signing certificate before"
Write-Host "distributing it to other people."
