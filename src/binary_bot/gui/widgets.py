"""Reusable widgets: cards, badges, sparklines, metric tiles.

All painting is done with QPainter (no OpenGL, no extra chart dependency) so the
UI renders identically on old integrated GPUs and inside offscreen test runs.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any, ClassVar

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from binary_bot.gui.theme.theme import COLORS


def clear_layout(layout: QLayout) -> None:
    """Remove and delete every child of ``layout``."""
    while layout.count():
        item = layout.takeAt(0)
        if item is None:
            continue
        widget = item.widget()
        child_layout = item.layout()
        if widget is not None:
            # Detach immediately: deleteLater() alone leaves the widget painted
            # at its old geometry until the event loop runs.
            widget.setParent(None)
            widget.deleteLater()
        elif child_layout is not None:
            clear_layout(child_layout)


def format_price(value: float | None, digits: int = 5) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}"


def format_pct(value: float | None, digits: int = 1) -> str:
    if value is None:
        return "—"
    return f"{value * 100:.{digits}f}%"


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    if seconds < 1:
        return f"{seconds * 1000:.0f} ms"
    return f"{seconds:.2f} s"


class Card(QFrame):
    """Rounded surface with an optional title row and a content layout."""

    def __init__(
        self,
        title: str = "",
        subtitle: str = "",
        *,
        parent: QWidget | None = None,
        padding: int = 14,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(padding, padding, padding, padding)
        self._outer.setSpacing(10)
        self.header = QFrame(self)
        self.header.setObjectName("CardHeader")
        self.header_layout = QHBoxLayout(self.header)
        self.header_layout.setContentsMargins(0, 0, 0, 0)
        self.header_layout.setSpacing(8)
        self.title_label = QLabel(title, self.header)
        self.title_label.setObjectName("CardTitle")
        self.subtitle_label = QLabel(subtitle, self.header)
        self.subtitle_label.setObjectName("CardSubtitle")
        self.title_label.setVisible(bool(title))
        self.subtitle_label.setVisible(bool(subtitle))
        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(1)
        text_column.addWidget(self.title_label)
        text_column.addWidget(self.subtitle_label)
        self.header_layout.addLayout(text_column)
        self.header_layout.addStretch(1)
        self._outer.addWidget(self.header)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(8)
        self._outer.addLayout(self.body, 1)

    def add_header_widget(self, widget: QWidget) -> None:
        self.header_layout.addWidget(widget)

    def set_title(self, text: str) -> None:
        self.title_label.setText(text)
        self.title_label.setVisible(bool(text))

    def set_subtitle(self, text: str) -> None:
        self.subtitle_label.setText(text)
        self.subtitle_label.setVisible(bool(text))


class Badge(QLabel):
    """Small pill label used for CALL/PUT/status."""

    _STYLES: ClassVar[dict[str, tuple[str, str]]] = {
        "call": ("BadgeCall", COLORS["call"]),
        "put": ("BadgePut", COLORS["put"]),
        "neutral": ("BadgeNeutral", COLORS["neutral"]),
        "ok": ("BadgeCall", COLORS["call"]),
        "warning": ("Badge", COLORS["warning"]),
        "degraded": ("Badge", COLORS["warning"]),
        "error": ("Badge", COLORS["danger"]),
        "unknown": ("BadgeNeutral", COLORS["neutral"]),
        "info": ("Badge", COLORS["accent"]),
    }

    def __init__(self, text: str = "", kind: str = "neutral", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_kind(kind)

    def set_kind(self, kind: str) -> None:
        object_name, colour = self._STYLES.get(kind, self._STYLES["neutral"])
        self.setObjectName(object_name)
        if object_name == "Badge":
            self.setStyleSheet(
                f"background-color: rgba(255,255,255,0.04); color: {colour};"
                f"border: 1px solid {colour}55; border-radius: 9px; padding: 2px 9px; font-weight: 600;"
            )
        else:
            self.setStyleSheet("")
        self.style().unpolish(self)
        self.style().polish(self)

    def set_state(self, text: str, kind: str) -> None:
        self.setText(text)
        self.set_kind(kind)


class StatusDot(QWidget):
    """Coloured dot with an optional glow, used in the header and cards."""

    def __init__(
        self, colour: str = COLORS["neutral"], size: int = 10, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._colour = QColor(colour)
        self._size = size
        self.setFixedSize(size + 6, size + 6)

    def set_colour(self, colour: str) -> None:
        self._colour = QColor(colour)
        self.update()

    def paintEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        centre = QPointF(self.width() / 2, self.height() / 2)
        glow = QColor(self._colour)
        glow.setAlpha(60)
        painter.setBrush(QBrush(glow))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(centre, self._size / 2 + 3, self._size / 2 + 3)
        painter.setBrush(QBrush(self._colour))
        painter.drawEllipse(centre, self._size / 2, self._size / 2)
        painter.end()


class Sparkline(QWidget):
    """Compact price line with a soft gradient fill."""

    def __init__(
        self,
        values: Sequence[float] | None = None,
        *,
        colour: str = COLORS["accent"],
        parent: QWidget | None = None,
        height: int = 46,
    ) -> None:
        super().__init__(parent)
        self._values: list[float] = list(values or [])
        self._colour = QColor(colour)
        self.setMinimumHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_values(self, values: Iterable[float], colour: str | None = None) -> None:
        self._values = [float(value) for value in values if value is not None]
        if colour is not None:
            self._colour = QColor(colour)
        self.update()

    def has_data(self) -> bool:
        return len(self._values) >= 2

    def paintEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        width = self.width()
        height = self.height()
        painter.fillRect(0, 0, width, height, QColor(COLORS["bg_alt"]))
        if not self.has_data():
            painter.setPen(QPen(QColor(COLORS["text_dim"])))
            painter.drawText(QRectF(0, 0, width, height), Qt.AlignmentFlag.AlignCenter, "no data")
            painter.end()
            return

        values = self._values
        low, high = min(values), max(values)
        span = high - low or 1.0
        padding = 4.0
        usable_width = max(1.0, width - padding * 2)
        usable_height = max(1.0, height - padding * 2)
        step = usable_width / max(1, len(values) - 1)
        points = [
            QPointF(
                padding + index * step,
                padding + usable_height - ((value - low) / span) * usable_height,
            )
            for index, value in enumerate(values)
        ]

        area = QPainterPath()
        area.moveTo(points[0].x(), height - padding)
        for point in points:
            area.lineTo(point)
        area.lineTo(points[-1].x(), height - padding)
        area.closeSubpath()

        gradient = QLinearGradient(0, 0, 0, height)
        top = QColor(self._colour)
        top.setAlpha(70)
        bottom = QColor(self._colour)
        bottom.setAlpha(0)
        gradient.setColorAt(0.0, top)
        gradient.setColorAt(1.0, bottom)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(gradient))
        painter.drawPath(area)

        line = QPainterPath()
        line.moveTo(points[0])
        for point in points[1:]:
            line.lineTo(point)
        pen = QPen(self._colour, 1.8)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(line)
        painter.end()


class MetricTile(QWidget):
    """Stacked label/value pair."""

    def __init__(
        self,
        label: str,
        value: str = "—",
        *,
        parent: QWidget | None = None,
        value_colour: str | None = None,
    ) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self._label = QLabel(label.upper(), self)
        self._label.setObjectName("MetricLabel")
        self._value = QLabel(value, self)
        self._value.setObjectName("MetricValue")
        if value_colour:
            self._value.setStyleSheet(f"color: {value_colour};")
        layout.addWidget(self._label)
        layout.addWidget(self._value)

    def set_label(self, text: str) -> None:
        self._label.setText(text)

    def set_value(self, value: str, colour: str | None = None) -> None:
        self._value.setText(value)
        if colour:
            self._value.setStyleSheet(f"color: {colour};")


class KeyValueRow(QWidget):
    """Label on the left, value on the right (diagnostics/settings)."""

    def __init__(self, label: str, value: str = "—", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self._label = QLabel(label, self)
        self._label.setObjectName("Muted")
        self._value = QLabel(value, self)
        self._value.setObjectName("Mono")
        self._value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._label)
        layout.addStretch(1)
        layout.addWidget(self._value)

    def set_label(self, text: str) -> None:
        self._label.setText(text)

    def set_value(self, value: str, colour: str | None = None) -> None:
        self._value.setText(value)
        self._value.setStyleSheet(f"color: {colour};" if colour else "")


class BarCompare(QWidget):
    """Horizontal bar comparison used by the performance page."""

    def __init__(
        self,
        rows: Sequence[tuple[str, float | None, int]] | None = None,
        *,
        parent: QWidget | None = None,
        colour: str = COLORS["accent"],
        reference: float | None = None,
    ) -> None:
        super().__init__(parent)
        self._rows = list(rows or [])
        self._colour = QColor(colour)
        self._reference = reference
        self.setMinimumHeight(120)

    def set_rows(self, rows: Sequence[tuple[str, float | None, int]], reference: float | None = None) -> None:
        self._rows = list(rows)
        if reference is not None:
            self._reference = reference
        self.setMinimumHeight(max(90, 26 * max(1, len(self._rows))))
        self.update()

    def paintEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        width = self.width()
        height = self.height()
        if not self._rows:
            painter.setPen(QPen(QColor(COLORS["text_dim"])))
            painter.drawText(
                QRectF(0, 0, width, height), Qt.AlignmentFlag.AlignCenter, "no resolved outcomes yet"
            )
            painter.end()
            return
        label_width = min(160, int(width * 0.28))
        value_width = 92
        bar_width = max(40, width - label_width - value_width - 12)
        row_height = height / len(self._rows)
        font = QFont(self.font())
        font.setPointSizeF(max(7.5, font.pointSizeF() - 0.5))
        painter.setFont(font)
        metrics = QFontMetrics(font)

        for index, (label, value, sample) in enumerate(self._rows):
            top = index * row_height
            centre_y = top + row_height / 2
            painter.setPen(QPen(QColor(COLORS["text_muted"])))
            painter.drawText(
                QRectF(0, top, label_width - 8, row_height),
                int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                metrics.elidedText(label, Qt.TextElideMode.ElideRight, label_width - 10),
            )
            track = QRectF(label_width, centre_y - 6, bar_width, 12)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(COLORS["bg_alt"])))
            painter.drawRoundedRect(track, 6, 6)
            fraction = 0.0 if value is None else max(0.0, min(1.0, float(value)))
            fill = QRectF(track)
            fill.setWidth(max(2.0, bar_width * fraction))
            painter.setBrush(QBrush(self._colour))
            painter.drawRoundedRect(fill, 6, 6)
            if self._reference is not None:
                ref_x = label_width + bar_width * max(0.0, min(1.0, self._reference))
                pen = QPen(QColor(COLORS["warning"]), 1)
                pen.setStyle(Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.drawLine(QPointF(ref_x, track.top() - 3), QPointF(ref_x, track.bottom() + 3))
            painter.setPen(QPen(QColor(COLORS["text"])))
            text = "—" if value is None else f"{value * 100:.1f}%"
            painter.drawText(
                QRectF(label_width + bar_width + 8, top, value_width, row_height),
                int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight),
                f"{text}  ({sample})",
            )
        painter.end()


class CandleStrip(QWidget):
    """Tiny candle chart for the pair cards."""

    def __init__(
        self,
        bars: Sequence[tuple[float, float, float, float]] | None = None,
        *,
        parent: QWidget | None = None,
        height: int = 54,
    ) -> None:
        super().__init__(parent)
        self._bars = list(bars or [])
        self.setMinimumHeight(height)

    def set_bars(self, bars: Sequence[tuple[float, float, float, float]]) -> None:
        self._bars = list(bars)
        self.update()

    def paintEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        width, height = self.width(), self.height()
        painter.fillRect(0, 0, width, height, QColor(COLORS["bg_alt"]))
        if not self._bars:
            painter.end()
            return
        values = [high for _, high, _, _ in self._bars] + [low for _, _, low, _ in self._bars]
        low, high = min(values), max(values)
        span = high - low or 1.0
        padding = 4.0
        slot = (width - padding * 2) / len(self._bars)
        body_width = max(1.5, slot * 0.55)

        def y_of(price: float) -> float:
            return padding + (height - padding * 2) * (1 - (price - low) / span)

        for index, (open_price, high_price, low_price, close_price) in enumerate(self._bars):
            centre_x = padding + slot * (index + 0.5)
            rising = close_price >= open_price
            colour = QColor(COLORS["call"] if rising else COLORS["put"])
            painter.setPen(QPen(colour, 1))
            painter.drawLine(QPointF(centre_x, y_of(high_price)), QPointF(centre_x, y_of(low_price)))
            top = y_of(max(open_price, close_price))
            bottom = y_of(min(open_price, close_price))
            painter.setBrush(QBrush(colour))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRect(QRectF(centre_x - body_width / 2, top, body_width, max(1.0, bottom - top)))
        painter.end()
