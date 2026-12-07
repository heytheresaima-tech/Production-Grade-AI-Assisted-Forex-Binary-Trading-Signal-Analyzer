"""Health registry, metrics and diagnostics primitives."""

from __future__ import annotations

from binary_bot.monitoring.health import HealthRegistry, HealthState
from binary_bot.monitoring.metrics import Metrics


def test_health_severity_ordering() -> None:
    assert HealthState.OK.severity < HealthState.UNKNOWN.severity
    assert HealthState.UNKNOWN.severity < HealthState.DEGRADED.severity
    assert HealthState.DEGRADED.severity < HealthState.ERROR.severity


def test_health_registry_reports_worst_component() -> None:
    registry = HealthRegistry(("feed", "analysis"))
    registry.update("feed", HealthState.OK, "connected")
    registry.update("analysis", HealthState.DEGRADED, "slow")
    snapshot = registry.snapshot()
    assert snapshot["overall"] == "degraded"
    assert "analysis" in snapshot["detail"]
    assert snapshot["components"]["feed"]["state"] == "ok"
    assert snapshot["components"]["analysis"]["detail"] == "slow"


def test_unknown_components_start_unknown() -> None:
    registry = HealthRegistry(("feed",))
    assert registry.snapshot()["components"]["feed"]["state"] == "unknown"


def test_metrics_counter_latency_and_snapshot() -> None:
    metrics = Metrics()
    metrics.increment("signals_published")
    metrics.increment("signals_published")
    metrics.increment("suppressed", 3)
    for value in (0.1, 0.2, 0.3):
        metrics.publication_latency.record(value)
    snapshot = metrics.snapshot()
    assert snapshot["counters"]["signals_published"] == 2
    assert snapshot["counters"]["suppressed"] == 3
    assert snapshot["publication_latency"]["count"] == 3
    assert snapshot["publication_latency"]["p95_s"] >= 0.2


def test_diagnostics_collector_redacts_secrets(tmp_path) -> None:
    from binary_bot.monitoring.diagnostics import DiagnosticsCollector
    from binary_bot.utils.paths import AppPaths

    paths = AppPaths.resolve(data_dir=tmp_path)
    paths.ensure_directories()
    collector = DiagnosticsCollector(
        paths=paths,
        health=HealthRegistry(("application",)),
        metrics=Metrics(),
        source_info={"login": 123456, "password": "hunter2", "server": "Demo", "symbols": ["EURUSD"]},
    )
    report = collector.build_report()
    text = collector._summary_text(report)
    assert "hunter2" not in text and "123456" not in text
    assert report["data_source"]["symbols"] == ["EURUSD"]
