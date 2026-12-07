"""Per-symbol monitoring card."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from binary_bot.gui.theme.theme import COLORS
from binary_bot.gui.widgets import Badge, CandleStrip, Card, MetricTile, StatusDot, format_price

REGIME_COLOURS = {
    "trending_up": COLORS["call"],
    "trending_down": COLORS["put"],
    "ranging": COLORS["accent"],
    "volatility_expansion": COLORS["warning"],
    "volatility_contraction": COLORS["neutral"],
    "abnormal": COLORS["danger"],
    "unsuitable": COLORS["danger"],
}


class PairCard(Card):
    """Shows live state for one symbol."""

    def __init__(self, symbol: str, parent: QWidget | None = None) -> None:
        super().__init__("", "", parent=parent, padding=14)
        self.symbol = symbol
        self.setMinimumWidth(300)
        self.title_label.setVisible(False)
        self.subtitle_label.setVisible(False)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.dot = StatusDot(COLORS["neutral"])
        self.symbol_label = QLabel(symbol, self)
        self.symbol_label.setObjectName("PairSymbol")
        self.broker_label = QLabel("—", self)
        self.broker_label.setObjectName("Dim")
        self.direction_badge = Badge("NO SIGNAL", "neutral")
        top.addWidget(self.dot)
        top.addWidget(self.symbol_label)
        top.addWidget(self.broker_label)
        top.addStretch(1)
        top.addWidget(self.direction_badge)
        self.body.addLayout(top)

        price_row = QHBoxLayout()
        price_column = QVBoxLayout()
        price_column.setSpacing(0)
        self.price_label = QLabel("—", self)
        self.price_label.setObjectName("PairPrice")
        self.spread_label = QLabel("spread —", self)
        self.spread_label.setObjectName("Dim")
        price_column.addWidget(self.price_label)
        price_column.addWidget(self.spread_label)
        price_row.addLayout(price_column)
        price_row.addStretch(1)
        regime_column = QVBoxLayout()
        regime_column.setSpacing(2)
        self.regime_label = QLabel("—", self)
        self.regime_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.regime_caption = QLabel("regime", self)
        self.regime_caption.setObjectName("Dim")
        self.regime_caption.setAlignment(Qt.AlignmentFlag.AlignRight)
        regime_column.addWidget(self.regime_label)
        regime_column.addWidget(self.regime_caption)
        price_row.addLayout(regime_column)
        self.body.addLayout(price_row)

        self.spark = CandleStrip([], parent=self, height=46)
        self.body.addWidget(self.spark)

        metrics = QGridLayout()
        metrics.setHorizontalSpacing(10)
        metrics.setVerticalSpacing(4)
        self.quality_metric = MetricTile("data", "—")
        self.candle_metric = MetricTile("candle", "—")
        self.signal_metric = MetricTile("last signal", "—")
        metrics.addWidget(self.quality_metric, 0, 0)
        metrics.addWidget(self.candle_metric, 0, 1)
        metrics.addWidget(self.signal_metric, 0, 2)
        self.body.addLayout(metrics)

        self.strategy_label = QLabel("strategies: —", self)
        self.strategy_label.setObjectName("Dim")
        self.strategy_label.setWordWrap(True)
        self.body.addWidget(self.strategy_label)

        self.reason_label = QLabel("", self)
        self.reason_label.setObjectName("Dim")
        self.reason_label.setWordWrap(True)
        self.body.addWidget(self.reason_label)

    # ------------------------------------------------------------------ update
    def update_state(self, data: dict[str, Any], *, to_local=None) -> None:
        broker = data.get("broker_symbol") or "—"
        self.broker_label.setText(broker if broker != self.symbol else "")
        digits = int(data.get("digits") or 5)
        mid = data.get("mid")
        bid = data.get("bid")
        ask = data.get("ask")
        has_tick = bid is not None and ask is not None
        self.price_label.setText(format_price(mid, digits))
        if bid is not None and ask is not None:
            spread = data.get("spread_points")
            spread_text = f"{spread:.1f} pts" if spread is not None else "—"
            self.spread_label.setText(
                f"{format_price(bid, digits)} / {format_price(ask, digits)}  ·  {spread_text}"
            )
        else:
            self.spread_label.setText("no tick")

        healthy = bool(data.get("healthy"))
        issues = data.get("quality_issues") or []
        self.dot.set_colour(COLORS["call"] if healthy else COLORS["warning"])
        if healthy:
            age = data.get("tick_age_s")
            self.quality_metric.set_value("HEALTHY" if age is None else f"{age:.1f}s ago", COLORS["call"])
        else:
            first = str(issues[0]).split(":")[0] if issues else "degraded"
            self.quality_metric.set_value(first.replace("_", " ").upper(), COLORS["warning"])

        forming = data.get("forming_candle_utc")
        if forming:
            if to_local is not None:
                try:
                    from datetime import datetime

                    stamp = to_local(datetime.fromisoformat(forming))
                    self.candle_metric.set_value(stamp.strftime("%H:%M") + " open")
                except (ValueError, TypeError):
                    self.candle_metric.set_value("forming")
            else:
                self.candle_metric.set_value("forming")
        else:
            self.candle_metric.set_value("waiting")

        regime = data.get("regime")
        if regime:
            label = str(data.get("regime_label") or regime)
            colour = REGIME_COLOURS.get(str(regime), COLORS["text"])
            self.regime_label.setText(label)
            self.regime_label.setStyleSheet(f"color: {colour}; font-weight: 600;")
            tradeable = data.get("regime_tradeable")
            self.regime_caption.setText("tradeable" if tradeable else "not tradeable")
        else:
            self.regime_label.setText("—")
            self.regime_label.setStyleSheet("")
            self.regime_caption.setText("regime pending" if has_tick else "waiting for data")

        signal = data.get("last_signal")
        if signal:
            direction = signal.get("direction", "")
            self.direction_badge.set_state(direction, "call" if direction == "CALL" else "put")
            stamp = signal.get("candle_open_utc", "")
            self.signal_metric.set_value(
                f"{direction} {str(stamp)[11:16]}Z", COLORS["call"] if direction == "CALL" else COLORS["put"]
            )
        else:
            self.direction_badge.set_state("NO SIGNAL", "neutral")
            self.signal_metric.set_value("—")

        evaluations = data.get("evaluations") or []
        if evaluations:
            parts = []
            for evaluation in evaluations:
                sign = {"CALL": "▲", "PUT": "▼"}.get(evaluation.get("direction", ""), "·")
                parts.append(f"{sign}{evaluation.get('strategy', '')[:4]}")
            self.strategy_label.setText("strategies: " + "  ".join(parts))
            actionable = [e for e in evaluations if e.get("direction") in ("CALL", "PUT")]
            self.strategy_label.setStyleSheet(
                f"color: {COLORS['text_muted']};" if not actionable else f"color: {COLORS['text']};"
            )
        else:
            self.strategy_label.setText(
                "strategies: evaluating…" if has_tick else "waiting for the first quote"
            )

        suppression = data.get("last_suppression")
        candidate = data.get("candidate")
        error = data.get("error")
        if error:
            self.reason_label.setText(f"error: {error}")
            self.reason_label.setStyleSheet(f"color: {COLORS['danger']};")
        elif candidate:
            self.reason_label.setText(
                f"candidate {candidate.get('direction')} · strength {float(candidate.get('strength', 0)):.2f}"
            )
            self.reason_label.setStyleSheet(f"color: {COLORS['accent']};")
        elif suppression:
            self.reason_label.setText(f"suppressed: {suppression.get('message', suppression.get('reason'))}")
            self.reason_label.setStyleSheet(f"color: {COLORS['text_muted']};")
        else:
            self.reason_label.setText("")
            self.reason_label.setStyleSheet("")

        closes = data.get("closes") or []
        if len(closes) >= 2:
            bars = []
            for index in range(len(closes) - 1):
                open_price = closes[index]
                close_price = closes[index + 1]
                bars.append(
                    (open_price, max(open_price, close_price), min(open_price, close_price), close_price)
                )
            self.spark.set_bars(bars[-40:])
