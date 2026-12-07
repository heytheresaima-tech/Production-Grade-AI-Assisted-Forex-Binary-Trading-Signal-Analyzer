"""Binary Bot - AI-assisted Forex binary trading signal analyzer.

The package is signal-only: it never places orders and never controls a broker
account. See ``SECURITY.md`` and ``README.md``.
"""

from __future__ import annotations

__all__ = ["APP_NAME", "ORGANISATION", "VERSION", "VERSION_TUPLE", "display_version"]

APP_NAME = "Binary Bot"
ORGANISATION = "BinaryBot"
VERSION = "1.0.0"
VERSION_TUPLE: tuple[int, int, int] = (1, 0, 0)


def display_version() -> str:
    """Return the version string used in the GUI and diagnostics."""
    return f"v{VERSION}"
