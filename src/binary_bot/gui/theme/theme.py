"""Premium dark theme for the application.

The stylesheet is generated (rather than loaded from a .qss file) so that the
font scale from settings can be applied without string surgery at runtime, and
so a missing asset file can never leave the UI unstyled.
"""

from __future__ import annotations

from string import Template

COLORS: dict[str, str] = {
    "bg": "#0b1017",
    "bg_alt": "#0f1620",
    "surface": "#131c27",
    "surface_alt": "#182333",
    "surface_hover": "#1e2b3d",
    "border": "#233246",
    "border_strong": "#2f435c",
    "text": "#e8eef6",
    "text_muted": "#93a4b8",
    "text_dim": "#6b7d92",
    "accent": "#39d3c3",
    "accent_dim": "#1f8f85",
    "accent_soft": "rgba(57, 211, 195, 0.14)",
    "call": "#2fcf89",
    "put": "#ff5c7a",
    "warning": "#f5b454",
    "danger": "#ff6b6b",
    "neutral": "#7d8fa5",
    "grid": "#1b2635",
}

STATUS_COLORS: dict[str, str] = {
    "ok": COLORS["call"],
    "degraded": COLORS["warning"],
    "error": COLORS["danger"],
    "unknown": COLORS["neutral"],
    "connected": COLORS["call"],
    "disconnected": COLORS["danger"],
    "replay": COLORS["warning"],
}

FONT_STACK = '"Segoe UI", "Inter", "SF Pro Text", "DejaVu Sans", sans-serif'
MONO_STACK = '"Cascadia Mono", "Consolas", "JetBrains Mono", "DejaVu Sans Mono", monospace'


def font_family() -> str:
    """Qt stylesheet family string (with fallbacks)."""
    return FONT_STACK


