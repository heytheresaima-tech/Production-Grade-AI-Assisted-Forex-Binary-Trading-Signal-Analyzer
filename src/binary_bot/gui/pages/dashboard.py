"""Main dashboard: health, five pair cards, live feed and suppression reasons."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from binary_bot.gui.components.pair_card import PairCard
from binary_bot.gui.components.signal_table import SignalTableModel, configure_columns
from binary_bot.gui.theme.theme import COLORS
from binary_bot.gui.widgets import Card, MetricTile, clear_layout, format_pct
from binary_bot.utils.timeutil import to_local


class DashboardPage(QWidget):
    """Default landing page."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        outer.addWidget(self.scroll)
        content = QWidget(self.scroll)
        self.scroll.setWidget(content)
        self.layout_ = QVBoxLayout(content)
        self.layout_.setContentsMargins(18, 16, 18, 18)
        self.layout_.setSpacing(14)

        self.banner = QLabel("", content)
        self.banner.setObjectName("Banner")
        self.banner.setWordWrap(True)
        self.banner.setVisible(False)
        self.layout_.addWidget(self.banner)

        self.error_banner = QLabel("", content)
        self.error_banner.setObjectName("ErrorBanner")
        self.error_banner.setWordWrap(True)
        self.error_banner.setVisible(False)
        self.layout_.addWidget(self.error_banner)

        self.overview = Card(
            "Session overview", "Real counts from the local database — no sample data", parent=content
        )
        tiles = QHBoxLayout()
        tiles.setSpacing(22)
        self.tile_today = MetricTile("signals today", "0")
        self.tile_total = MetricTile("total signals", "0")
        self.tile_winrate = MetricTile("resolved win rate", "—")
        self.tile_pending = MetricTile("pending outcomes", "0")
        self.tile_latency = MetricTile("latency p95", "—")
        self.tile_health = MetricTile("system health", "—")
        for tile in (
            self.tile_today,
            self.tile_total,
            self.tile_winrate,
            self.tile_pending,
            self.tile_latency,
            self.tile_health,
        ):
            tiles.addWidget(tile)
        tiles.addStretch(1)
        self.overview.body.addLayout(tiles)
        self.layout_.addWidget(self.overview)

        self.pairs_card = Card("Monitored pairs", "Live state per symbol", parent=content)
        self.pairs_grid = QGridLayout()
        self.pairs_grid.setHorizontalSpacing(12)
        self.pairs_grid.setVerticalSpacing(12)
        self.pairs_card.body.addLayout(self.pairs_grid)
        self.layout_.addWidget(self.pairs_card)
        self._pair_cards: dict[str, PairCard] = {}
        self._pair_order: list[str] = []
        self._columns = 3

        feed_row = QHBoxLayout()
        feed_row.setSpacing(12)
        self.feed_card = Card("Live signal feed", "Published this session", parent=content)
        self.feed_model = SignalTableModel([])
        self.feed_view = QTableView(self.feed_card)
        self.feed_view.setModel(self.feed_model)
        self.feed_view.verticalHeader().setVisible(False)
        self.feed_view.setAlternatingRowColors(True)
        self.feed_view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.feed_view.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.feed_view.setShowGrid(False)
        self.feed_view.horizontalHeader().setStretchLastSection(True)
        self.feed_view.setMinimumHeight(220)
        configure_columns(self.feed_view)
        self.feed_view.setColumnHidden(8, True)
        self.feed_card.body.addWidget(self.feed_view)
        self.empty_feed = QLabel("No signals published yet this session.", self.feed_card)
        self.empty_feed.setObjectName("Dim")
        self.empty_feed.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.feed_card.body.addWidget(self.empty_feed)
        feed_row.addWidget(self.feed_card, 3)

        self.suppression_card = Card("Why no signal?", "Most recent suppression per pair", parent=content)
        self.suppression_box = QVBoxLayout()
        self.suppression_box.setSpacing(6)
        self.suppression_card.body.addLayout(self.suppression_box)
        self.suppression_card.body.addStretch(1)
        feed_row.addWidget(self.suppression_card, 2)
        self.layout_.addLayout(feed_row)
        self.layout_.addStretch(1)

        self._suppression_labels: dict[str, QLabel] = {}
        self._signal_rows: list[Any] = []

    # ----------------------------------------------------------------- update
    def update_snapshot(self, snapshot: dict[str, Any]) -> None:
        monitor = snapshot.get("monitor", {})
        metrics = snapshot.get("metrics", {})
        data_mode = snapshot.get("data_mode")
        paused = monitor.get("paused_reason")

        if data_mode == "replay":
            dataset = monitor.get("replay") or {}
            self.banner.setText(
                "REPLAY MODE — historical dataset playback. These are not live market prices and "
                "signals are stored separately from live statistics. "
                f"Dataset: {dataset.get('path', 'n/a')}"
            )
            self.banner.setVisible(True)
        elif paused:
            self.banner.setText(f"Signal eligibility suspended — {paused}")
            self.banner.setVisible(True)
        else:
            self.banner.setVisible(False)

        health = snapshot.get("health", {})
        if health.get("overall") in ("error", "degraded"):
            self.error_banner.setText(f"{health.get('overall', '').upper()}: {health.get('detail', '')}")
            self.error_banner.setVisible(True)
        else:
            self.error_banner.setVisible(False)

        stats = snapshot.get("dashboard") or {}
        self.tile_today.set_label(
            "session signals" if stats.get("today_scope") == "session" else "signals today"
        )
        self.tile_today.set_value(str(stats.get("today_signals", 0)))
        self.tile_total.set_value(
            str(
                stats.get("wins", 0)
                + stats.get("losses", 0)
                + stats.get("ties", 0)
                + stats.get("unresolved", 0)
            )
        )
        win_rate = stats.get("win_rate")
        self.tile_winrate.set_value(
            format_pct(win_rate) if win_rate is not None else "—",
            COLORS["call"]
            if win_rate and win_rate > stats.get("breakeven_win_rate", 0.54)
            else COLORS["text"],
        )
        self.tile_pending.set_value(str(stats.get("unresolved", 0)))
        latency = metrics.get("publication_latency", {})
        p95 = latency.get("p95_s")
        self.tile_latency.set_value(f"{p95 * 1000:.0f} ms" if p95 else "—")
        overall = health.get("overall", "unknown")
        colour = {"ok": COLORS["call"], "degraded": COLORS["warning"], "error": COLORS["danger"]}.get(
            overall, COLORS["neutral"]
        )
        self.tile_health.set_value(overall.upper(), colour)

        symbols: dict[str, Any] = monitor.get("symbols", {})
        self._ensure_pair_cards(list(symbols))
        for symbol, data in symbols.items():
            card = self._pair_cards.get(symbol)
            if card is not None:
                card.update_state(data, to_local=to_local)

        scheduler = monitor.get("scheduler", {})
        if scheduler.get("degraded"):
            self.pairs_card.set_subtitle(
                "Scheduler degraded — at least one pair is not producing fresh candles"
            )
        else:
            self.pairs_card.set_subtitle("Live state per symbol")

        self._update_suppressions(symbols)
        self._refresh_feed(snapshot)

    def _ensure_pair_cards(self, symbols: list[str]) -> None:
        if symbols == self._pair_order:
            return
        for card in self._pair_cards.values():
            card.setParent(None)
            card.deleteLater()
        self._pair_cards.clear()
        clear_layout(self.pairs_grid)
        self._pair_order = symbols
        for index, symbol in enumerate(symbols):
            card = PairCard(symbol, parent=self.pairs_card)
            self._pair_cards[symbol] = card
            self._place_card(card, index)

    def _place_card(self, card: PairCard, index: int) -> None:
        row, column = divmod(index, self._columns)
        self.pairs_grid.addWidget(card, row, column)

    def resizeEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        width = self.width()
        columns = 3 if width >= 1260 else (2 if width >= 880 else 1)
        if columns != self._columns:
            self._columns = columns
            for index, card in enumerate(self._pair_cards.values()):
                self._place_card(card, index)

    def _update_suppressions(self, symbols: dict[str, Any]) -> None:
        for symbol, data in symbols.items():
            if symbol not in self._suppression_labels:
                label = QLabel("—", self.suppression_card)
                label.setWordWrap(True)
                label.setObjectName("Muted")
                row = QHBoxLayout()
                row.setSpacing(8)
                name = QLabel(symbol, self.suppression_card)
                name.setObjectName("Mono")
                name.setFixedWidth(64)
                row.addWidget(name)
                row.addWidget(label, 1)
                container = QWidget(self.suppression_card)
                container.setLayout(row)
                self.suppression_box.addWidget(container)
                self._suppression_labels[symbol] = label
            suppression = data.get("last_suppression")
            label = self._suppression_labels[symbol]
            if suppression:
                label.setText(str(suppression.get("message") or suppression.get("reason")))
                label.setStyleSheet(f"color: {COLORS['text_muted']};")
            elif data.get("candidate"):
                label.setText("candidate prepared")
                label.setStyleSheet(f"color: {COLORS['accent']};")
            else:
                label.setText("awaiting data")
                label.setStyleSheet(f"color: {COLORS['text_dim']};")

    def _refresh_feed(self, snapshot: dict[str, Any]) -> None:
        signals = snapshot.get("recent_signals")
        if signals is None:
            return
        self.feed_model.set_rows(signals)
        self.empty_feed.setVisible(not signals)

    def add_signal(self, signal: Any) -> None:
        self.feed_model.append_row(signal, max_rows=200)
        self.empty_feed.setVisible(False)
