"""SQLite connection management, backups and retention."""

from __future__ import annotations

import shutil
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from binary_bot.core.exceptions import StorageError
from binary_bot.storage.migrations import LATEST_VERSION, apply_migrations, current_version
from binary_bot.utils.logging import get_logger

BUSY_TIMEOUT_MS = 5000


class Database:
    """Thread-affine SQLite wrapper.

    Each thread gets its own connection (SQLite connections are not shareable
    across threads by default and pretending otherwise causes subtle bugs).
    WAL mode allows one writer plus readers without blocking the GUI.
    """

    def __init__(
        self,
        path: Path,
        *,
        backup_on_startup: bool = True,
        backup_keep: int = 5,
    ) -> None:
        self.path = Path(path)
        self.backup_on_startup = backup_on_startup
        self.backup_keep = max(0, backup_keep)
        self._local = threading.local()
        self._lock = threading.Lock()
        self._initialised = False
        self._log = get_logger("storage")

    # ----------------------------------------------------------------- connect
    def _new_connection(self) -> sqlite3.Connection:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path, timeout=BUSY_TIMEOUT_MS / 1000.0, isolation_level=None)
        except sqlite3.Error as exc:
            raise StorageError(
                f"Unable to open the database at {self.path}: {exc}",
                hint="Check disk space and folder permissions",
            ) from exc
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        return connection

    def connection(self) -> sqlite3.Connection:
        connection = getattr(self._local, "connection", None)
        if connection is None:
            connection = self._new_connection()
            self._local.connection = connection
        return connection

    def connect(self) -> None:
        """Open the database, back it up if requested, and migrate."""
        with self._lock:
            if self._initialised:
                return
            if self.backup_on_startup and self.path.exists() and self.path.stat().st_size > 0:
                try:
                    self.backup()
                except StorageError as exc:  # pragma: no cover - disk issues
                    self._log.warning("Startup backup failed: %s", exc.user_message())
            connection = self.connection()
            existing = current_version(connection)
            if existing > LATEST_VERSION:
                raise StorageError(
                    f"Database schema v{existing} is newer than this build supports (v{LATEST_VERSION})",
                    hint="Upgrade the application or point storage.database_path at a matching database",
                )
            try:
                apply_migrations(connection)
            except sqlite3.Error as exc:
                raise StorageError(
                    f"Database migration failed: {exc}",
                    hint="Restore the most recent backup from the backups folder",
                ) from exc
            self._initialised = True
            self._log.info("Database ready at %s (schema v%d)", self.path, current_version(connection))

    def close(self) -> None:
        connection = getattr(self._local, "connection", None)
        if connection is not None:
            try:
                connection.close()
            finally:
                self._local.connection = None

    @property
    def schema_version(self) -> int:
        return current_version(self.connection())

    @property
    def latest_version(self) -> int:
        return LATEST_VERSION

    # ----------------------------------------------------------------- helpers
    def execute(self, sql: str, parameters: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        try:
            return self.connection().execute(sql, parameters)
        except sqlite3.Error as exc:
            raise StorageError(f"Database error: {exc}", hint=f"SQL: {sql[:120]}") from exc

    def executemany(self, sql: str, rows: list[tuple[Any, ...]]) -> None:
        try:
            connection = self.connection()
            connection.execute("BEGIN")
            connection.executemany(sql, rows)
            connection.execute("COMMIT")
        except sqlite3.Error as exc:
            with_statement = getattr(self._local, "connection", None)
            if with_statement is not None:
                with_statement.execute("ROLLBACK")
            raise StorageError(f"Database error: {exc}") from exc

    def query(self, sql: str, parameters: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        return list(self.execute(sql, parameters).fetchall())

    def query_one(self, sql: str, parameters: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        return self.execute(sql, parameters).fetchone()

    def integrity_check(self) -> bool:
        row = self.query_one("PRAGMA integrity_check")
        return bool(row and row[0] == "ok")

    # ------------------------------------------------------------------ backup
    def backup(self, target: Path | None = None) -> Path:
        """Copy the database (WAL checkpoint first) into the backup folder."""
        if target is None:
            stamp = datetime.now(tz=UTC).strftime("%Y%m%d_%H%M%S")
            target = self.path.parent.parent / "backups" / f"binary_bot_{stamp}.db"
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            source_connection = self.connection()
            source_connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            destination = sqlite3.connect(target)
            try:
                source_connection.backup(destination)
            finally:
                destination.close()
        except sqlite3.Error as exc:
            raise StorageError(f"Database backup failed: {exc}") from exc
        self._prune_backups(target.parent)
        self._log.info("Database backup written to %s", target)
        return target

    def _prune_backups(self, directory: Path) -> None:
        if self.backup_keep <= 0:
            return
        backups = sorted(directory.glob("binary_bot_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        for stale in backups[self.backup_keep :]:
            try:
                stale.unlink()
            except OSError:  # pragma: no cover - permission issue
                self._log.warning("Unable to remove old backup %s", stale)

    def restore(self, backup_path: Path) -> None:
        """Replace the live database with ``backup_path`` (app must be stopped)."""
        backup_path = Path(backup_path)
        if not backup_path.is_file():
            raise StorageError(f"Backup not found: {backup_path}")
        self.close()
        for suffix in ("-wal", "-shm"):
            sidecar = self.path.with_name(self.path.name + suffix)
            if sidecar.exists():
                sidecar.unlink()
        shutil.copy2(backup_path, self.path)
        with self._lock:
            self._initialised = False
        self.connect()

    # --------------------------------------------------------------- retention
    def prune(self, retention_days: int) -> dict[str, int]:
        """Delete rows older than ``retention_days``; returns deleted counts."""
        if retention_days <= 0:
            raise ValueError("retention_days must be positive")
        cutoff = (datetime.now(tz=UTC) - timedelta(days=retention_days)).isoformat()
        deleted: dict[str, int] = {}
        statements = {
            "signals": "DELETE FROM signals WHERE published_at_utc < ?",
            "strategy_evaluations": "DELETE FROM strategy_evaluations WHERE evaluated_at_utc < ?",
            "market_snapshots": "DELETE FROM market_snapshots WHERE captured_at_utc < ?",
            "connection_events": "DELETE FROM connection_events WHERE occurred_at_utc < ?",
            "app_events": "DELETE FROM app_events WHERE occurred_at_utc < ?",
        }
        for table, statement in statements.items():
            cursor = self.execute(statement, (cutoff,))
            deleted[table] = cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0
        self._log.info("Retention pruning removed %s", deleted)
        return deleted
