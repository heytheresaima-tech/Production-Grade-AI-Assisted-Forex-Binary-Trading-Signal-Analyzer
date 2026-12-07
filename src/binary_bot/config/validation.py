"""Field and cross-field validation helpers for configuration."""

from __future__ import annotations

import re
from typing import Any

from binary_bot.config.defaults import STRATEGY_IDS
from binary_bot.core.exceptions import ConfigError

_SYMBOL_RE = re.compile(r"^[A-Z]{6}$")
_BROKER_SYMBOL_RE = re.compile(r"^[A-Z0-9#._\-/]{6,24}$")
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
DATA_MODES = ("mt5", "replay")


def normalise_symbol(value: str) -> str:
    """Uppercase and strip a canonical six-letter symbol."""
    symbol = (value or "").strip().upper()
    if not _SYMBOL_RE.match(symbol):
        raise ConfigError(
            f"Invalid symbol '{value}'. Expected a six-letter FX pair such as EURUSD.",
            hint="Check symbols.monitored in the configuration",
        )
    return symbol


def normalise_broker_symbol(value: str) -> str:
    """Validate a broker-specific symbol name (suffixes allowed)."""
    symbol = (value or "").strip()
    if not _BROKER_SYMBOL_RE.match(symbol.upper()):
        raise ConfigError(f"Invalid broker symbol '{value}'")
    return symbol.upper()


def validate_symbols(monitored: list[str], mapping: dict[str, str]) -> None:
    canonical = [normalise_symbol(s) for s in monitored]
    if len(set(canonical)) != len(canonical):
        raise ConfigError("symbols.monitored contains duplicates")
    if not canonical:
        raise ConfigError("symbols.monitored must contain at least one pair")
    for key, value in mapping.items():
        normalise_symbol(key)
        normalise_broker_symbol(value)
    unknown = set(mapping) - set(canonical)
    if unknown:
        raise ConfigError(
            f"symbols.mapping references unmonitored pairs: {sorted(unknown)}",
            hint="Add the pair to symbols.monitored or remove the mapping entry",
        )


def validate_strategy_weights(weights: dict[str, float], section: str) -> None:
    unknown = set(weights) - set(STRATEGY_IDS)
    if unknown:
        raise ConfigError(f"{section} contains unknown strategies: {sorted(unknown)}")
    for name, weight in weights.items():
        if not 0.0 <= float(weight) <= 5.0:
            raise ConfigError(f"{section}.{name} must be between 0 and 5")


def validate_ranges(values: dict[str, Any]) -> None:
    """Validate numeric ranges expressed as ``{dotted.name: value}``."""
    ranges: dict[str, tuple[float, float]] = {
        "app.retention_days": (7.0, 3650.0),
        "mt5.startup_timeout_s": (5.0, 180.0),
        "symbols.max_tick_age_s": (0.5, 120.0),
        "symbols.min_history_bars": (100.0, 100_000.0),
        "symbols.max_spread_points": (0.0, 10_000.0),
        "timing.max_publication_latency_s": (0.5, 60.0),
        "timing.max_clock_drift_s": (0.1, 600.0),
        "timing.max_missed_boundaries": (1.0, 20.0),
        "signals.min_agreeing_strategies": (1.0, 5.0),
        "signals.min_consensus_score": (0.0, 1.0),
        "signals.max_conflict_ratio": (0.0, 1.0),
        "signals.cooldown_candles": (0.0, 60.0),
        "research.net_payout_ratio": (0.0, 10.0),
        "research.default_days": (1.0, 3650.0),
        "research.walk_forward_train_days": (5.0, 3650.0),
        "research.walk_forward_test_days": (1.0, 3650.0),
        "research.bootstrap_iterations": (100.0, 100_000.0),
        "gui.font_scale": (0.75, 2.0),
        "gui.refresh_interval_ms": (100.0, 10_000.0),
        "gui.max_feed_rows": (10.0, 5000.0),
        "storage.backup_keep": (0.0, 100.0),
        "strategies.params.atr_period": (2.0, 200.0),
        "strategies.params.adx_period": (2.0, 200.0),
        "strategies.params.rsi_period": (2.0, 200.0),
        "strategies.params.bb_period": (5.0, 200.0),
        "strategies.params.bb_std": (0.5, 5.0),
        "strategies.params.swing_lookback": (1.0, 20.0),
        "strategies.params.stat_min_samples": (50.0, 100_000.0),
    }
    for key, (low, high) in ranges.items():
        if key not in values:
            continue
        try:
            numeric = float(values[key])
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"{key} must be numeric") from exc
        if not low <= numeric <= high:
            raise ConfigError(f"{key}={numeric} is outside the supported range [{low}, {high}]")


def flatten(section: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """Flatten nested config dictionaries to dotted keys."""
    flat: dict[str, Any] = {}
    for key, value in section.items():
        name = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            flat.update(flatten(value, name))
        else:
            flat[name] = value
    return flat
