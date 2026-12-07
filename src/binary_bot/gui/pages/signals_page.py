"""Signal history: filtering, sorting, detail inspection and CSV export."""

from __future__ import annotations

import csv
from datetime import timedelta
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from binary_bot.gui.components.signal_table import SignalTableModel, configure_columns, rows_to_export
from binary_bot.gui.widgets import Card
from binary_bot.storage.repositories import SignalFilter
from binary_bot.utils.timeutil import utc_now


class SignalsPage(QWidget):
    """Browsable, filterable history of published signals."""

    def __init__(self, application: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.app = application
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 18)
        layout.setSpacing(12)

        filters = Card("Filters", "Queries run against the local SQLite database")
        row = QHBoxLayout()
        row.setSpacing(8)
        self.symbol_combo = QComboBox()
        self.symbol_combo.addItem("All pairs", "")
        for symbol in application.settings.symbols.monitored:
            self.symbol_combo.addItem(symbol, symbol)
        self.direction_combo = QComboBox()
        self.direction_combo.addItems(["All directions", "CALL", "PUT"])
        self.strategy_combo = QComboBox()
        self.strategy_combo.addItem("All strategies", "")
        for strategy in application.catalog():
            self.strategy_combo.addItem(strategy["display_name"], strategy["strategy_id"])
        self.period_combo = QComboBox()
        for label, days in (("Last 7 days", 7), ("Last 30 days", 30), ("Last 90 days", 90), ("All time", 0)):
            self.period_combo.addItem(label, days)
        self.period_combo.setCurrentIndex(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search pair, reason or strategy…")
        self.search.setClearButtonEnabled(True)
        self.refresh_button = QPushButton("Apply")
        self.refresh_button.setObjectName("Primary")
        self.export_button = QPushButton("Export CSV")
        row.addWidget(self.symbol_combo)
        row.addWidget(self.direction_combo)
        row.addWidget(self.strategy_combo)
        row.addWidget(self.period_combo)
        row.addWidget(self.search, 1)
        row.addWidget(self.refresh_button)
        row.addWidget(self.export_button)
        filters.body.addLayout(row)
        layout.addWidget(filters)

        table_card = Card("Signal history", "Select a row to inspect the evidence")
        self.model = SignalTableModel([])
        self.view = QTableView(table_card)
        self.view.setModel(self.model)
        self.view.setSortingEnabled(False)
        self.view.setAlternatingRowColors(True)
        self.view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.view.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.view.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.view.setShowGrid(False)
        self.view.verticalHeader().setVisible(False)
        self.view.horizontalHeader().setStretchLastSection(True)
        configure_columns(self.view)
        table_card.body.addWidget(self.view, 1)
        self.count_label = QLabel("0 signals", table_card)
        self.count_label.setObjectName("Dim")
        table_card.body.addWidget(self.count_label)
        layout.addWidget(table_card, 3)

        detail_card = Card("Signal detail", "Timing, consensus and per-strategy evidence")
        self.detail = QLabel("Select a signal to see its full record.", detail_card)
        self.detail.setObjectName("Muted")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        detail_card.body.addWidget(self.detail, 1)
        layout.addWidget(detail_card, 2)

        self.refresh_button.clicked.connect(self.reload)
        self.export_button.clicked.connect(self.export)
        self.search.returnPressed.connect(self.reload)
        self.symbol_combo.currentIndexChanged.connect(self.reload)
        self.direction_combo.currentIndexChanged.connect(self.reload)
        self.strategy_combo.currentIndexChanged.connect(self.reload)
        self.period_combo.currentIndexChanged.connect(self.reload)
        self.view.selectionModel().selectionChanged.connect(self._show_detail)
        self._rows: list[Any] = []
        self.reload()

    # ------------------------------------------------------------------ query
    def build_filter(self) -> SignalFilter:
        symbol = self.symbol_combo.currentData() or ""
        direction = self.direction_combo.currentText()
        strategy = self.strategy_combo.currentData() or ""
        days = int(self.period_combo.currentData() or 0)
        start = utc_now() - timedelta(days=days) if days else None
        return SignalFilter(
            symbols=(symbol,) if symbol else (),
            directions=(direction,) if direction in ("CALL", "PUT") else (),
            strategies=(strategy,) if strategy else (),
            start_utc=start,
            search=self.search.text().strip(),
            limit=1000,
        )

    def update_snapshot(self, snapshot: dict[str, Any]) -> None:
        """Reload the table when new signals arrive, preserving selection."""
        recent = snapshot.get("recent_signals") or []
        newest = getattr(recent[0], "id", None) if recent else None
        current = self._rows[0].id if self._rows else None
        if newest is None or newest == current:
            return
        selected = None
        indexes = self.view.selectionModel().selectedRows() if self.view.selectionModel() else []
        if indexes:
            row = self.model.row_at(indexes[0].row())
            selected = getattr(row, "id", None)
        self.reload()
        if selected is not None:
            for position, row in enumerate(self._rows):
                if row.id == selected:
                    self.view.selectRow(position)
                    break

    def reload(self) -> None:
        try:
            rows = self.app.query_signals(self.build_filter())
        except Exception as exc:
            QMessageBox.warning(self, "Signal history", f"Query failed: {exc}")
            rows = []
        self._rows = list(rows)
        self.model.set_rows(self._rows)
        self.count_label.setText(f"{len(self._rows)} signal(s)")
        if self._rows:
            self.view.selectRow(0)

    def _show_detail(self) -> None:
        indexes = self.view.selectionModel().selectedRows()
        if not indexes:
            return
        row = self.model.row_at(indexes[0].row())
        if row is None:
            return
        evidence = self._evidence_for(row)
        lines = [
            f"{row.symbol}  {row.direction.value}  id={row.id}",
            f"Candle (UTC): {row.candle_open_utc:%Y-%m-%d %H:%M}Z    "
            f"published: {row.published_at_utc:%H:%M:%S.%f}"[:-3]
            + "Z",
            f"Entry (reference mid): {row.entry_price:.5f} at {row.entry_time_utc:%H:%M:%S}Z    "
            f"expiry: {row.expiry_time_utc:%H:%M:%S}Z",
            f"Latency: {row.publication_latency_s * 1000:.0f} ms    "
            f"strength: {row.strength:.2f}    consensus: {row.consensus_score:.2f}    "
            f"conflict: {row.conflict_ratio:.2f}",
            f"Regime: {row.regime}    data quality: {row.data_quality}    mode: {row.data_mode}",
            f"Trigger: {row.trigger_strategy}    supporting: {', '.join(row.supporting_strategies) or '—'}",
            "",
            row.explanation,
        ]
        if evidence:
            lines.append("")
            lines.append("Evidence:")
            for item in evidence:
                lines.append(
                    f"  • {item['strategy']}: {item['direction']} (strength {float(item['strength']):.2f})"
                )
        self.detail.setText("\n".join(lines))

    def _evidence_for(self, row: Any) -> list[dict[str, Any]]:
        try:
            return self.app.signals.evidence_for(row.id)
        except Exception:
            return []

    # ----------------------------------------------------------------- export
    def export(self) -> None:
        if not self._rows:
            QMessageBox.information(self, "Export", "There are no signals to export for this filter.")
            return
        default = self.app.paths.export_dir / "signals.csv"
        target, _ = QFileDialog.getSaveFileName(self, "Export signals", str(default), "CSV files (*.csv)")
        if not target:
            return
        path = Path(target)
        rows = rows_to_export(self._rows)
        fields = sorted({key for row in rows for key in row})
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                writer.writerow({key: row.get(key, "") for key in fields})
        QMessageBox.information(self, "Export", f"Exported {len(rows)} signals to {path}")
