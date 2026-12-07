"""Performance dashboard: computed statistics only."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from binary_bot.gui.theme.theme import COLORS
from binary_bot.gui.widgets import BarCompare, Card, MetricTile, format_pct


class PerformancePage(QWidget):
    """Win rates with confidence intervals, break-even and calibration."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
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

        tiles_card = Card(
            "Reference-feed performance", "Outcomes measured on the MT5 feed, not on a binary platform"
        )
        tiles = QHBoxLayout()
        tiles.setSpacing(24)
        self.tile_total = MetricTile("published signals", "0")
        self.tile_resolved = MetricTile("resolved", "0")
        self.tile_winrate = MetricTile("win rate", "—")
        self.tile_ci = MetricTile("95% interval", "—")
        self.tile_breakeven = MetricTile("break-even", "—")
        self.tile_edge = MetricTile("edge vs break-even", "—")
        self.tile_streak = MetricTile("max losing streak", "0")
        for tile in (
            self.tile_total,
            self.tile_resolved,
            self.tile_winrate,
            self.tile_ci,
            self.tile_breakeven,
            self.tile_edge,
            self.tile_streak,
        ):
            tiles.addWidget(tile)
        tiles.addStretch(1)
        tiles_card.body.addLayout(tiles)
        layout.addWidget(tiles_card)

        self.disclaimer = QLabel("", content)
        self.disclaimer.setWordWrap(True)
        self.disclaimer.setObjectName("Banner")
        layout.addWidget(self.disclaimer)

        grid = QGridLayout()
        grid.setSpacing(12)
        self.strategy_card = Card("Win rate by strategy", "Sample size in parentheses")
        self.strategy_bars = BarCompare([], reference=None)
        self.strategy_card.body.addWidget(self.strategy_bars)
        grid.addWidget(self.strategy_card, 0, 0)
        self.symbol_card = Card("Win rate by pair", "Sample size in parentheses")
        self.symbol_bars = BarCompare([], reference=None)
        self.symbol_card.body.addWidget(self.symbol_bars)
        grid.addWidget(self.symbol_card, 0, 1)
        self.regime_card = Card("Win rate by regime", "Regime-conditioned outcomes")
        self.regime_bars = BarCompare([], reference=None)
        self.regime_card.body.addWidget(self.regime_bars)
        grid.addWidget(self.regime_card, 1, 0)
        self.calibration_card = Card(
            "Strength calibration", "Research-based strength score, not a probability"
        )
        self.calibration_box = QVBoxLayout()
        self.calibration_card.body.addLayout(self.calibration_box)
        grid.addWidget(self.calibration_card, 1, 1)
        layout.addLayout(grid)
        layout.addStretch(1)
        self._calibration_labels: list[QLabel] = []

    def update_snapshot(self, snapshot: dict[str, Any]) -> None:
        performance = snapshot.get("performance") or {}
        total = int(performance.get("total_signals") or 0)
        resolved = int(performance.get("resolved") or 0)
        win_rate = performance.get("win_rate")
        breakeven = float(performance.get("breakeven_win_rate") or 0.0)
        self.tile_total.set_value(str(total))
        self.tile_resolved.set_value(str(resolved))
        self.tile_winrate.set_value(
            format_pct(win_rate) if win_rate is not None else "—",
            COLORS["call"] if win_rate and win_rate > breakeven else COLORS["warning"] if win_rate else None,
        )
        interval = performance.get("win_rate_ci")
        self.tile_ci.set_value(f"{interval[0] * 100:.1f}–{interval[1] * 100:.1f}%" if interval else "—")
        self.tile_breakeven.set_value(format_pct(breakeven))
        edge = performance.get("edge")
        self.tile_edge.set_value(
            f"{edge * 100:+.1f} pp" if edge is not None else "—",
            COLORS["call"]
            if edge is not None and edge > 0
            else COLORS["warning"]
            if edge is not None
            else None,
        )
        self.tile_streak.set_value(str(performance.get("max_losing_streak") or 0))

        meaningful = bool(performance.get("statistically_meaningful"))
        sample = int(performance.get("min_sample") or 100)
        if resolved == 0:
            self.disclaimer.setText(
                "No resolved outcomes yet. Signals are evaluated on the MT5 reference feed one minute "
                "after publication; statistics appear here as soon as outcomes are recorded. "
                "No performance claim is made while the sample is empty."
            )
        elif not meaningful:
            self.disclaimer.setText(
                f"Sample too small for conclusions ({resolved} resolved; {sample} required). "
                "The interval above shows how uncertain a win rate is at this sample size. "
                "Break-even assumes the configured payout ratio and ignores platform differences."
            )
        else:
            self.disclaimer.setText(
                "Win rate uses the MT5 reference feed and excludes ties. Binary-platform prices, payouts "
                "and execution may differ, so these numbers describe the signal reference feed only. "
                "Break-even = 1 / (1 + payout ratio)."
            )

        self.strategy_bars.set_rows(
            [
                (key, entry.get("win_rate"), entry.get("signals", 0))
                for key, entry in (performance.get("by_strategy") or {}).items()
            ],
            reference=breakeven,
        )
        self.symbol_bars.set_rows(
            [
                (key, entry.get("win_rate"), entry.get("signals", 0))
                for key, entry in (performance.get("by_symbol") or {}).items()
            ],
            reference=breakeven,
        )
        self.regime_bars.set_rows(
            [
                (key.replace("_", " "), entry.get("win_rate"), entry.get("signals", 0))
                for key, entry in (performance.get("by_regime") or {}).items()
            ],
            reference=breakeven,
        )
        self._update_calibration(performance.get("calibration") or [])

    def _update_calibration(self, buckets: list[dict[str, Any]]) -> None:
        while len(self._calibration_labels) < len(buckets):
            label = QLabel("", self.calibration_card)
            label.setObjectName("Mono")
            label.setWordWrap(True)
            label.setAlignment(Qt.AlignmentFlag.AlignLeft)
            self.calibration_box.addWidget(label)
            self._calibration_labels.append(label)
        for index, label in enumerate(self._calibration_labels):
            if index < len(buckets):
                bucket = buckets[index]
                rate = bucket.get("win_rate")
                label.setText(
                    f"{bucket.get('range')}: {bucket.get('signals')} signal(s), "
                    f"win rate {format_pct(rate) if rate is not None else '—'}"
                )
                label.setVisible(True)
            else:
                label.setVisible(False)
        if not buckets:
            if not self._calibration_labels:
                label = QLabel("No resolved signals to calibrate yet.", self.calibration_card)
                label.setObjectName("Dim")
                self.calibration_box.addWidget(label)
                self._calibration_labels.append(label)
            else:
                self._calibration_labels[0].setText("No resolved signals to calibrate yet.")
                self._calibration_labels[0].setVisible(True)
