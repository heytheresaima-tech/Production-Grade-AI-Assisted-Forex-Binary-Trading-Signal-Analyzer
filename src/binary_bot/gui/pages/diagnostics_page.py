"""MT5 and synchronisation diagnostics."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from binary_bot.gui.components.event_table import EventTableModel
from binary_bot.gui.theme.theme import COLORS
from binary_bot.gui.widgets import Card, KeyValueRow


class DiagnosticsPage(QWidget):
    """Explains connection, symbol, timing and scheduler state."""

    def __init__(self, application: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.app = application
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        content = QWidget(scroll)
        scroll.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(18, 16, 18, 18)
        layout.setSpacing(12)

        self.summary = QLabel("", content)
        self.summary.setObjectName("Banner")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        actions = QHBoxLayout()
        self.export_button = QPushButton("Export diagnostic bundle")
        self.export_button.setObjectName("Primary")
        self.pause_button = QPushButton("Suspend signals")
        self.resume_button = QPushButton("Resume signals")
        self.export_status = QLabel("", content)
        self.export_status.setObjectName("Dim")
        actions.addWidget(self.export_button)
        actions.addWidget(self.pause_button)
        actions.addWidget(self.resume_button)
        actions.addWidget(self.export_status, 1)
        layout.addLayout(actions)

        grid = QHBoxLayout()
        grid.setSpacing(12)
        self.terminal_card = Card("MetaTrader 5", "Terminal and broker connection")
        self.terminal_rows: dict[str, KeyValueRow] = {}
        for key, label in (
            ("state", "State"),
            ("path", "Terminal"),
            ("build", "Build"),
            ("company", "Company"),
            ("server", "Server"),
            ("symbols", "Symbols resolved"),
            ("missing", "Missing symbols"),
            ("python", "Python"),
            ("package", "MT5 package"),
            ("error", "Last error"),
        ):
            row = KeyValueRow(label, "—", self.terminal_card)
            self.terminal_rows[key] = row
            self.terminal_card.body.addWidget(row)
        self.terminal_card.body.addStretch(1)
        grid.addWidget(self.terminal_card, 1)

        self.sync_card = Card("Synchronisation", "Clock drift, latency and scheduler")
        self.sync_rows: dict[str, KeyValueRow] = {}
        for key, label in (
            ("offset", "Broker clock offset"),
            ("drift", "Measured drift"),
            ("samples", "Time samples"),
            ("sync", "Sync status"),
            ("reconnects", "Reconnect attempts"),
            ("scheduler", "Scheduler"),
            ("latency", "Latency p50 / p95"),
            ("mode", "Data mode"),
            ("dataset", "Replay dataset"),
        ):
            row = KeyValueRow(label, "—", self.sync_card)
            self.sync_rows[key] = row
            self.sync_card.body.addWidget(row)
        self.sync_card.body.addStretch(1)
        grid.addWidget(self.sync_card, 1)
        layout.addLayout(grid)

        events_card = Card("Recent connection events", "Newest first")
        self.events_model = EventTableModel([])
        self.events_view = QTableView(events_card)
        self.events_view.setModel(self.events_model)
        self.events_view.setMinimumHeight(140)
        self.events_view.setShowGrid(False)
        self.events_view.setAlternatingRowColors(True)
        self.events_view.horizontalHeader().setStretchLastSection(True)
        self.events_view.setColumnWidth(0, 180)
        self.events_view.setColumnWidth(1, 140)
        self.events_view.setColumnWidth(2, 120)
        self.events_view.verticalHeader().setVisible(False)
        self.events_view.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        events_card.body.addWidget(self.events_view)
        layout.addWidget(events_card)

        self.export_button.clicked.connect(self._export)
        self.pause_button.clicked.connect(lambda: self.app.pause("suspended from diagnostics"))
        self.resume_button.clicked.connect(self.app.resume)

    def update_snapshot(self, snapshot: dict[str, Any]) -> None:
        monitor = snapshot.get("monitor", {})
        source = monitor.get("source", {})
        health = snapshot.get("health", {})
        overall = health.get("overall", "unknown")
        colour = {"ok": COLORS["call"], "degraded": COLORS["warning"], "error": COLORS["danger"]}.get(
            overall, COLORS["neutral"]
        )
        self.summary.setStyleSheet(
            f"background-color: rgba(255,255,255,0.03); border: 1px solid {colour}55; color: {colour};"
            "border-radius: 8px; padding: 8px 12px;"
        )
        is_replay = snapshot.get("data_mode") == "replay"
        replay = monitor.get("replay") or {}
        self.terminal_card.set_title("Data feed" if is_replay else "MetaTrader 5")
        self.terminal_card.set_subtitle(
            "Replay dataset · historical bars, not live prices"
            if is_replay
            else "Terminal and broker connection"
        )
        self.terminal_rows["path"].set_label("Dataset" if is_replay else "Terminal")
        for hidden in ("build", "company", "python", "package"):
            self.terminal_rows[hidden].setVisible(not is_replay)
        for hidden in ("offset", "drift", "samples", "sync"):
            self.sync_rows[hidden].setVisible(not is_replay)
        self.sync_rows["dataset"].setVisible(not is_replay)

        state_label = source.get("state_label", source.get("state", "unknown"))
        guidance = source.get("guidance", "")
        self.summary.setText(f"{state_label} — {guidance}".strip(" —"))

        for key, row in self.terminal_rows.items():
            value = "—"
            colour_override = None
            if key == "state":
                value = state_label
                colour_override = COLORS["call"] if source.get("state") == "connected" else COLORS["warning"]
            elif key == "path":
                value = (replay.get("path") if is_replay else source.get("terminal_path")) or "—"
            elif key == "build":
                value = str(source.get("terminal_build") or "—")
            elif key == "company":
                value = source.get("terminal_company") or "—"
            elif key == "server":
                value = source.get("server") or "—"
            elif key == "symbols":
                symbols = source.get("symbols") or {}
                value = ", ".join(f"{k}→{v}" for k, v in symbols.items()) or "—"
            elif key == "missing":
                value = ", ".join(source.get("missing_symbols") or []) or "none"
                colour_override = COLORS["warning"] if source.get("missing_symbols") else None
            elif key == "python":
                value = source.get("python_version") or "—"
            elif key == "package":
                value = source.get("mt5_package_version") or "—"
            elif key == "error":
                value = source.get("last_error") or "—"
                colour_override = COLORS["danger"] if source.get("last_error") else None
            row.set_value(str(value), colour_override)

        time_sync = monitor.get("time_sync", {})
        metrics = snapshot.get("metrics", {})
        latency = metrics.get("publication_latency", {})
        scheduler = monitor.get("scheduler", {})
        self.sync_rows["offset"].set_value(
            f"{time_sync.get('offset_hours', 0):+.2f} h" if time_sync.get("offset_hours") is not None else "—"
        )
        self.sync_rows["drift"].set_value(f"{time_sync.get('drift_seconds', 0):+.2f} s")
        self.sync_rows["samples"].set_value(str(time_sync.get("samples", 0)))
        self.sync_rows["sync"].set_value(
            "synchronised" if time_sync.get("synchronised") else "measuring",
            COLORS["call"] if time_sync.get("synchronised") else COLORS["warning"],
        )
        self.sync_rows["reconnects"].set_value(str(source.get("reconnect_attempts", 0)))
        self.sync_rows["scheduler"].set_value(
            "degraded"
            if scheduler.get("degraded")
            else ("suspended" if scheduler.get("suspended") else "ok"),
            COLORS["warning"] if scheduler.get("degraded") or scheduler.get("suspended") else COLORS["call"],
        )
        p50 = latency.get("p50_s")
        p95 = latency.get("p95_s")
        self.sync_rows["latency"].set_value(
            f"{p50 * 1000:.0f} ms / {p95 * 1000:.0f} ms" if p50 is not None and p95 is not None else "—"
        )
        self.sync_rows["mode"].set_value(str(snapshot.get("data_mode", "—")))
        self.sync_rows["dataset"].set_value(replay.get("path", "—"))

        self._load_events()

    def _load_events(self) -> None:
        try:
            events = self.app.connection_events.recent(limit=50)
        except Exception:
            events = []
        if not events and getattr(self.app.settings.app, "data_mode", "") == "replay":
            snapshot = self.app.snapshot()
            replay = (snapshot.get("monitor") or {}).get("replay") or {}
            events = [
                {
                    "kind": "replay",
                    "state": "connected",
                    "detail": replay.get("path", "dataset"),
                    "occurred_at_utc": str(snapshot.get("started_at") or "")[:19],
                }
            ]
        rows = [
            {
                "time": str(event.get("occurred_at_utc", ""))[:19].replace("T", " "),
                "kind": event.get("kind", ""),
                "state": event.get("state") or "",
                "detail": event.get("detail") or "",
            }
            for event in events
        ]
        self.events_model.set_rows(rows)

    def _export(self) -> None:
        try:
            path = self.app.export_diagnostics()
        except Exception as exc:
            self.export_status.setText(f"Export failed: {exc}")
            self.export_status.setStyleSheet(f"color: {COLORS['danger']};")
            return
        self.export_status.setText(f"Saved to {path}")
        self.export_status.setStyleSheet(f"color: {COLORS['call']};")
