"""Filesystem locations.

Application data never lives next to the executable (Program Files is not
writable for normal users on Windows). Everything mutable goes to a per-user
data directory; only read-only bundled resources are loaded from the install
location.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from binary_bot import APP_NAME, ORGANISATION

_ENV_DATA_DIR = "BINARY_BOT_HOME"


def _platform_data_root() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return Path(base) / ORGANISATION
        return Path.home() / "AppData" / "Local" / ORGANISATION
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / ORGANISATION
    base = os.environ.get("XDG_DATA_HOME")
    if base:
        return Path(base) / ORGANISATION
    return Path.home() / ".local" / "share" / ORGANISATION


def resource_root() -> Path:
    """Directory containing read-only bundled resources.

    Under PyInstaller ``sys._MEIPASS`` points at the unpacked bundle.
    """
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        return Path(bundle)
    # src/binary_bot/utils/paths.py -> repository root
    return Path(__file__).resolve().parents[3]


@dataclass(frozen=True, slots=True)
class AppPaths:
    """Resolved application directories and files."""

    data_dir: Path
    log_dir: Path
    database_path: Path
    config_path: Path
    backup_dir: Path
    export_dir: Path

    @classmethod
    def resolve(
        cls,
        *,
        data_dir: Path | None = None,
        database_path: Path | None = None,
        config_path: Path | None = None,
    ) -> AppPaths:
        env_override = os.environ.get(_ENV_DATA_DIR)
        root = (
            Path(data_dir)
            if data_dir is not None
            else (Path(env_override) if env_override else _platform_data_root())
        )
        root = Path(root)
        log_dir = root / "logs"
        backup_dir = root / "backups"
        export_dir = root / "exports"
        db = Path(database_path) if database_path else root / "data" / "binary_bot.db"
        cfg = Path(config_path) if config_path else root / "config.toml"
        return cls(
            data_dir=root,
            log_dir=log_dir,
            database_path=db,
            config_path=cfg,
            backup_dir=backup_dir,
            export_dir=export_dir,
        )

    def ensure_directories(self) -> None:
        for directory in (
            self.data_dir,
            self.log_dir,
            self.database_path.parent,
            self.backup_dir,
            self.export_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)

    @property
    def app_name(self) -> str:
        return APP_NAME
