"""Versioned schema migrations.

Migrations are applied in order inside a transaction and recorded in
``schema_migrations``. Adding a migration means appending to :data:`MIGRATIONS`
and never editing an applied one.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    statements: tuple[str, ...]


MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=1,
        name="initial_schema",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS signals (
                id                   TEXT PRIMARY KEY,
                symbol               TEXT NOT NULL,
                direction            TEXT NOT NULL CHECK (direction IN ('CALL','PUT')),
                candle_open_utc      TEXT NOT NULL,
                entry_price          REAL NOT NULL,
                entry_time_utc       TEXT NOT NULL,
                expiry_time_utc      TEXT NOT NULL,
                boundary_utc         TEXT NOT NULL,
                observed_at_utc      TEXT NOT NULL,
                published_at_utc     TEXT NOT NULL,
                publication_latency_s REAL NOT NULL,
                trigger_strategy     TEXT NOT NULL,
                supporting_strategies TEXT NOT NULL DEFAULT '[]',
                strength             REAL NOT NULL,
                consensus_score      REAL NOT NULL,
                conflict_ratio       REAL NOT NULL,
                regime               TEXT NOT NULL,
                data_quality         TEXT NOT NULL,
                explanation          TEXT NOT NULL,
                data_mode            TEXT NOT NULL DEFAULT 'mt5',
                status               TEXT NOT NULL DEFAULT 'published',
                suppression_reason   TEXT,
                suppression_detail   TEXT,
                broker_symbol        TEXT,
                spread_points        REAL,
                created_at_utc       TEXT NOT NULL
            )
            """,
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_signals_symbol_candle ON signals(symbol, candle_open_utc)",
            "CREATE INDEX IF NOT EXISTS ix_signals_published_at ON signals(published_at_utc DESC)",
            "CREATE INDEX IF NOT EXISTS ix_signals_symbol_published ON signals(symbol, published_at_utc DESC)",
            "CREATE INDEX IF NOT EXISTS ix_signals_direction ON signals(direction)",
            """
            CREATE TABLE IF NOT EXISTS signal_evidence (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                signal_id    TEXT NOT NULL REFERENCES signals(id) ON DELETE CASCADE,
                strategy     TEXT NOT NULL,
                direction    TEXT NOT NULL,
                strength     REAL NOT NULL,
                regime       TEXT,
                details_json TEXT NOT NULL DEFAULT '{}'
            )
            """,
            "CREATE INDEX IF NOT EXISTS ix_evidence_signal ON signal_evidence(signal_id)",
            """
            CREATE TABLE IF NOT EXISTS strategy_evaluations (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol        TEXT NOT NULL,
                bar_time_utc  TEXT NOT NULL,
                evaluated_at_utc TEXT NOT NULL,
                strategy      TEXT NOT NULL,
                direction     TEXT NOT NULL,
                strength      REAL NOT NULL,
                regime        TEXT,
                abstain_reason TEXT,
                details_json  TEXT NOT NULL DEFAULT '{}'
            )
            """,
            "CREATE INDEX IF NOT EXISTS ix_eval_symbol_time ON strategy_evaluations(symbol, bar_time_utc DESC)",
            "CREATE INDEX IF NOT EXISTS ix_eval_strategy ON strategy_evaluations(strategy)",
            """
            CREATE TABLE IF NOT EXISTS market_snapshots (
                symbol         TEXT NOT NULL,
                candle_open_utc TEXT NOT NULL,
                captured_at_utc TEXT NOT NULL,
                close          REAL NOT NULL,
                regime         TEXT,
                atr            REAL,
                adx            REAL,
                rsi            REAL,
                spread_points  REAL,
                data_quality   TEXT,
                PRIMARY KEY (symbol, candle_open_utc)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS connection_events (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                occurred_at_utc TEXT NOT NULL,
                kind           TEXT NOT NULL,
                state          TEXT,
                detail         TEXT
            )
            """,
            "CREATE INDEX IF NOT EXISTS ix_conn_events_time ON connection_events(occurred_at_utc DESC)",
            """
            CREATE TABLE IF NOT EXISTS app_events (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                occurred_at_utc TEXT NOT NULL,
                category       TEXT NOT NULL,
                level          TEXT NOT NULL,
                message        TEXT NOT NULL,
                payload_json   TEXT
            )
            """,
            "CREATE INDEX IF NOT EXISTS ix_app_events_time ON app_events(occurred_at_utc DESC)",
            """
            CREATE TABLE IF NOT EXISTS performance_snapshots (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                computed_at_utc TEXT NOT NULL,
                scope          TEXT NOT NULL,
                metrics_json   TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS research_runs (
                id             TEXT PRIMARY KEY,
                created_at_utc TEXT NOT NULL,
                kind           TEXT NOT NULL,
                dataset_hash   TEXT,
                parameters_json TEXT NOT NULL DEFAULT '{}',
                metrics_json   TEXT NOT NULL DEFAULT '{}',
                notes          TEXT
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS settings_overrides (
                key            TEXT PRIMARY KEY,
                value_json     TEXT NOT NULL,
                updated_at_utc TEXT NOT NULL
            )
            """,
        ),
    ),
    Migration(
        version=2,
        name="signal_outcomes",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS signal_outcomes (
                signal_id       TEXT PRIMARY KEY REFERENCES signals(id) ON DELETE CASCADE,
                evaluated_at_utc TEXT NOT NULL,
                outcome         TEXT NOT NULL CHECK (outcome IN ('win','loss','tie','unresolved')),
                exit_price      REAL,
                price_move      REAL,
                source          TEXT NOT NULL DEFAULT 'mt5',
                notes           TEXT
            )
            """,
            "CREATE INDEX IF NOT EXISTS ix_outcome_result ON signal_outcomes(outcome)",
        ),
    ),
)

LATEST_VERSION = max(migration.version for migration in MIGRATIONS)


def apply_migrations(
    connection: sqlite3.Connection, migrations: Iterable[Migration] = MIGRATIONS
) -> list[int]:
    """Apply pending migrations; returns the versions applied."""
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version    INTEGER PRIMARY KEY,
            name       TEXT NOT NULL,
            applied_at_utc TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    applied = {int(row[0]) for row in connection.execute("SELECT version FROM schema_migrations").fetchall()}
    newly_applied: list[int] = []
    for migration in sorted(migrations, key=lambda item: item.version):
        if migration.version in applied:
            continue
        try:
            connection.execute("BEGIN")
            for statement in migration.statements:
                connection.execute(statement)
            connection.execute(
                "INSERT INTO schema_migrations (version, name) VALUES (?, ?)",
                (migration.version, migration.name),
            )
            connection.execute("COMMIT")
        except sqlite3.Error:
            connection.execute("ROLLBACK")
            raise
        newly_applied.append(migration.version)
    return newly_applied


def current_version(connection: sqlite3.Connection) -> int:
    try:
        row = connection.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
    except sqlite3.Error:
        return 0
    return int(row[0]) if row and row[0] is not None else 0
