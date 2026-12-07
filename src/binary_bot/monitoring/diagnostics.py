"""Diagnostic bundle export.

Answers the questions the specification requires: why is MT5 disconnected, why
is a symbol unavailable, why did a strategy not evaluate, why was a signal
rejected, why did synchronisation fail.
"""

from __future__ import annotations

import json
import platform
import sys
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from binary_bot import VERSION
from binary_bot.monitoring.health import HealthRegistry
from binary_bot.monitoring.metrics import Metrics
from binary_bot.utils.logging import get_logger, read_log_tail
from binary_bot.utils.paths import AppPaths
from binary_bot.utils.timeutil import utc_now

SENSITIVE_KEY_PARTS = ("password", "passwd", "login", "token", "secret", "proxy", "server", "account")


def _redact(value: Any) -> Any:
    """Remove credential-looking fields from anything that leaves the app."""
    if isinstance(value, dict):
        return {
            key: (
                "***redacted***"
                if any(part in str(key).lower() for part in SENSITIVE_KEY_PARTS)
                else _redact(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact(item) for item in value]
    return value


class DiagnosticsCollector:
    """Builds and exports a JSON/text diagnostic report."""

    def __init__(
        self,
        *,
        paths: AppPaths,
        health: HealthRegistry,
        metrics: Metrics,
        source_info: dict[str, Any] | None = None,
        app_info: dict[str, Any] | None = None,
    ) -> None:
        self.paths = paths
        self.health = health
        self.metrics = metrics
        self.source_info = source_info or {}
        self.app_info = app_info or {}
        self._log = get_logger("lifecycle")

    def build_report(self, *, recent_events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        from binary_bot.utils.paths import resource_root

        database_size = None
        if self.paths.database_path.exists():
            database_size = self.paths.database_path.stat().st_size
        return {
            "generated_at_utc": utc_now().isoformat(),
            "application": {
                "name": "Binary Bot",
                "version": VERSION,
                "python": sys.version,
                "platform": platform.platform(),
                "executable": sys.executable,
                "frozen": bool(getattr(sys, "frozen", False)),
                "resource_root": str(resource_root()),
                **self.app_info,
            },
            "paths": {
                "data_dir": str(self.paths.data_dir),
                "log_dir": str(self.paths.log_dir),
                "database": str(self.paths.database_path),
                "database_bytes": database_size,
            },
            "health": self.health.snapshot(),
            "metrics": self.metrics.snapshot(),
            "data_source": _redact(self.source_info),
            "recent_connection_events": recent_events or [],
        }

    def export(self, *, target: Path | None = None) -> Path:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target = target or self.paths.export_dir / f"binary_bot_diagnostics_{stamp}.zip"
        target.parent.mkdir(parents=True, exist_ok=True)
        report = self.build_report()
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("diagnostics.json", json.dumps(report, indent=2, default=str))
            archive.writestr("summary.txt", self._summary_text(report))
            for name in ("binary_bot.log", "errors.log"):
                lines = read_log_tail(self.paths.log_dir / name, lines=2000)
                if lines:
                    archive.writestr(f"logs/{name}", "\n".join(lines))
        self._log.info("Diagnostic bundle exported to %s", target)
        return target

    @staticmethod
    def _summary_text(report: dict[str, Any]) -> str:
        health = report.get("health", {})
        lines = [
            "Binary Bot diagnostics",
            f"Generated: {report.get('generated_at_utc')}",
            f"Version: {report.get('application', {}).get('version')}",
            f"Health: {health.get('overall')} ({health.get('detail')})",
            "",
            "Components:",
        ]
        for name, status in health.get("components", {}).items():
            lines.append(f"  {name}: {status.get('state')} - {status.get('detail')}")
        source = report.get("data_source", {})
        if source:
            lines.extend(["", "Data source:", json.dumps(source, indent=2, default=str)[:2000]])
        return "\n".join(lines)
