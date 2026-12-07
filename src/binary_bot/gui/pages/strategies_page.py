"""Strategy monitor: per-engine state, latest verdicts and abstain reasons."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from binary_bot.gui.theme.theme import COLORS
from binary_bot.gui.widgets import Badge, Card, clear_layout


class StrategiesPage(QWidget):
    """Shows the five engines independently."""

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
        self.layout_ = QVBoxLayout(content)
        self.layout_.setContentsMargins(18, 16, 18, 18)
        self.layout_.setSpacing(12)

        note = QLabel(
            "Signals require independent agreement between engines. A research-only engine "
            "can never authorise a signal on its own.",
            content,
        )
        note.setObjectName("Dim")
        note.setWordWrap(True)
        self.layout_.addWidget(note)

        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(12)
        self.layout_.addLayout(self.grid)
        self.layout_.addStretch(1)
        self._cards: dict[str, dict[str, Any]] = {}
        self._build_cards()

    def _build_cards(self) -> None:
        for index, meta in enumerate(self.app.catalog()):
            card = Card(meta["display_name"], meta["strategy_id"], padding=14)
            badge = Badge("DISABLED", "neutral")
            card.add_header_widget(badge)
            summary = QLabel(meta["summary"], card)
            summary.setObjectName("Muted")
            summary.setWordWrap(True)
            card.body.addWidget(summary)
            status_row = QHBoxLayout()
            status_row.setSpacing(8)
            status_label = QLabel("", card)
            status_label.setObjectName("Dim")
            status_row.addWidget(status_label)
            status_row.addStretch(1)
            validation = QLabel(
                "Production" if meta["production_ready"] else "Research only — not in the validated set",
                card,
            )
            validation.setObjectName("Dim")
            status_row.addWidget(validation)
            card.body.addLayout(status_row)
            rows_box = QVBoxLayout()
            rows_box.setSpacing(4)
            card.body.addLayout(rows_box)
            self._cards[meta["strategy_id"]] = {
                "card": card,
                "badge": badge,
                "status": status_label,
                "rows": rows_box,
                "meta": meta,
            }
            row, column = divmod(index, 2)
            self.grid.addWidget(card, row, column)
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1)

    def update_snapshot(self, snapshot: dict[str, Any]) -> None:
        enabled = set(snapshot.get("settings_summary", {}).get("enabled_strategies", []))
        symbols: dict[str, Any] = snapshot.get("monitor", {}).get("symbols", {})
        signature = (
            tuple(sorted(enabled)),
            tuple((symbol, data.get("evaluations")) for symbol, data in sorted(symbols.items())),
        )
        if signature == getattr(self, "_signature", None) and getattr(self, "_built", False):
            return
        self._signature = signature
        self._built = True
        for strategy_id, widgets in self._cards.items():
            is_enabled = strategy_id in enabled
            widgets["badge"].set_state(
                "ACTIVE" if is_enabled else "DISABLED", "ok" if is_enabled else "neutral"
            )
            widgets["status"].setText(
                "Evaluating on every completed M1 candle" if is_enabled else "Not evaluated"
            )
            clear_layout(widgets["rows"])
            for symbol, data in symbols.items():
                evaluation = next(
                    (item for item in data.get("evaluations", []) if item.get("strategy") == strategy_id),
                    None,
                )
                line = QLabel(self._format_line(symbol, evaluation), widgets["card"])
                line.setTextFormat(Qt.TextFormat.RichText)
                line.setWordWrap(True)
                widgets["rows"].addWidget(line)

    @staticmethod
    def _format_line(symbol: str, evaluation: dict[str, Any] | None) -> str:
        if evaluation is None:
            return f"<span style='color:{COLORS['text_dim']}'>{symbol}: awaiting evaluation</span>"
        direction = evaluation.get("direction", "NEUTRAL")
        colour = (
            COLORS["call"]
            if direction == "CALL"
            else COLORS["put"]
            if direction == "PUT"
            else COLORS["text_dim"]
        )
        strength = float(evaluation.get("strength") or 0.0)
        reason = evaluation.get("abstain_reason") or (evaluation.get("reasons") or ["—"])[0]
        return (
            f"<span style='color:{COLORS['text_muted']}'>{symbol}</span>&nbsp;&nbsp;"
            f"<span style='color:{colour}; font-weight:600'>{direction}</span>"
            f"<span style='color:{COLORS['text_dim']}'>&nbsp;&nbsp;{strength:.2f}</span>"
            f"<span style='color:{COLORS['text_dim']}'>&nbsp;—&nbsp;{reason}</span>"
        )