def _stylesheet(font_size: int, mono_size: int) -> str:
    return Template(
        """
* {
    font-family: $font;
    font-size: ${font_size}px;
    color: $text;
}
QWidget#Root {
    background-color: $bg;
}
QMainWindow {
    background-color: $bg;
}
QToolTip {
    background-color: $surface_alt;
    color: $text;
    border: 1px solid $border_strong;
    padding: 6px 8px;
    border-radius: 6px;
}

/* ---------------------------------------------------------------- sidebar */
QFrame#Sidebar {
    background-color: $bg_alt;
    border-right: 1px solid $border;
}
QLabel#Brand {
    font-size: ${brand}px;
    font-weight: 700;
    letter-spacing: 0.5px;
    color: $text;
}
QLabel#BrandAccent {
    color: $accent;
    font-size: ${brand}px;
    font-weight: 700;
}
QLabel#BrandVersion {
    color: $text_dim;
    font-size: ${small}px;
}
QListWidget#Nav {
    background: transparent;
    border: none;
    outline: none;
    padding: 4px 8px;
}
QListWidget#Nav::item {
    padding: 10px 12px;
    margin: 2px 0;
    border-radius: 8px;
    color: $text_muted;
}
QListWidget#Nav::item:hover {
    background-color: $surface_hover;
    color: $text;
}
QListWidget#Nav::item:selected {
    background-color: $accent_soft;
    color: $accent;
    font-weight: 600;
}

/* ----------------------------------------------------------------- header */
QFrame#Header {
    background-color: $bg_alt;
    border-bottom: 1px solid $border;
}
QLabel#HeaderTitle {
    font-size: ${h1}px;
    font-weight: 650;
}
QLabel#HeaderSubtitle {
    color: $text_muted;
    font-size: ${small}px;
}
QLabel#Clock {
    font-family: $mono;
    font-size: ${mono_size}px;
    color: $text;
}
QLabel#UtcLabel {
    color: $text_dim;
    font-size: ${small}px;
}

/* ------------------------------------------------------------------ cards */
QFrame#Card {
    background-color: $surface;
    border: 1px solid $border;
    border-radius: 14px;
}
QFrame#Card:hover {
    border-color: $border_strong;
}
QFrame#CardHeader {
    background: transparent;
    border: none;
}
QLabel#CardTitle {
    font-size: ${h2}px;
    font-weight: 600;
}
QLabel#CardSubtitle {
    color: $text_muted;
    font-size: ${small}px;
}
QLabel#PairSymbol {
    font-size: ${pair}px;
    font-weight: 700;
    letter-spacing: 0.4px;
}
QLabel#PairPrice {
    font-family: $mono;
    font-size: ${price}px;
    font-weight: 600;
}
QLabel#Muted {
    color: $text_muted;
}
QLabel#Dim {
    color: $text_dim;
    font-size: ${small}px;
}
QLabel#Mono {
    font-family: $mono;
}
QLabel#MetricValue {
    font-family: $mono;
    font-size: ${metric}px;
    font-weight: 650;
}
QLabel#MetricLabel {
    color: $text_muted;
    font-size: ${small}px;
    text-transform: uppercase;
    letter-spacing: 0.6px;
}
QLabel#SectionLabel {
    color: $text_dim;
    font-size: ${small}px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 1px;
}
QLabel#Banner {
    background-color: rgba(245, 180, 84, 0.12);
    border: 1px solid rgba(245, 180, 84, 0.45);
    color: $warning;
    border-radius: 8px;
    padding: 8px 12px;
}
QLabel#ErrorBanner {
    background-color: rgba(255, 107, 107, 0.10);
    border: 1px solid rgba(255, 107, 107, 0.45);
    color: $danger;
    border-radius: 8px;
    padding: 8px 12px;
}

/* ----------------------------------------------------------------- badges */
QLabel#Badge {
    border-radius: 9px;
    padding: 2px 9px;
    font-size: ${small}px;
    font-weight: 600;
}
QLabel#BadgeCall {
    background-color: rgba(47, 207, 137, 0.14);
    color: $call;
    border: 1px solid rgba(47, 207, 137, 0.35);
    border-radius: 9px;
    padding: 2px 9px;
    font-weight: 700;
}
QLabel#BadgePut {
    background-color: rgba(255, 92, 122, 0.14);
    color: $put;
    border: 1px solid rgba(255, 92, 122, 0.35);
    border-radius: 9px;
    padding: 2px 9px;
    font-weight: 700;
}
QLabel#BadgeNeutral {
    background-color: rgba(125, 143, 165, 0.12);
    color: $neutral;
    border: 1px solid rgba(125, 143, 165, 0.3);
    border-radius: 9px;
    padding: 2px 9px;
}

/* ----------------------------------------------------------------- tables */
QTableView {
    background-color: $surface;
    alternate-background-color: $bg_alt;
    border: 1px solid $border;
    border-radius: 10px;
    gridline-color: $grid;
    selection-background-color: $accent_soft;
    selection-color: $text;
}
QHeaderView::section {
    background-color: $bg_alt;
    color: $text_muted;
    border: none;
    border-bottom: 1px solid $border;
    padding: 8px 10px;
    font-size: ${small}px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.5px;
}
QTableView::item {
    padding: 6px 8px;
    border-bottom: 1px solid $grid;
}
QTableView::item:selected {
    background-color: $accent_soft;
    color: $text;
}

/* ------------------------------------------------------------ inputs etc. */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QPlainTextEdit {
    background-color: $bg_alt;
    border: 1px solid $border;
    border-radius: 8px;
    padding: 7px 10px;
    selection-background-color: $accent_dim;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {
    border-color: $accent_dim;
}
QComboBox::drop-down {
    border: none;
    width: 22px;
}
QComboBox QAbstractItemView {
    background-color: $surface;
    border: 1px solid $border_strong;
    selection-background-color: $accent_soft;
    outline: none;
}
QPushButton {
    background-color: $surface_alt;
    border: 1px solid $border_strong;
    border-radius: 8px;
    padding: 8px 16px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: $surface_hover;
    border-color: $accent_dim;
}
QPushButton:pressed {
    background-color: $accent_soft;
}
QPushButton#Primary {
    background-color: $accent_dim;
    border-color: $accent;
    color: #04120f;
}
QPushButton#Primary:hover {
    background-color: $accent;
}
QPushButton#Danger {
    background-color: rgba(255, 107, 107, 0.14);
    border-color: rgba(255, 107, 107, 0.5);
    color: $danger;
}
QPushButton:disabled {
    color: $text_dim;
    background-color: $bg_alt;
    border-color: $border;
}
QCheckBox, QRadioButton {
    spacing: 8px;
}
QCheckBox::indicator, QRadioButton::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid $border_strong;
    background-color: $bg_alt;
}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {
    background-color: $accent;
    border-color: $accent;
}
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: $border_strong;
    border-radius: 5px;
    min-height: 30px;
}
QScrollBar::handle:vertical:hover {
    background: $accent_dim;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    height: 0;
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: $border_strong;
    border-radius: 5px;
    min-width: 30px;
}
QTabWidget::pane {
    border: 1px solid $border;
    border-radius: 10px;
    background-color: $surface;
}
QTabBar::tab {
    background: transparent;
    color: $text_muted;
    padding: 8px 14px;
    border-bottom: 2px solid transparent;
}
QTabBar::tab:selected {
    color: $accent;
    border-bottom: 2px solid $accent;
}
QScrollArea {
    border: none;
    background: transparent;
}
QScrollArea > QWidget > QWidget {
    background: transparent;
}
QSplitter::handle {
    background-color: $border;
}
QStatusBar {
    background-color: $bg_alt;
    border-top: 1px solid $border;
    color: $text_muted;
}
QStatusBar::item {
    border: none;
}
QDialog {
    background-color: $bg_alt;
}
QGroupBox {
    border: 1px solid $border;
    border-radius: 10px;
    margin-top: 14px;
    padding: 12px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
    color: $text_muted;
}
"""
    ).substitute(
        font=FONT_STACK,
        mono=MONO_STACK,
        text=COLORS["text"],
        text_muted=COLORS["text_muted"],
        text_dim=COLORS["text_dim"],
        bg=COLORS["bg"],
        bg_alt=COLORS["bg_alt"],
        surface=COLORS["surface"],
        surface_alt=COLORS["surface_alt"],
        surface_hover=COLORS["surface_hover"],
        border=COLORS["border"],
        border_strong=COLORS["border_strong"],
        accent=COLORS["accent"],
        accent_dim=COLORS["accent_dim"],
        accent_soft=COLORS["accent_soft"],
        call=COLORS["call"],
        put=COLORS["put"],
        warning=COLORS["warning"],
        danger=COLORS["danger"],
        neutral=COLORS["neutral"],
        grid=COLORS["grid"],
        font_size=font_size,
        mono_size=mono_size,
        small=font_size - 2,
        brand=font_size + 6,
        h1=font_size + 6,
        h2=font_size + 1,
        pair=font_size + 2,
        price=font_size + 4,
        metric=font_size + 3,
    )


def build_stylesheet(font_scale: float = 1.0) -> str:
    """Return the full stylesheet for the given font scale (0.75–2.0)."""
    scale = min(2.0, max(0.75, float(font_scale)))
    base = round(13 * scale)
    return _stylesheet(base, base - 1)


def scaled_stylesheet(settings_font_scale: float) -> str:
    return build_stylesheet(settings_font_scale)
