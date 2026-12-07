"""Small table model for connection/application events."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor

from binary_bot.gui.theme.theme import COLORS

COLUMNS: tuple[tuple[str, str], ...] = (
    ("time", "Time"),
    ("kind", "Event"),
    ("state", "State"),
    ("detail", "Detail"),
)

_STATE_COLOURS = {
    "connected": COLORS["call"],
    "started": COLORS["call"],
    "degraded": COLORS["warning"],
    "reconnecting": COLORS["warning"],
    "suspended": COLORS["warning"],
    "error": COLORS["danger"],
    "failed": COLORS["danger"],
    "stopped": COLORS["text_muted"],
}


class EventTableModel(QAbstractTableModel):
    """Read-only, newest-first table over ``{time, kind, state, detail}`` rows."""

    def __init__(self, rows: list[dict[str, Any]] | None = None, parent: Any = None) -> None:
        super().__init__(parent)
        self._rows: list[dict[str, Any]] = list(rows or [])

    def set_rows(self, rows: list[dict[str, Any]]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()

    def rowCount(self, parent: QModelIndex | None = None) -> int:  # noqa: N802
        return 0 if parent is not None and parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex | None = None) -> int:  # noqa: N802
        return 0 if parent is not None and parent.isValid() else len(COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if role != Qt.ItemDataRole.DisplayRole or orientation != Qt.Orientation.Horizontal:
            return None
        return COLUMNS[section][1]

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        key = COLUMNS[index.column()][0]
        value = row.get(key, "")
        if role == Qt.ItemDataRole.DisplayRole:
            return str(value) if value is not None else "—"
        if role == Qt.ItemDataRole.ForegroundRole:
            if key == "state":
                return QColor(_STATE_COLOURS.get(str(value), COLORS["text"]))
            return QColor(COLORS["text"] if key == "time" else COLORS["text_muted"])
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        return None
