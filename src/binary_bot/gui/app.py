"""Main window: sidebar navigation, header, page stack and refresh loop."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QCloseEvent, QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from binary_bot import APP_NAME, display_version
from binary_bot.gui.bridge import QtBridge
from binary_bot.gui.pages.dashboard import DashboardPage
from binary_bot.gui.pages.diagnostics_page import DiagnosticsPage
from binary_bot.gui.pages.logs_page import LogsPage
from binary_bot.gui.pages.performance_page import PerformancePage
from binary_bot.gui.pages.settings_page import SettingsPage
from binary_bot.gui.pages.signals_page import SignalsPage
from binary_bot.gui.pages.strategies_page import StrategiesPage
from binary_bot.gui.theme.theme import COLORS, build_stylesheet
from binary_bot.gui.widgets import Badge, StatusDot
from binary_bot.utils.logging import get_logger

NAV_ITEMS: tuple[tuple[str, str], ...] = (
    ("Dashboard", "Real-time monitoring across five pairs"),
    ("Signals", "Published signal history and evidence"),
    ("Strategies", "Five independent engines"),
    ("Performance", "Reference-feed statistics"),
    ("Diagnostics", "MT5, timing and scheduler health"),
    ("Settings", "Validated configuration"),
    ("Logs", "Structured application log"),
)


class MainWindow(QMainWindow):
    """The application shell."""

    def __init__(self, application: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.app = application
        self._log = get_logger("gui")
        self.setWindowTitle(f"{APP_NAME} — Forex binary signal analyzer  {display_version()}")
        self.setMinimumSize(QSize(1180, 760))
        self.resize(1640, 980)
        self.setStyleSheet(build_stylesheet(application.settings.gui.font_scale))

        root = QWidget(self)
        root.setObjectName("Root")
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_sidebar())

        right = QWidget(root)
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)
        right_layout.addWidget(self._build_header())
        self.stack = QStackedWidget(right)
        right_layout.addWidget(self.stack, 1)
        self.pages: list[QWidget] = [
            DashboardPage(self.stack),
            SignalsPage(application, self.stack),
            StrategiesPage(application, self.stack),
            PerformancePage(self.stack),
            DiagnosticsPage(application, self.stack),
            SettingsPage(application, self.stack),
            LogsPage(application, self.stack),
        ]
        for page in self.pages:
            self.stack.addWidget(page)
        layout.addWidget(right, 1)

        self.dashboard: DashboardPage = self.pages[0]  # type: ignore[assignment]
        self.nav.currentRowChanged.connect(self._change_page)
        self.nav.setCurrentRow(0)

        self.bridge = QtBridge(application.bus, self)
        self.bridge.signal_published.connect(self._on_signal)
        self.bridge.health_changed.connect(self._on_health)

        status = QStatusBar(self)
        status.setSizeGripEnabled(False)
        self.setStatusBar(status)
        self.db_label = QLabel(f"db: {application.database.path}")
        self.mode_label = QLabel("signal-only · no order execution")
        self.version_label = QLabel(display_version())
        for label in (self.db_label, self.mode_label, self.version_label):
            label.setObjectName("Dim")
        status.addWidget(self.db_label, 1)
        status.addPermanentWidget(self.mode_label)
        status.addPermanentWidget(self.version_label)

        self._timer = QTimer(self)
        self._timer.setInterval(max(200, application.settings.gui.refresh_interval_ms))
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(1000)
        self._clock_timer.timeout.connect(self._update_clock)
        self._clock_timer.start()
        self._update_clock()
        self.refresh()

    # ------------------------------------------------------------------ layout
    def _build_sidebar(self) -> QWidget:
        sidebar = QFrame(self)
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(232)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(16, 20, 16, 16)
        layout.setSpacing(14)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(6)
        mark = QLabel("◆", sidebar)
        mark.setStyleSheet(f"color: {COLORS['accent']}; font-size: 18px;")
        brand = QLabel(APP_NAME, sidebar)
        brand.setObjectName("Brand")
        brand_row.addWidget(mark)
        brand_row.addWidget(brand)
        brand_row.addStretch(1)
        layout.addLayout(brand_row)

        tagline = QLabel("Signal analyzer · M1 · MT5", sidebar)
        tagline.setObjectName("BrandVersion")
        layout.addWidget(tagline)
        layout.addSpacing(6)

        self.nav = QListWidget(sidebar)
        self.nav.setObjectName("Nav")
        self.nav.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for name, description in NAV_ITEMS:
            item = QListWidgetItem(name)
            item.setToolTip(description)
            self.nav.addItem(item)
        layout.addWidget(self.nav, 1)

        footer = QLabel(
            "Signals are informational.\nNo trades are executed.",
            sidebar,
        )
        footer.setObjectName("BrandVersion")
        footer.setWordWrap(True)
        layout.addWidget(footer)
        return sidebar

    def _build_header(self) -> QWidget:
        header = QFrame(self)
        header.setObjectName("Header")
        header.setFixedHeight(76)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(22, 12, 22, 12)
        layout.setSpacing(14)

        title_column = QVBoxLayout()
        title_column.setSpacing(2)
        self.header_title = QLabel(NAV_ITEMS[0][0], header)
        self.header_title.setObjectName("HeaderTitle")
        self.header_subtitle = QLabel(NAV_ITEMS[0][1], header)
        self.header_subtitle.setObjectName("HeaderSubtitle")
        title_column.addWidget(self.header_title)
        title_column.addWidget(self.header_subtitle)
        layout.addLayout(title_column)
        layout.addStretch(1)

        self.mode_badge = Badge("MT5", "info")
        self.mt5_dot = StatusDot(COLORS["neutral"])
        self.mt5_label = QLabel("Connecting…", header)
        self.mt5_label.setObjectName("Muted")
        self.health_dot = StatusDot(COLORS["neutral"])
        self.health_label = QLabel("Health", header)
        self.health_label.setObjectName("Muted")

        layout.addWidget(self.mode_badge)
        layout.addSpacing(6)
        layout.addWidget(self.mt5_dot)
        layout.addWidget(self.mt5_label)
        layout.addSpacing(10)
        layout.addWidget(self.health_dot)
        layout.addWidget(self.health_label)

        clock_column = QVBoxLayout()
        clock_column.setSpacing(0)
        clock_column.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.clock_label = QLabel("--:--:--", header)
        self.clock_label.setObjectName("Clock")
        clock_label_font = QFont(self.clock_label.font())
        clock_label_font.setPointSizeF(clock_label_font.pointSizeF() + 2)
        clock_label_font.setBold(True)
        self.clock_label.setFont(clock_label_font)
        self.clock_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.utc_label = QLabel("local / UTC —", header)
        self.utc_label.setObjectName("UtcLabel")
        self.utc_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        clock_column.addWidget(self.clock_label)
        clock_column.addWidget(self.utc_label)
        layout.addSpacing(10)
        layout.addLayout(clock_column)
        return header

    # ----------------------------------------------------------------- actions
    @staticmethod
    def page_names() -> tuple[str, ...]:
        """Stable page identifiers (used by the screenshot harness)."""
        return tuple(name.lower() for name, _ in NAV_ITEMS)

    def show_page(self, index: int) -> None:
        """Select a page by stack index (used by the screenshot harness)."""
        if 0 <= index < len(self.pages):
            self.nav.setCurrentRow(index)
            self._change_page(index)

    def _change_page(self, index: int) -> None:
        if 0 <= index < len(self.pages):
            self.stack.setCurrentIndex(index)
            self.header_title.setText(NAV_ITEMS[index][0])
            self.header_subtitle.setText(NAV_ITEMS[index][1])
            self.refresh()

    def _update_clock(self) -> None:
        from datetime import UTC, datetime

        now = datetime.now(tz=UTC)
        self.clock_label.setText(now.astimezone().strftime("%H:%M:%S"))
        self.utc_label.setText(f"local  ·  {now:%H:%M:%S} UTC")

    def refresh(self) -> None:
        try:
            snapshot = self.app.snapshot()
        except Exception:
            self._log.exception("snapshot failed")
            return
        self._update_header(snapshot)
        current = self.stack.currentWidget()
        if hasattr(current, "update_snapshot"):
            try:
                current.update_snapshot(snapshot)
            except Exception:
                self._log.exception("page update failed")

    def _update_header(self, snapshot: dict[str, Any]) -> None:
        mode = snapshot.get("data_mode", "mt5")
        if mode == "replay":
            self.mode_badge.set_state("REPLAY", "warning")
        else:
            self.mode_badge.set_state("MT5 LIVE", "info")
        monitor = snapshot.get("monitor", {})
        source = monitor.get("source", {})
        state = str(source.get("state", "unknown"))
        state_label = str(source.get("state_label", state))
        connected = state in ("connected", "symbols_missing")
        self.mt5_dot.set_colour(COLORS["call"] if connected else COLORS["warning"])
        self.mt5_label.setText(state_label)
        health = snapshot.get("health", {})
        overall = str(health.get("overall", "unknown"))
        colour = {"ok": COLORS["call"], "degraded": COLORS["warning"], "error": COLORS["danger"]}.get(
            overall, COLORS["neutral"]
        )
        self.health_dot.set_colour(colour)
        self.health_label.setText(f"Health: {overall}")
        # The paused reason is shown on the dashboard banner; a transient
        # status-bar message would overlap the permanent disclaimer there.
        self.statusBar().clearMessage()

    def _on_signal(self, signal: Any) -> None:
        if signal is None:
            return
        self.dashboard.add_signal(signal)

    def _on_health(self, _status: Any) -> None:
        self.refresh()

    # ------------------------------------------------------------------- close
    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt API
        if self.app.settings.gui.confirm_on_exit:
            response = QMessageBox.question(
                self,
                "Exit Binary Bot",
                "Stop market monitoring and close Binary Bot?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if response != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self._timer.stop()
        self._clock_timer.stop()
        self.bridge.detach()
        try:
            self.app.stop()
        except Exception:
            self._log.exception("application shutdown failed")
        event.accept()

    def paintEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        super().paintEvent(event)
