"""Typed configuration.

Precedence (lowest to highest): built-in defaults -> bundled TOML -> user TOML
-> ``BINARY_BOT_<SECTION>__<KEY>`` environment variables -> CLI overrides.

Every value is validated by Pydantic; cross-field rules live in
:mod:`binary_bot.config.validation`.
"""

from __future__ import annotations

import copy
import json
import os
import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from binary_bot.config.defaults import DEFAULT_CONFIG, STRATEGY_IDS
from binary_bot.config.validation import (
    LOG_LEVELS,
    normalise_symbol,
    validate_ranges,
    validate_strategy_weights,
    validate_symbols,
)
from binary_bot.core.exceptions import ConfigError

ENV_PREFIX = "BINARY_BOT_"

EntryPriceMode = Literal["bar_open", "bar_close", "mid"]
OutcomeMode = Literal["close", "next_tick_mid"]
DataMode = Literal["mt5", "replay"]


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True, frozen=False)


class AppSettings(_Section):
    name: str = "Binary Bot"
    data_mode: DataMode = "mt5"
    log_level: str = "INFO"
    retention_days: int = 365
    replay_dataset: str = ""
    replay_speed: float = 12.0

    @field_validator("log_level")
    @classmethod
    def _check_level(cls, value: str) -> str:
        upper = value.upper()
        if upper not in LOG_LEVELS:
            raise ValueError(f"log_level must be one of {LOG_LEVELS}")
        return upper


class MT5Settings(_Section):
    terminal_path: str = ""
    auto_start_terminal: bool = True
    startup_timeout_s: float = 30.0


class SymbolSettings(_Section):
    monitored: list[str] = Field(default_factory=lambda: ["EURUSD", "GBPUSD", "USDJPY", "USDCHF", "AUDUSD"])
    mapping: dict[str, str] = Field(default_factory=dict)
    max_tick_age_s: float = 5.0
    min_history_bars: int = 500
    max_spread_points: int = 30

    @field_validator("monitored")
    @classmethod
    def _check_monitored(cls, value: list[str]) -> list[str]:
        return [normalise_symbol(symbol) for symbol in value]

    @model_validator(mode="after")
    def _check_mapping(self) -> SymbolSettings:
        validate_symbols(self.monitored, self.mapping)
        return self


class TimingSettings(_Section):
    max_publication_latency_s: float = 3.0
    max_clock_drift_s: float = 2.0
    max_missed_boundaries: int = 2


class StrategyParams(_Section):
    atr_period: int = 14
    adx_period: int = 14
    rsi_period: int = 14
    bb_period: int = 20
    bb_std: float = 2.0
    swing_lookback: int = 3
    stat_min_samples: int = 250


class StrategySettings(_Section):
    structure: bool = True
    momentum: bool = True
    volatility: bool = True
    liquidity: bool = True
    statistical: bool = False
    params: StrategyParams = Field(default_factory=StrategyParams)

    def enabled(self) -> list[str]:
        return [name for name in STRATEGY_IDS if bool(getattr(self, name, False))]

    def is_enabled(self, strategy_id: str) -> bool:
        return strategy_id in STRATEGY_IDS and bool(getattr(self, strategy_id, False))


class SignalSettings(_Section):
    min_agreeing_strategies: int = 2
    min_consensus_score: float = 0.45
    max_conflict_ratio: float = 0.55
    cooldown_candles: int = 0
    weights: dict[str, float] = Field(
        default_factory=lambda: {
            "structure": 1.0,
            "momentum": 1.0,
            "volatility": 0.8,
            "liquidity": 0.9,
            "statistical": 1.0,
        }
    )

    @field_validator("weights")
    @classmethod
    def _check_weights(cls, value: dict[str, float]) -> dict[str, float]:
        validate_strategy_weights(value, "signals.weights")
        return value

    def weight_for(self, strategy_id: str) -> float:
        return float(self.weights.get(strategy_id, 1.0))


class ResearchSettings(_Section):
    default_days: int = 180
    net_payout_ratio: float = 0.85
    entry_price_mode: EntryPriceMode = "bar_open"
    outcome_mode: OutcomeMode = "close"
    walk_forward_train_days: int = 60
    walk_forward_test_days: int = 20
    bootstrap_iterations: int = 2000

    @property
    def breakeven_win_rate(self) -> float:
        """Win rate required to break even for the configured payout."""
        return 1.0 / (1.0 + self.net_payout_ratio)


class GUISettings(_Section):
    theme: str = "dark"
    font_scale: float = 1.0
    refresh_interval_ms: int = 500
    confirm_on_exit: bool = True
    max_feed_rows: int = 200


class StorageSettings(_Section):
    database_path: str = ""
    backup_on_startup: bool = True
    backup_keep: int = 5


