"""Configuration loading, validation and safe persistence."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from binary_bot.config.settings import dumps_toml, load_settings, save_settings
from binary_bot.config.validation import normalise_symbol, validate_symbols
from binary_bot.core.exceptions import ConfigError


def test_bundled_defaults_load(tmp_path) -> None:
    settings = load_settings(env=False)
    assert settings.app.data_mode in {"mt5", "replay"}
    assert settings.symbols.monitored
    assert settings.signals.min_agreeing_strategies >= 2
    assert settings.research.net_payout_ratio > 0
    assert settings.strategies.statistical is False, "research-only engine must default off"


def test_config_file_overrides_defaults(tmp_path) -> None:
    path = tmp_path / "override.toml"
    path.write_text(
        """
[app]
data_mode = "replay"
replay_dataset = "/tmp/dataset"

[signals]
min_consensus_score = 0.52
""",
        encoding="utf-8",
    )
    settings = load_settings(path, env=False)
    assert settings.app.data_mode == "replay"
    assert settings.signals.min_consensus_score == pytest.approx(0.52)


def test_invalid_data_mode_is_rejected(tmp_path) -> None:
    path = tmp_path / "bad.toml"
    path.write_text('[app]\ndata_mode = "live-ish"\n', encoding="utf-8")
    with pytest.raises((ConfigError, ValidationError)):
        load_settings(path, env=False)


def test_environment_override(monkeypatch) -> None:
    monkeypatch.setenv("BINARY_BOT_APP__DATA_MODE", "replay")
    settings = load_settings(env=True)
    assert settings.app.data_mode == "replay"


def test_save_and_reload_round_trip(tmp_path, monkeypatch) -> None:
    settings = load_settings(env=False)
    path = tmp_path / "saved.toml"
    save_settings(settings, path)
    reloaded = load_settings(path, env=False)
    assert dumps_toml(reloaded) == dumps_toml(settings)


def test_symbol_normalisation() -> None:
    assert normalise_symbol("eurusd") == "EURUSD"
    assert normalise_symbol("USDJPY") == "USDJPY"
    with pytest.raises(ConfigError):
        normalise_symbol("EURO")


def test_mapping_validation() -> None:
    validate_symbols(["EURUSD"], {"EURUSD": "EURUSD.raw"})
    with pytest.raises(ConfigError):
        validate_symbols(["EURUSD", "EURUSD"], {})
    with pytest.raises(ConfigError):
        validate_symbols(["EURUSD"], {"GBPUSD": "GBPUSD"})


def test_strategy_flags_expose_enabled_list() -> None:
    settings = load_settings(env=False)
    enabled = settings.strategies.enabled()
    assert "statistical" not in enabled
    assert "momentum" in enabled
