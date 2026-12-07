"""Static guard: the application must never be able to trade.

The project is signal-only by design. This test fails if execution APIs or
order-management concepts creep into the production package.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

FORBIDDEN = (
    "order_send",
    "order_check",
    "orders_get",
    "positions_get",
    "history_deals_get",
    "position_close",
    "OrderSend",
    "CTrade",
)
PACKAGE = Path(__file__).resolve().parents[1] / "src" / "binary_bot"


def python_sources() -> list[Path]:
    return sorted(path for path in PACKAGE.rglob("*.py") if "__pycache__" not in path.parts)


def test_no_order_execution_calls() -> None:
    """Forbidden names may appear as strings (guard lists) but never as calls."""
    offenders: list[str] = []
    for path in python_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                if name in FORBIDDEN:
                    offenders.append(f"{path.relative_to(PACKAGE)}:{node.lineno}: {name}()")
    assert not offenders, "execution APIs called: " + ", ".join(offenders)


def test_mt5_links_are_guarded() -> None:
    connector = PACKAGE / "data" / "mt5_connector.py"
    text = connector.read_text(encoding="utf-8")
    assert "import MetaTrader5" in text or "from MetaTrader5" in text
    # The import must be optional: wrapped in try/except ImportError.
    assert "ImportError" in text


def test_ui_contains_no_trade_buttons() -> None:
    gui = PACKAGE / "gui"
    pattern = re.compile(r"\b(buy|sell|execute|place order|open trade|close trade)\b", re.IGNORECASE)
    offenders = []
    for path in gui.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if pattern.search(line) and re.search(r"QPushButton|QAction|setText\(", line):
                offenders.append(f"{path.name}:{number}: {line.strip()[:80]}")
    assert not offenders, "possible trading UI: " + "; ".join(offenders)


def test_package_declares_signal_only_purpose() -> None:
    readme = (PACKAGE.parent.parent / "README.md").read_text(encoding="utf-8").lower()
    assert "signal" in readme
