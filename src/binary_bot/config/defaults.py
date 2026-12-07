"""Default configuration values.

These mirror ``config/default_config.toml`` (a test asserts they stay in sync).
Keeping defaults in code guarantees the application is usable even when the
bundled TOML file is missing from a damaged installation.
"""

from __future__ import annotations

from typing import Any, Final

DEFAULT_CONFIG: Final[dict[str, Any]] = {
    "app": {
        "name": "Binary Bot",
        "data_mode": "mt5",
        "log_level": "INFO",
        "retention_days": 365,
        "replay_dataset": "",
        "replay_speed": 12.0,
    },
    "mt5": {
        "terminal_path": "",
        "auto_start_terminal": True,
        "startup_timeout_s": 30.0,
    },
    "symbols": {
        "monitored": ["EURUSD", "GBPUSD", "USDJPY", "USDCHF", "AUDUSD"],
        "mapping": {},
        "max_tick_age_s": 5.0,
        "min_history_bars": 500,
        "max_spread_points": 30,
    },
    "timing": {
        "max_publication_latency_s": 3.0,
        "max_clock_drift_s": 2.0,
        "max_missed_boundaries": 2,
    },
    "strategies": {
        "structure": True,
        "momentum": True,
        "volatility": True,
        "liquidity": True,
        "statistical": False,
        "params": {
            "atr_period": 14,
            "adx_period": 14,
            "rsi_period": 14,
            "bb_period": 20,
            "bb_std": 2.0,
            "swing_lookback": 3,
            "stat_min_samples": 250,
        },
    },
    "signals": {
        "min_agreeing_strategies": 2,
        "min_consensus_score": 0.45,
        "max_conflict_ratio": 0.55,
        "cooldown_candles": 0,
        "weights": {
            "structure": 1.0,
            "momentum": 1.0,
            "volatility": 0.8,
            "liquidity": 0.9,
            "statistical": 1.0,
        },
    },
    "research": {
        "default_days": 180,
        "net_payout_ratio": 0.85,
        "entry_price_mode": "bar_open",
        "outcome_mode": "close",
        "walk_forward_train_days": 60,
        "walk_forward_test_days": 20,
        "bootstrap_iterations": 2000,
    },
    "gui": {
        "theme": "dark",
        "font_scale": 1.0,
        "refresh_interval_ms": 500,
        "confirm_on_exit": True,
        "max_feed_rows": 200,
    },
    "storage": {
        "database_path": "",
        "backup_on_startup": True,
        "backup_keep": 5,
    },
}

#: Canonical strategy identifiers in display order.
STRATEGY_IDS: Final[tuple[str, ...]] = (
    "structure",
    "momentum",
    "volatility",
    "liquidity",
    "statistical",
)

STRATEGY_LABELS: Final[dict[str, str]] = {
    "structure": "Market Structure",
    "momentum": "Momentum / Trend",
    "volatility": "Volatility Regime",
    "liquidity": "Liquidity / Key Levels",
    "statistical": "Statistical Pattern",
}

DEFAULT_MONITORED_SYMBOLS: Final[tuple[str, ...]] = (
    "EURUSD",
    "GBPUSD",
    "USDJPY",
    "USDCHF",
    "AUDUSD",
)
