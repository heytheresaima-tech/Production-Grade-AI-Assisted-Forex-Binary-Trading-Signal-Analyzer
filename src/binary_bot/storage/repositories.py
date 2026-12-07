"""Typed repositories over the SQLite schema.

Repositories contain SQL and row mapping only — no business rules. They raise
:class:`~binary_bot.core.exceptions.StorageError` on database failures.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from binary_bot.core.exceptions import StorageError
from binary_bot.signals.models import Signal, SignalStatus
from binary_bot.storage.database import Database
from binary_bot.strategies.types import Direction, MarketRegime, StrategyEvaluation
from binary_bot.utils.timeutil import ensure_utc, utc_now


@dataclass(frozen=True, slots=True)
class SignalFilter:
    """Query filter for the signal history view."""

    symbols: tuple[str, ...] = ()
    directions: tuple[str, ...] = ()
    strategies: tuple[str, ...] = ()
    data_modes: tuple[str, ...] = ()
    start_utc: datetime | None = None
    end_utc: datetime | None = None
    search: str = ""
    limit: int = 200
    offset: int = 0
    order: str = "published_at_utc DESC"

    def to_sql(self) -> tuple[str, list[Any]]:
        clauses: list[str] = ["status = 'published'"]
        parameters: list[Any] = []
        if self.symbols:
            clauses.append(f"symbol IN ({','.join('?' for _ in self.symbols)})")
            parameters.extend(self.symbols)
        if self.directions:
            clauses.append(f"direction IN ({','.join('?' for _ in self.directions)})")
            parameters.extend(self.directions)
        if self.data_modes:
            clauses.append(f"data_mode IN ({','.join('?' for _ in self.data_modes)})")
            parameters.extend(self.data_modes)
        if self.strategies:
            placeholders = ",".join("?" for _ in self.strategies)
            clauses.append(
                "(trigger_strategy IN (" + placeholders + ") OR EXISTS ("
                "SELECT 1 FROM signal_evidence e WHERE e.signal_id = signals.id "
                "AND e.strategy IN (" + placeholders + ")))"
            )
            parameters.extend(self.strategies)
            parameters.extend(self.strategies)
        if self.start_utc is not None:
            clauses.append("published_at_utc >= ?")
            parameters.append(ensure_utc(self.start_utc).isoformat())
        if self.end_utc is not None:
            clauses.append("published_at_utc <= ?")
            parameters.append(ensure_utc(self.end_utc).isoformat())
        if self.search:
            clauses.append("(symbol LIKE ? OR explanation LIKE ? OR trigger_strategy LIKE ?)")
            needle = f"%{self.search}%"
            parameters.extend([needle, needle, needle])
        limit = max(1, min(self.limit, 5000))
        offset = max(0, self.offset)
        order = self.order if self.order in _SIGNAL_ORDER_COLUMNS else "published_at_utc DESC"
        sql = f"SELECT * FROM signals WHERE {' AND '.join(clauses)} ORDER BY {order} LIMIT {limit} OFFSET {offset}"
        return sql, parameters


_SIGNAL_ORDER_COLUMNS = {
    "published_at_utc DESC",
    "published_at_utc ASC",
    "symbol ASC",
    "strength DESC",
    "publication_latency_s DESC",
}


@dataclass
class SignalRepository:
    """CRUD + analytics queries for signals."""

    db: Database
    _log_name: str = field(default="storage", repr=False)

    def __post_init__(self) -> None:
        pass

    # ------------------------------------------------------------------- write
    def insert_signal(self, signal: Signal) -> bool:
        """Insert a signal and its evidence; False when (symbol, candle) exists."""
        row = signal.to_row()
        columns = ", ".join(row)
        placeholders = ", ".join("?" for _ in row)
        connection = self.db.connection()
        try:
            connection.execute("BEGIN")
            try:
                connection.execute(
                    f"INSERT INTO signals ({columns}) VALUES ({placeholders})",
                    tuple(row.values()),
                )
            except sqlite3.IntegrityError:
                connection.execute("ROLLBACK")
                return False
            self._insert_evidence(signal)
            connection.execute("COMMIT")
        except sqlite3.Error as exc:
            connection.execute("ROLLBACK")
            raise StorageError(f"Unable to store signal: {exc}") from exc
        return True

    def _insert_evidence(self, signal: Signal) -> None:
        connection = self.db.connection()
        for evaluation in signal.evidence:
            connection.execute(
                """
                INSERT INTO signal_evidence (signal_id, strategy, direction, strength, regime, details_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    signal.id,
                    evaluation.strategy_id,
                    evaluation.direction.value,
                    evaluation.strength,
                    evaluation.regime.value if evaluation.regime else signal.regime,
                    json.dumps(evaluation.to_dict()),
                ),
            )

    def signal_exists(self, symbol: str, candle_open_utc: datetime) -> bool:
        row = self.db.query_one(
            "SELECT 1 FROM signals WHERE symbol = ? AND candle_open_utc = ? LIMIT 1",
            (symbol, ensure_utc(candle_open_utc).isoformat()),
        )
        return row is not None

    # -------------------------------------------------------------------- read
    def get(self, signal_id: str) -> Signal | None:
        row = self.db.query_one("SELECT * FROM signals WHERE id = ?", (signal_id,))
        if row is None:
            return None
        signal = self._row_to_signal(row)
        evidence = self._evaluations_for(signal.id)
        if evidence:
            object.__setattr__(signal, "evidence", tuple(evidence))
        return signal

    def _evaluations_for(self, signal_id: str) -> list[StrategyEvaluation]:
        """Rebuild strategy evaluations persisted alongside a signal."""
        rows = self.db.query(
            "SELECT strategy, details_json FROM signal_evidence WHERE signal_id = ? ORDER BY strength DESC",
            (signal_id,),
        )
        evaluations: list[StrategyEvaluation] = []
        for row in rows:
            try:
                details = json.loads(row["details_json"])
            except json.JSONDecodeError:
                continue
            try:
                evaluations.append(
                    StrategyEvaluation(
                        strategy_id=str(details.get("strategy", row["strategy"])),
                        symbol=str(details["symbol"]),
                        direction=Direction(str(details["direction"])),
                        strength=float(details["strength"]),
                        reasons=tuple(details.get("reasons", ())),
                        invalidators=tuple(details.get("invalidators", ())),
                        conditions=dict(details.get("conditions", {})),
                        evaluated_at=datetime.fromisoformat(details["evaluated_at_utc"]),
                        bar_time_utc=datetime.fromisoformat(details["bar_time_utc"]),
                        abstain_reason=details.get("abstain_reason"),
                        regime=(MarketRegime(details["regime"]) if details.get("regime") else None),
                    )
                )
            except (KeyError, ValueError):
                continue
        return evaluations

    def list(self, filters: SignalFilter | None = None) -> list[Signal]:
        query = filters or SignalFilter()
        sql, parameters = query.to_sql()
        rows = self.db.query(sql, tuple(parameters))
        return [self._row_to_signal(row) for row in rows]

    def recent(self, limit: int = 50) -> list[Signal]:
        return self.list(SignalFilter(limit=limit))

    def count(self, filters: SignalFilter | None = None) -> int:
        query = filters or SignalFilter()
        sql, parameters = query.to_sql()
        base = sql.split(" ORDER BY ")[0]
        row = self.db.query_one(f"SELECT COUNT(*) AS n FROM ({base})", tuple(parameters))
        return int(row["n"]) if row else 0

    def count_recorded_since(self, start_utc: datetime, *, data_mode: str | None = None) -> int:
        """Count signals *recorded* since a wall-clock instant (session scope).

        ``published_at_utc`` carries data time, which in replay is historical;
        the row's own ``created_at_utc`` is what identifies "this session".
        """
        clauses = ["status = 'published'", "created_at_utc >= ?"]
        parameters: list[Any] = [ensure_utc(start_utc).isoformat()]
        if data_mode:
            clauses.append("data_mode = ?")
            parameters.append(data_mode)
        row = self.db.query_one(
            "SELECT COUNT(*) AS n FROM signals WHERE " + " AND ".join(clauses), tuple(parameters)
        )
        return int(row["n"]) if row else 0

    def evidence_for(self, signal_id: str) -> list[dict[str, Any]]:
        rows = self.db.query(
            "SELECT strategy, direction, strength, details_json FROM signal_evidence WHERE signal_id = ?",
            (signal_id,),
        )
        evidence: list[dict[str, Any]] = []
        for row in rows:
            try:
                details = json.loads(row["details_json"])
            except json.JSONDecodeError:
                details = {}
            evidence.append(
                {
                    "strategy": row["strategy"],
                    "direction": row["direction"],
                    "strength": row["strength"],
                    "details": details,
                }
            )
        return evidence

    def latest_per_symbol(self, data_mode: str = "mt5") -> dict[str, Signal]:
        rows = self.db.query(
            """
            SELECT s.* FROM signals s
            JOIN (SELECT symbol, MAX(published_at_utc) AS max_pub FROM signals
                  WHERE status = 'published' AND data_mode = ? GROUP BY symbol) latest
              ON s.symbol = latest.symbol AND s.published_at_utc = latest.max_pub
            """,
            (data_mode,),
        )
        return {row["symbol"]: self._row_to_signal(row) for row in rows}

    def latest_candle_epoch(self, symbol: str) -> int | None:
        row = self.db.query_one(
            "SELECT candle_open_utc FROM signals WHERE symbol = ? ORDER BY candle_open_utc DESC LIMIT 1",
            (symbol,),
        )
        if row is None:
            return None
        try:
            return int(datetime.fromisoformat(row["candle_open_utc"]).timestamp())
        except (ValueError, TypeError):
            return None

    # ----------------------------------------------------------------- outcomes
    def record_outcome(
        self,
        signal_id: str,
        *,
        outcome: str,
        exit_price: float | None = None,
        price_move: float | None = None,
        source: str = "mt5",
        notes: str | None = None,
    ) -> None:
        if outcome not in ("win", "loss", "tie", "unresolved"):
            raise ValueError(f"invalid outcome {outcome!r}")
        self.db.execute(
            """
            INSERT INTO signal_outcomes (signal_id, evaluated_at_utc, outcome, exit_price, price_move, source, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(signal_id) DO UPDATE SET
                evaluated_at_utc=excluded.evaluated_at_utc,
                outcome=excluded.outcome,
                exit_price=excluded.exit_price,
                price_move=excluded.price_move,
                source=excluded.source,
                notes=excluded.notes
            """,
            (
                signal_id,
                utc_now().isoformat(),
                outcome,
                exit_price,
                price_move,
                source,
                notes,
            ),
        )

    def unresolved(self, *, limit: int = 500) -> list[Signal]:
        rows = self.db.query(
            """
            SELECT s.* FROM signals s
            LEFT JOIN signal_outcomes o ON o.signal_id = s.id
            WHERE o.signal_id IS NULL AND s.status = 'published'
            ORDER BY s.candle_open_utc ASC LIMIT ?
            """,
            (max(1, limit),),
        )
        return [self._row_to_signal(row) for row in rows]

    def outcome_summary(self, *, data_mode: str = "mt5") -> dict[str, int]:
        rows = self.db.query(
            """
            SELECT COALESCE(o.outcome, 'unresolved') AS outcome, COUNT(*) AS n
            FROM signals s LEFT JOIN signal_outcomes o ON o.signal_id = s.id
            WHERE s.status = 'published' AND s.data_mode = ?
            GROUP BY COALESCE(o.outcome, 'unresolved')
            """,
            (data_mode,),
        )
        summary = {"win": 0, "loss": 0, "tie": 0, "unresolved": 0}
        for row in rows:
            summary[str(row["outcome"])] = int(row["n"])
        return summary

    # ---------------------------------------------------------------- analytics
    def resolved_with_metadata(self, *, data_mode: str = "mt5") -> list[dict[str, Any]]:
        rows = self.db.query(
            """
            SELECT s.symbol, s.direction, s.regime, s.trigger_strategy, s.strength,
                   s.published_at_utc, s.consensus_score,
                   o.outcome
            FROM signals s JOIN signal_outcomes o ON o.signal_id = s.id
            WHERE s.status = 'published' AND s.data_mode = ? AND o.outcome IN ('win','loss','tie')
            ORDER BY s.published_at_utc ASC
            """,
            (data_mode,),
        )
        return [dict(row) for row in rows]

    def counts_by(self, column: str, *, data_mode: str = "mt5") -> list[dict[str, Any]]:
        allowed = {"symbol", "direction", "regime", "trigger_strategy"}
        if column not in allowed:
            raise ValueError(f"unsupported grouping column {column!r}")
        rows = self.db.query(
            f"""
            SELECT {column} AS key, COUNT(*) AS signals,
                   SUM(CASE WHEN o.outcome = 'win' THEN 1 ELSE 0 END) AS wins,
                   SUM(CASE WHEN o.outcome = 'loss' THEN 1 ELSE 0 END) AS losses,
                   SUM(CASE WHEN o.outcome = 'tie' THEN 1 ELSE 0 END) AS ties
            FROM signals s LEFT JOIN signal_outcomes o ON o.signal_id = s.id
            WHERE s.status = 'published' AND s.data_mode = ?
            GROUP BY {column} ORDER BY signals DESC
            """,
            (data_mode,),
        )
        return [dict(row) for row in rows]

    # -------------------------------------------------------------- maintenance
    def delete_older_than(self, cutoff_iso: str) -> int:
        cursor = self.db.execute("DELETE FROM signals WHERE published_at_utc < ?", (cutoff_iso,))
        return max(0, cursor.rowcount)

    def _row_to_signal(self, row: sqlite3.Row) -> Signal:
        def parse(value: str | None) -> datetime:
            if value is None:
                raise StorageError("signal row is missing a required timestamp")
            return datetime.fromisoformat(value)

        try:
            supporting = tuple(json.loads(row["supporting_strategies"] or "[]"))
        except json.JSONDecodeError:
            supporting = ()
        return Signal(
            id=row["id"],
            symbol=row["symbol"],
            direction=Direction(row["direction"]),
            candle_open_utc=parse(row["candle_open_utc"]),
            entry_price=float(row["entry_price"]),
            entry_time_utc=parse(row["entry_time_utc"]),
            expiry_time_utc=parse(row["expiry_time_utc"]),
            boundary_utc=parse(row["boundary_utc"]),
            observed_at_utc=parse(row["observed_at_utc"]),
            published_at_utc=parse(row["published_at_utc"]),
            publication_latency_s=float(row["publication_latency_s"]),
            trigger_strategy=row["trigger_strategy"],
            supporting_strategies=supporting,
            strength=float(row["strength"]),
            consensus_score=float(row["consensus_score"]),
            conflict_ratio=float(row["conflict_ratio"]),
            regime=row["regime"],
            data_quality=row["data_quality"],
            explanation=row["explanation"],
            evidence=(),
            data_mode=row["data_mode"] or "mt5",
            status=row["status"] or SignalStatus.PUBLISHED,
            suppression_reason=row["suppression_reason"],
            suppression_detail=row["suppression_detail"],
            broker_symbol=row["broker_symbol"],
            spread_points=row["spread_points"],
            created_at=parse(row["created_at_utc"]),
        )


