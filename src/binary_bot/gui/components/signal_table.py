"""Signal table model used by the dashboard feed and the history page."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor

from binary_bot.gui.theme.theme import COLORS

COLUMNS: tuple[tuple[str, str], ...] = (
    ("time", "Time"),
    ("symbol", "Pair"),
    ("direction", "Side"),
    ("entry_price", "Entry"),
    ("strength", "Strength"),
    ("trigger_strategy", "Trigger"),
    ("regime", "Regime"),
    ("publication_latency_s", "Latency"),
    ("status", "Status"),
)


def _get(row: Any, key: str) -> Any:
    if isinstance(row, dict):
        return row.get(key)
    return getattr(row, key, None)


class SignalTableModel(QAbstractTableModel):
    """Read-only table over a list of signal records."""

    def __init__(self, rows: list[Any] | None = None, parent: Any = None) -> None:
        super().__init__(parent)
        self._rows: list[Any] = list(rows or [])
        self._digits: dict[str, int] = {}

    # -------------------------------------------------------------- Qt overrides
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
        value = _get(row, key)

        if role == Qt.ItemDataRole.DisplayRole:
            return self._display(row, key, value)
        if role == Qt.ItemDataRole.ForegroundRole:
            if key == "direction":
                return QColor(COLORS["call"] if str(value) == "CALL" else COLORS["put"])
            if key == "status" and str(value) != "published":
                return QColor(COLORS["warning"])
            if key == "publication_latency_s" and value is not None and float(value) > 1.5:
                return QColor(COLORS["warning"])
            return QColor(COLORS["text"] if index.column() in (1, 3) else COLORS["text_muted"])
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if key in ("entry_price", "strength", "publication_latency_s"):
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ToolTipRole:
            explanation = _get(row, "explanation") or ""
            return str(explanation)[:400]
        if role == Qt.ItemDataRole.UserRole:
            return row
        return None

    def _display(self, row: Any, key: str, value: Any) -> str:
        symbol = _get(row, "symbol") or ""
        digits = self._digits.get(symbol, 5 if not symbol.endswith("JPY") else 3)
        if key == "time":
            stamp = _get(row, "candle_open_utc")
            if stamp is None:
                stamp = _get(row, "published_at_utc")
            if hasattr(stamp, "astimezone"):
                return stamp.astimezone().strftime("%H:%M:%S")
            return str(stamp)[11:19]
        if key == "symbol":
            return str(value or "")
        if key == "direction":
            return str(value or "")
        if key == "entry_price":
            return "—" if value is None else f"{float(value):.{digits}f}"
        if key == "strength":
            return "—" if value is None else f"{float(value):.2f}"
        if key == "trigger_strategy":
            return str(value or "")
        if key == "regime":
            return str(value or "").replace("_", " ")
        if key == "publication_latency_s":
            if value is None:
                return "—"
            return f"{float(value) * 1000:.0f} ms"
        if key == "status":
            return str(value or "")
        return str(value) if value is not None else "—"

    # -------------------------------------------------------------------- API
    def set_rows(self, rows: list[Any]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()

    def row_at(self, row: int) -> Any | None:
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def append_row(self, row: Any, max_rows: int = 200) -> None:
        self.beginInsertRows(QModelIndex(), 0, 0)
        self._rows.insert(0, row)
        if len(self._rows) > max_rows:
            self._rows = self._rows[:max_rows]
        self.endInsertRows()

    def set_price_digits(self, digits: dict[str, int]) -> None:
        self._digits = dict(digits)


def configure_columns(view: Any) -> None:
    """Apply sensible column widths and resize modes to a signal table view."""
    header = view.horizontalHeader()
    widths = {
        0: (86, "fixed"),
        1: (86, "fixed"),
        2: (62, "fixed"),
        3: (96, "fixed"),
        4: (96, "fixed"),
        5: (120, "fixed"),
        6: (140, "fixed"),
        7: (92, "fixed"),
        8: (110, "stretch"),
    }
    from PySide6.QtWidgets import QHeaderView

    header.setMinimumSectionSize(64)
    for column, (width, mode) in widths.items():
        if mode == "fixed":
            view.setColumnWidth(column, width)
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
        else:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)


def rows_to_export(rows: list[Any]) -> list[dict[str, Any]]:
    """Convert signal records to export-friendly dictionaries."""
    exported: list[dict[str, Any]] = []
    for row in rows:
        if isinstance(row, dict):
            exported.append(dict(row))
        elif hasattr(row, "to_row"):
            exported.append(row.to_row())
        else:  # pragma: no cover - defensive
            exported.append({"value": str(row)})
    return exported
