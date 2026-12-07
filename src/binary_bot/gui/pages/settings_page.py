"""Settings editor.

Only validated, safe settings are exposed. Changes are applied live where
possible; anything structural reports that a restart is required.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from binary_bot.config.defaults import STRATEGY_IDS, STRATEGY_LABELS
from binary_bot.config.settings import Settings
from binary_bot.gui.theme.theme import COLORS
from binary_bot.gui.widgets import Card


class SettingsPage(QWidget):
    """Editable configuration with validation."""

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

        data_card = Card("Data source", "MT5 is the primary feed. Replay is for research and demos.")
        data_form = QFormLayout()
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("MetaTrader 5 (live)", "mt5")
        self.mode_combo.addItem("Replay dataset (historical)", "replay")
        self.dataset_edit = QLineEdit()
        self.dataset_edit.setPlaceholderText("Path to a CSV/Parquet dataset or a folder of CSVs")
        self.log_level = QComboBox()
        for level in ("DEBUG", "INFO", "WARNING", "ERROR"):
            self.log_level.addItem(level, level)
        self.retention_spin = QSpinBox()
        self.retention_spin.setRange(7, 3650)
        self.retention_spin.setSuffix(" days")
        data_form.addRow("Data mode (restart required)", self.mode_combo)
        data_form.addRow("Replay dataset", self.dataset_edit)
        data_form.addRow("Log level", self.log_level)
        data_form.addRow("Retention", self.retention_spin)
        data_card.body.addLayout(data_form)
        layout.addWidget(data_card)

        signal_card = Card("Signal validation", "Thresholds applied before anything is published")
        signal_form = QFormLayout()
        self.min_agree = QSpinBox()
        self.min_agree.setRange(1, 5)
        self.min_score = QDoubleSpinBox()
        self.min_score.setRange(0.0, 1.0)
        self.min_score.setSingleStep(0.05)
        self.max_conflict = QDoubleSpinBox()
        self.max_conflict.setRange(0.0, 1.0)
        self.max_conflict.setSingleStep(0.05)
        self.cooldown = QSpinBox()
        self.cooldown.setRange(0, 30)
        self.cooldown.setSuffix(" candles")
        self.max_latency = QDoubleSpinBox()
        self.max_latency.setRange(0.5, 60.0)
        self.max_latency.setSuffix(" s")
        self.max_tick_age = QDoubleSpinBox()
        self.max_tick_age.setRange(0.5, 120.0)
        self.max_tick_age.setSuffix(" s")
        self.max_spread = QSpinBox()
        self.max_spread.setRange(0, 500)
        self.max_spread.setSuffix(" pts")
        self.min_history = QSpinBox()
        self.min_history.setRange(100, 100000)
        self.min_history.setSuffix(" bars")
        for label, widget in (
            ("Minimum agreeing strategies", self.min_agree),
            ("Minimum consensus score", self.min_score),
            ("Maximum conflict ratio", self.max_conflict),
            ("Cooldown", self.cooldown),
            ("Maximum publication latency", self.max_latency),
            ("Maximum tick age", self.max_tick_age),
            ("Maximum spread (0 = off)", self.max_spread),
            ("Minimum history", self.min_history),
        ):
            signal_form.addRow(label, widget)
        signal_card.body.addLayout(signal_form)
        layout.addWidget(signal_card)

        strategy_card = Card("Strategies", "Research-only engines cannot authorise a signal alone")
        strategy_form = QFormLayout()
        self.strategy_checks: dict[str, QCheckBox] = {}
        for strategy_id in STRATEGY_IDS:
            checkbox = QCheckBox(STRATEGY_LABELS[strategy_id])
            self.strategy_checks[strategy_id] = checkbox
            strategy_form.addRow(checkbox)
        self.payout = QDoubleSpinBox()
        self.payout.setRange(0.0, 5.0)
        self.payout.setSingleStep(0.05)
        self.payout.setSuffix(" × stake")
        strategy_form.addRow("Net payout ratio (research)", self.payout)
        strategy_card.body.addLayout(strategy_form)
        layout.addWidget(strategy_card)

        button_row = QHBoxLayout()
        self.save_button = QPushButton("Save & apply")
        self.save_button.setObjectName("Primary")
        self.revert_button = QPushButton("Reload from disk")
        self.open_config_button = QPushButton("Open config folder")
        self.status = QLabel("", content)
        self.status.setWordWrap(True)
        button_row.addWidget(self.save_button)
        button_row.addWidget(self.revert_button)
        button_row.addWidget(self.open_config_button)
        button_row.addWidget(self.status, 1)
        layout.addLayout(button_row)
        layout.addStretch(1)

        self.save_button.clicked.connect(self.save)
        self.revert_button.clicked.connect(self.reload)
        self.open_config_button.clicked.connect(self._open_folder)
        self.reload()

    # -------------------------------------------------------------- load/save
    def reload(self) -> None:
        settings = self.app.settings
        index = self.mode_combo.findData(settings.app.data_mode)
        self.mode_combo.setCurrentIndex(max(0, index))
        self.dataset_edit.setText(settings.app.replay_dataset)
        self.log_level.setCurrentText(settings.app.log_level)
        self.retention_spin.setValue(settings.app.retention_days)
        self.min_agree.setValue(settings.signals.min_agreeing_strategies)
        self.min_score.setValue(settings.signals.min_consensus_score)
        self.max_conflict.setValue(settings.signals.max_conflict_ratio)
        self.cooldown.setValue(settings.signals.cooldown_candles)
        self.max_latency.setValue(settings.timing.max_publication_latency_s)
        self.max_tick_age.setValue(settings.symbols.max_tick_age_s)
        self.max_spread.setValue(settings.symbols.max_spread_points)
        self.min_history.setValue(settings.symbols.min_history_bars)
        for strategy_id, checkbox in self.strategy_checks.items():
            checkbox.setChecked(bool(getattr(settings.strategies, strategy_id)))
        self.payout.setValue(settings.research.net_payout_ratio)
        self.status.setText("")

    def collect(self) -> Settings:
        data = self.app.settings.to_dict()
        data["app"]["data_mode"] = self.mode_combo.currentData()
        data["app"]["replay_dataset"] = self.dataset_edit.text().strip()
        data["app"]["log_level"] = self.log_level.currentData()
        data["app"]["retention_days"] = self.retention_spin.value()
        data["signals"]["min_agreeing_strategies"] = self.min_agree.value()
        data["signals"]["min_consensus_score"] = self.min_score.value()
        data["signals"]["max_conflict_ratio"] = self.max_conflict.value()
        data["signals"]["cooldown_candles"] = self.cooldown.value()
        data["timing"]["max_publication_latency_s"] = self.max_latency.value()
        data["symbols"]["max_tick_age_s"] = self.max_tick_age.value()
        data["symbols"]["max_spread_points"] = self.max_spread.value()
        data["symbols"]["min_history_bars"] = self.min_history.value()
        for strategy_id, checkbox in self.strategy_checks.items():
            data["strategies"][strategy_id] = checkbox.isChecked()
        data["research"]["net_payout_ratio"] = self.payout.value()
        return Settings.model_validate(data)

    def save(self) -> None:
        try:
            new_settings = self.collect()
        except Exception as exc:
            self.status.setText(f"Invalid settings: {exc}")
            self.status.setStyleSheet(f"color: {COLORS['danger']};")
            return
        try:
            self.app.save_settings(new_settings)
            result = self.app.apply_settings(new_settings)
        except Exception as exc:
            QMessageBox.warning(self, "Settings", f"Could not apply settings: {exc}")
            return
        restart = result.get("requires_restart") or []
        if restart:
            self.status.setText("Saved. Restart required for: " + ", ".join(restart))
            self.status.setStyleSheet(f"color: {COLORS['warning']};")
        else:
            self.status.setText("Saved and applied.")
            self.status.setStyleSheet(f"color: {COLORS['call']};")

    def _open_folder(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.app.paths.config_path.parent)))