@dataclass
class StrategyEvaluationRepository:
    """Stores per-bar strategy evaluations for the monitor and research."""

    db: Database

    def insert_many(self, evaluations: list[StrategyEvaluation]) -> int:
        if not evaluations:
            return 0
        rows = [
            (
                evaluation.symbol,
                ensure_utc(evaluation.bar_time_utc).isoformat(),
                ensure_utc(evaluation.evaluated_at).isoformat(),
                evaluation.strategy_id,
                evaluation.direction.value,
                evaluation.strength,
                evaluation.regime.value if evaluation.regime else None,
                evaluation.abstain_reason,
                json.dumps(
                    {
                        "reasons": list(evaluation.reasons),
                        "conditions": {
                            key: (value if not hasattr(value, "item") else value.item())
                            for key, value in evaluation.conditions.items()
                        },
                    },
                    default=str,
                ),
            )
            for evaluation in evaluations
        ]
        self.db.executemany(
            """
            INSERT INTO strategy_evaluations
            (symbol, bar_time_utc, evaluated_at_utc, strategy, direction, strength, regime, abstain_reason, details_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        return len(rows)

    def latest_for_symbol(self, symbol: str, *, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.db.query(
            """
            SELECT * FROM strategy_evaluations WHERE symbol = ?
            ORDER BY bar_time_utc DESC, strategy ASC LIMIT ?
            """,
            (symbol, limit),
        )
        return [dict(row) for row in rows]

    def latest_bar(self, symbol: str) -> str | None:
        row = self.db.query_one(
            "SELECT MAX(bar_time_utc) AS latest FROM strategy_evaluations WHERE symbol = ?",
            (symbol,),
        )
        return row["latest"] if row and row["latest"] else None


@dataclass
class MarketSnapshotRepository:
    """One compact row per symbol per candle (regime/indicator context)."""

    db: Database

    def upsert(
        self,
        *,
        symbol: str,
        candle_open_utc: datetime,
        close: float,
        regime: str | None,
        atr: float | None,
        adx: float | None,
        rsi: float | None,
        spread_points: float | None,
        data_quality: str | None,
    ) -> None:
        self.db.execute(
            """
            INSERT INTO market_snapshots
            (symbol, candle_open_utc, captured_at_utc, close, regime, atr, adx, rsi, spread_points, data_quality)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol, candle_open_utc) DO UPDATE SET
                captured_at_utc=excluded.captured_at_utc,
                close=excluded.close,
                regime=excluded.regime,
                atr=excluded.atr,
                adx=excluded.adx,
                rsi=excluded.rsi,
                spread_points=excluded.spread_points,
                data_quality=excluded.data_quality
            """,
            (
                symbol,
                ensure_utc(candle_open_utc).isoformat(),
                utc_now().isoformat(),
                close,
                regime,
                atr,
                adx,
                rsi,
                spread_points,
                data_quality,
            ),
        )

    def latest(self, symbol: str) -> dict[str, Any] | None:
        row = self.db.query_one(
            "SELECT * FROM market_snapshots WHERE symbol = ? ORDER BY candle_open_utc DESC LIMIT 1",
            (symbol,),
        )
        return dict(row) if row else None


@dataclass
class ConnectionEventRepository:
    """MT5 lifecycle events for the diagnostics page."""

    db: Database

    def record(self, *, kind: str, state: str | None = None, detail: str | None = None) -> None:
        self.db.execute(
            "INSERT INTO connection_events (occurred_at_utc, kind, state, detail) VALUES (?, ?, ?, ?)",
            (utc_now().isoformat(), kind, state, detail),
        )

    def recent(self, *, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.db.query(
            "SELECT * FROM connection_events ORDER BY occurred_at_utc DESC LIMIT ?", (limit,)
        )
        return [dict(row) for row in rows]


@dataclass
class AppEventRepository:
    """Mirror of important structured log events (errors, research runs)."""

    db: Database

    def record(
        self, *, category: str, level: str, message: str, payload: dict[str, Any] | None = None
    ) -> None:
        self.db.execute(
            "INSERT INTO app_events (occurred_at_utc, category, level, message, payload_json) VALUES (?, ?, ?, ?, ?)",
            (
                utc_now().isoformat(),
                category,
                level,
                message,
                json.dumps(payload or {}, default=str),
            ),
        )

    def recent(self, *, limit: int = 200) -> list[dict[str, Any]]:
        rows = self.db.query("SELECT * FROM app_events ORDER BY occurred_at_utc DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]


@dataclass
class ResearchRunRepository:
    """Persisted research experiment provenance."""

    db: Database

    def record(
        self,
        *,
        run_id: str,
        kind: str,
        dataset_hash: str | None,
        parameters: dict[str, Any],
        metrics: dict[str, Any],
        notes: str | None = None,
    ) -> None:
        self.db.execute(
            """
            INSERT OR REPLACE INTO research_runs
            (id, created_at_utc, kind, dataset_hash, parameters_json, metrics_json, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                utc_now().isoformat(),
                kind,
                dataset_hash,
                json.dumps(parameters, default=str),
                json.dumps(metrics, default=str),
                notes,
            ),
        )

    def recent(self, *, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.db.query("SELECT * FROM research_runs ORDER BY created_at_utc DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]


@dataclass
class SettingsOverrideRepository:
    """GUI-edited configuration overrides."""

    db: Database

    def get_all(self) -> dict[str, Any]:
        rows = self.db.query("SELECT key, value_json FROM settings_overrides")
        overrides: dict[str, Any] = {}
        for row in rows:
            try:
                overrides[row["key"]] = json.loads(row["value_json"])
            except json.JSONDecodeError:
                continue
        return overrides

    def set(self, key: str, value: Any) -> None:
        self.db.execute(
            """
            INSERT INTO settings_overrides (key, value_json, updated_at_utc) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at_utc=excluded.updated_at_utc
            """,
            (key, json.dumps(value), utc_now().isoformat()),
        )

    def delete(self, key: str) -> None:
        self.db.execute("DELETE FROM settings_overrides WHERE key = ?", (key,))
