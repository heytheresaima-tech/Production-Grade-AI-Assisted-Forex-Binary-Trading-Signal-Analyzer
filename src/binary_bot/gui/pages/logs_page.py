"""Structured log viewer."""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from binary_bot.gui.widgets import Card
from binary_bot.utils.logging import read_log_tail


class LogsPage(QWidget):
    """Tail of the JSON log with a level filter."""

    def __init__(self, application: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.app = application
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 18)
        layout.setSpacing(10)
        card = Card("Application log", "Redacted, structured JSON lines (newest last)")
        toolbar = QHBoxLayout()
        self.level_combo = QComboBox()
        self.level_combo.addItems(["All levels", "INFO", "WARNING", "ERROR"])
        self.lines_combo = QComboBox()
        for count in (200, 500, 1000, 2000):
            self.lines_combo.addItem(f"{count} lines", count)
        self.lines_combo.setCurrentIndex(1)
        self.refresh_button = QPushButton("Refresh")
        self.path_label = QLabel(str(application.paths.log_dir / "binary_bot.log"))
        self.path_label.setObjectName("Dim")
        toolbar.addWidget(self.level_combo)
        toolbar.addWidget(self.lines_combo)
        toolbar.addWidget(self.refresh_button)
        toolbar.addStretch(1)
        toolbar.addWidget(self.path_label)
        card.body.addLayout(toolbar)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        # JSON records are long; wrapping avoids silently clipping fields.
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        card.body.addWidget(self.view, 1)
        layout.addWidget(card, 1)
        self.refresh_button.clicked.connect(self.reload)
        self.level_combo.currentIndexChanged.connect(self.reload)
        self.lines_combo.currentIndexChanged.connect(self.reload)
        self.reload()

    def update_snapshot(self, _snapshot: dict[str, Any]) -> None:
        """Refresh the tail every couple of seconds while the page is visible."""
        import time

        now = time.monotonic()
        if now - getattr(self, "_last_reload", 0.0) < 2.0:
            return
        self._last_reload = now
        self.reload()

    def reload(self) -> None:
        path = self.app.paths.log_dir / "binary_bot.log"
        lines = read_log_tail(path, lines=int(self.lines_combo.currentData() or 500))
        level = self.level_combo.currentText()
        rendered: list[str] = []
        for line in lines:
            if level != "All levels":
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if record.get("level") != level:
                    continue
            rendered.append(line)
        self.view.setPlainText("\n".join(rendered) if rendered else "No log records yet.")