class Settings(BaseModel):
    """Root configuration object."""

    model_config = ConfigDict(extra="forbid")

    app: AppSettings = Field(default_factory=AppSettings)
    mt5: MT5Settings = Field(default_factory=MT5Settings)
    symbols: SymbolSettings = Field(default_factory=SymbolSettings)
    timing: TimingSettings = Field(default_factory=TimingSettings)
    strategies: StrategySettings = Field(default_factory=StrategySettings)
    signals: SignalSettings = Field(default_factory=SignalSettings)
    research: ResearchSettings = Field(default_factory=ResearchSettings)
    gui: GUISettings = Field(default_factory=GUISettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)

    @model_validator(mode="after")
    def _cross_field(self) -> Settings:
        enabled = self.strategies.enabled()
        if not enabled:
            raise ValueError("At least one strategy must be enabled")
        if self.signals.min_agreeing_strategies > len(enabled):
            raise ValueError(
                "signals.min_agreeing_strategies cannot exceed the number of enabled strategies "
                f"({len(enabled)})"
            )
        return self

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")

    def with_overrides(self, overrides: dict[str, Any]) -> Settings:
        """Return a copy with dotted-key overrides applied."""
        data = self.to_dict()
        for dotted, value in overrides.items():
            cursor: dict[str, Any] = data
            parts = dotted.split(".")
            for part in parts[:-1]:
                if part not in cursor or not isinstance(cursor[part], dict):
                    raise ConfigError(f"Unknown configuration key '{dotted}'")
                cursor = cursor[part]
            if parts[-1] not in cursor:
                raise ConfigError(f"Unknown configuration key '{dotted}'")
            cursor[parts[-1]] = value
        return Settings.model_validate(data)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _env_overrides() -> dict[str, Any]:
    """Collect ``BINARY_BOT_SECTION__KEY=value`` environment overrides."""
    overrides: dict[str, Any] = {}
    for env_key, raw in os.environ.items():
        if not env_key.startswith(ENV_PREFIX):
            continue
        path = env_key[len(ENV_PREFIX) :].lower()
        if "__" not in path:
            continue
        section, _, key = path.partition("__")
        if not section or not key:
            continue
        try:
            value: Any = json.loads(raw)
        except json.JSONDecodeError:
            lowered = raw.lower()
            value = lowered == "true" if lowered in ("true", "false") else raw
        overrides.setdefault(section, {})[key] = value
    return overrides


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except FileNotFoundError as exc:
        raise ConfigError(
            f"Configuration file not found: {path}",
            hint=("Restore config/default_config.toml or remove the user configuration"),
        ) from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Invalid TOML in {path}: {exc}") from exc
    if not isinstance(data, dict):  # pragma: no cover - tomllib always returns dict
        raise ConfigError(f"Unexpected configuration structure in {path}")
    return data


def bundled_default_path() -> Path | None:
    """Locate ``config/default_config.toml`` in source or bundled layouts."""
    from binary_bot.utils.paths import resource_root

    candidates = [
        resource_root() / "config" / "default_config.toml",
        Path.cwd() / "config" / "default_config.toml",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def load_settings(
    config_path: Path | None = None,
    *,
    defaults_path: Path | None = None,
    env: bool = True,
    overrides: dict[str, Any] | None = None,
) -> Settings:
    """Load, merge and validate configuration."""
    data = copy.deepcopy(DEFAULT_CONFIG)
    resolved_defaults = defaults_path if defaults_path is not None else bundled_default_path()
    if resolved_defaults is not None:
        data = _deep_merge(data, _read_toml(Path(resolved_defaults)))
    if config_path is not None and Path(config_path).is_file():
        data = _deep_merge(data, _read_toml(Path(config_path)))
    if env:
        data = _deep_merge(data, _env_overrides())
    if overrides:
        data = Settings.model_validate(data).with_overrides(dict(overrides.items())).to_dict()
    try:
        settings = Settings.model_validate(data)
    except Exception as exc:  # pydantic.ValidationError and ValueError
        raise ConfigError(f"Configuration validation failed: {exc}") from exc
    flat = _flatten(data)
    validate_ranges(flat)
    return settings


def _flatten(section: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in section.items():
        name = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            flat.update(_flatten(value, name))
        else:
            flat[name] = value
    return flat


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    if isinstance(value, dict):
        inner = ", ".join(f"{k} = {_toml_value(v)}" for k, v in value.items())
        return "{" + inner + "}"
    if isinstance(value, list):
        inner = ", ".join(_toml_value(item) for item in value)
        return f"[{inner}]"
    raise ConfigError(f"Cannot serialise configuration value of type {type(value)!r}")


def dumps_toml(settings: Settings) -> str:
    """Serialise settings to TOML (sections + inline tables only)."""
    lines: list[str] = [
        "# Binary Bot user configuration.",
        "# Generated by the application; edit with care while the app is closed.",
        "",
    ]
    data = settings.to_dict()
    for section, values in data.items():
        lines.append(f"[{section}]")
        for key, value in values.items():
            if isinstance(value, dict):
                lines.append(f"{key} = {_toml_value(value)}")
            else:
                lines.append(f"{key} = {_toml_value(value)}")
        lines.append("")
    return "\n".join(lines)


def save_settings(settings: Settings, path: Path) -> None:
    """Atomically write settings to ``path``."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(dumps_toml(settings), encoding="utf-8")
        temporary.replace(path)
    except OSError as exc:
        raise ConfigError(f"Unable to save configuration to {path}: {exc}") from exc
