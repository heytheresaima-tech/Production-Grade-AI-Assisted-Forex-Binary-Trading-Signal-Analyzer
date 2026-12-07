# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for the Windows desktop build.

Build from the repository root:

    python -m PyInstaller --noconfirm --clean packaging/binary_bot.spec

The result is a one-directory bundle in ``dist/BinaryBot/`` with
``BinaryBot.exe`` as the entry point. A one-directory build is deliberate:
Qt starts faster, antivirus heuristics are calmer, and the bundled
``config/default_config.toml`` stays inspectable.

Notes
-----
* ``MetaTrader5`` is **not** a hard dependency. The application imports it
  lazily, so a build produced on a machine without the terminal still runs and
  explains the missing package on the Diagnostics page.
* All mutable state (database, logs, exports) is written to the per-user data
  directory (``%LOCALAPPDATA%\\BinaryBot``), never next to the executable.
"""

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent  # noqa: F821 - injected by PyInstaller
SRC = ROOT / "src"

datas = [
    (str(ROOT / "config" / "default_config.toml"), "config"),
    (str(ROOT / "assets" / "icons" / "app.ico"), "assets/icons"),
]
icon_path = ROOT / "assets" / "icons" / "app.ico"

a = Analysis(  # noqa: F821
    [str(SRC / "binary_bot" / "main.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="BinaryBot",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(icon_path) if icon_path.exists() else None,
)

coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="BinaryBot",
)
