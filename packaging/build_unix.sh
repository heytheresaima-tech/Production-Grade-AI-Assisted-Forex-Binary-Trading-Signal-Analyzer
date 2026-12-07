#!/usr/bin/env bash
# Builds the desktop bundle for the *host* platform (Linux/macOS).
# PyInstaller cannot cross-compile: Windows executables must be built on
# Windows (see packaging/build_windows.ps1).
#
#   ./packaging/build_unix.sh [dist-dir]
#
# The default output is packaging/dist/, which is git-ignored.

set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"

dist="${1:-packaging/dist}"

python_bin="${PYTHON:-python3}"
if [[ -x ".venv/bin/python" ]]; then
  python_bin=".venv/bin/python"
fi

"$python_bin" -m pip install -e ".[dev]" >/dev/null
"$python_bin" -m pytest -q

"$python_bin" -m PyInstaller \
  --noconfirm --clean \
  --distpath "$dist" \
  --workpath packaging/build \
  packaging/binary_bot.spec

echo
echo "Built: $dist/BinaryBot/BinaryBot"
