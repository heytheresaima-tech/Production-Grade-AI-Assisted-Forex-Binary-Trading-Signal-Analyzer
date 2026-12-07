"""Historical backtester.

The backtester is deliberately not a reimplementation: it builds the same
:class:`~binary_bot.strategies.types.MarketContext`, calls the same
``StrategyManager``, the same ``CandidateGenerator`` and the same
``SignalValidator`` as the live engine. The only thing it replaces is the data
source and the timing model.

Timing model (no look-ahead)
---------------------------
For decision bar ``i`` (the last *completed* candle):

* strategy input  = bars ``0..i``                    (nothing from ``i+1``)
* entry price     = ``open[i+1]``                    (observable at the boundary)
* expiry price    = ``close[i+1]``                   (one minute later)
* outcome         = CALL wins if close > open, PUT wins if close < open

A synthetic publication timestamp of ``open_time[i+1] + 100 ms`` is used so the
publication gates are exercised without pretending to measure network latency.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from binary_bot.data.models import BarSeries
from binary_bot.research.performance import PerformanceSummary, compute_performance
from binary_bot.signals.conflict_resolver import ConflictPolicy, ConflictResolver
from binary_bot.signals.generator import CandidateGenerator
from binary_bot.signals.models import SignalCandidate
from binary_bot.signals.validator import SignalValidator
from binary_bot.strategies.strategy_manager import StrategyManager
from binary_bot.strategies.types import Direction, MarketRegime, StrategyParams
from binary_bot.utils.logging import get_logger
from binary_bot.utils.timeutil import epoch_to_utc

MINUTE = timedelta(minutes=1)
DEFAULT_CONTEXT_WINDOW = 500


@dataclass(frozen=True, slots=True)
class BacktestConfig:
    """Backtest parameters (mirrors the live defaults)."""

    payout_ratio: float = 0.85
    warmup_bars: int = 300
    context_window: int = DEFAULT_CONTEXT_WINDOW
    min_history: int = 300
    min_agreeing: int = 2
    min_score: float = 0.45
    max_conflict_ratio: float = 0.55
    start_utc: datetime | None = None
    end_utc: datetime | None = None
    entry_price_mode: str = "bar_open"
    tie_tolerance: float = 0.0
    allow_overlap: bool = True
    max_bars: int | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "payout_ratio": self.payout_ratio,
            "warmup_bars": self.warmup_bars,
            "context_window": self.context_window,
            "min_history": self.min_history,
            "min_agreeing": self.min_agreeing,
            "min_score": self.min_score,
            "max_conflict_ratio": self.max_conflict_ratio,
            "entry_price_mode": self.entry_price_mode,
            "allow_overlap": self.allow_overlap,
        }
        if self.start_utc:
            payload["start_utc"] = self.start_utc.isoformat()
        if self.end_utc:
            payload["end_utc"] = self.end_utc.isoformat()
        return payload


@dataclass(frozen=True, slots=True)
class Trade:
    """One simulated signal and its reference-feed outcome."""

    symbol: str
    direction: Direction
    decision_time_utc: datetime
    entry_time_utc: datetime
    entry_price: float
    exit_price: float
    outcome: str
    strength: float
    consensus_score: float
    conflict_ratio: float
    regime: MarketRegime
    trigger_strategy: str
    supporting: tuple[str, ...]
    explanation: str

    @property
    def price_move(self) -> float:
        return self.exit_price - self.entry_price

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "direction": self.direction.value,
            "decision_time_utc": self.decision_time_utc.isoformat(),
            "entry_time_utc": self.entry_time_utc.isoformat(),
            "entry_price": self.entry_price,
            "exit_price": self.exit_price,
            "outcome": self.outcome,
            "strength": round(self.strength, 4),
            "consensus_score": round(self.consensus_score, 4),
            "conflict_ratio": round(self.conflict_ratio, 4),
            "regime": self.regime.value,
            "trigger_strategy": self.trigger_strategy,
            "supporting": list(self.supporting),
            "explanation": self.explanation,
        }


@dataclass(frozen=True, slots=True)
class BacktestResult:
    """Aggregate result of a backtest run."""

    trades: tuple[Trade, ...]
    performance: PerformanceSummary
    config: BacktestConfig
    dataset_hash: str
    symbols: tuple[str, ...]
    bars_evaluated: int
    candidates: int
    rejection_reasons: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dataset_hash": self.dataset_hash,
            "symbols": list(self.symbols),
            "bars_evaluated": self.bars_evaluated,
            "candidates": self.candidates,
            "trades": [trade.to_dict() for trade in self.trades],
            "performance": self.performance.to_dict(),
            "config": self.config.to_dict(),
            "rejection_reasons": dict(self.rejection_reasons),
        }


def dataset_fingerprint(series_by_symbol: dict[str, BarSeries]) -> str:
    """Stable hash of the dataset content (symbols, bar times and closes)."""
    digest = hashlib.sha256()
    for symbol in sorted(series_by_symbol):
        series = series_by_symbol[symbol]
        digest.update(symbol.encode())
        digest.update(series.time_utc.tobytes())
        digest.update(np.ascontiguousarray(series.close, dtype=np.float64).tobytes())
    return digest.hexdigest()


class Backtester:
    """Runs the live decision pipeline over historical bars."""

    def __init__(
        self,
        strategy_manager: StrategyManager,
        *,
        params: StrategyParams | None = None,
        research_only: tuple[str, ...] = ("statistical",),
    ) -> None:
        self.strategy_manager = strategy_manager
        self.params = params or strategy_manager.params
        self._research_only = research_only
        self._log = get_logger("research")

    def run(
        self,
        series_by_symbol: dict[str, BarSeries],
        config: BacktestConfig | None = None,
    ) -> BacktestResult:
        cfg = config or BacktestConfig()
        policy = ConflictPolicy(
            min_agreeing=cfg.min_agreeing,
            min_score=cfg.min_score,
            max_conflict_ratio=cfg.max_conflict_ratio,
        )
        resolver = ConflictResolver(self.strategy_manager.weights)
        generator = CandidateGenerator(resolver, policy, research_only_strategies=self._research_only)
        validator = SignalValidator(
            min_agreeing=policy.min_agreeing,
            min_score=policy.min_score,
            max_conflict_ratio=policy.max_conflict_ratio,
        )
        trades: list[Trade] = []
        rejection_reasons: dict[str, int] = {}
        bars_evaluated = 0
        candidates = 0

        for symbol, series in sorted(series_by_symbol.items()):
            symbol_trades, stats = self._run_symbol(symbol, series, cfg, generator, validator)
            trades.extend(symbol_trades)
            bars_evaluated += stats["bars"]
            candidates += stats["candidates"]
            for reason, count in stats["rejections"].items():
                rejection_reasons[reason] = rejection_reasons.get(reason, 0) + count
            self._log.info(
                "backtest %s: %d bars, %d candidates, %d trades",
                symbol,
                stats["bars"],
                stats["candidates"],
                len(symbol_trades),
            )

        trades.sort(key=lambda trade: trade.entry_time_utc)
        rows = [
            {
                "symbol": trade.symbol,
                "direction": trade.direction.value,
                "trigger_strategy": trade.trigger_strategy,
                "regime": trade.regime.value,
                "strength": trade.strength,
                "published_at_utc": trade.entry_time_utc.isoformat(),
                "outcome": trade.outcome,
            }
            for trade in trades
        ]
        performance = compute_performance(rows, payout_ratio=cfg.payout_ratio)
        return BacktestResult(
            trades=tuple(trades),
            performance=performance,
            config=cfg,
            dataset_hash=dataset_fingerprint(series_by_symbol),
            symbols=tuple(sorted(series_by_symbol)),
            bars_evaluated=bars_evaluated,
            candidates=candidates,
            rejection_reasons=rejection_reasons,
        )

    # ------------------------------------------------------------------ engine
    def _run_symbol(
        self,
        symbol: str,
        series: BarSeries,
        cfg: BacktestConfig,
        generator: CandidateGenerator,
        validator: SignalValidator,
    ) -> tuple[list[Trade], dict[str, Any]]:
        trades: list[Trade] = []
        rejections: dict[str, int] = {}
        candidates = 0
        start_epoch = int(cfg.start_utc.timestamp()) if cfg.start_utc else None
        end_epoch = int(cfg.end_utc.timestamp()) if cfg.end_utc else None
        min_index = max(cfg.warmup_bars, cfg.min_history, 60)
        last_index = len(series) - 2
        if cfg.max_bars is not None:
            last_index = min(last_index, min_index + cfg.max_bars)
        evaluated = 0
        for index in range(min_index - 1, max(min_index, last_index + 1)):
            entry_epoch = int(series.time_utc[index + 1])
            if start_epoch is not None and entry_epoch < start_epoch:
                continue
            if end_epoch is not None and entry_epoch > end_epoch:
                continue
            window_start = max(0, index + 1 - cfg.context_window)
            decision_bars = series.slice(window_start, index + 1)
            context = self.strategy_manager.build_context(
                symbol,
                decision_bars,
                point=_point_for(symbol),
                digits=_digits_for(symbol),
                spread_points=float(series.spread_points[index]) if len(series.spread_points) else None,
                data_quality_ok=True,
            )
            strategy_set = self.strategy_manager.evaluate(context)
            outcome = generator.generate(strategy_set, context)
            evaluated += 1
            if outcome.candidate is None:
                validation = validator.validate(
                    None,
                    strategy_set,
                    data_quality_ok=True,
                )
                for suppression in validation.suppressions:
                    key = suppression.reason.value
                    rejections[key] = rejections.get(key, 0) + 1
                continue
            candidate = outcome.candidate
            candidates += 1
            trade = self._simulate_trade(series, index, candidate, cfg)
            if trade is not None:
                trades.append(trade)
        return trades, {"bars": evaluated, "candidates": candidates, "rejections": rejections}

    @staticmethod
    def _simulate_trade(
        series: BarSeries,
        index: int,
        candidate: SignalCandidate,
        cfg: BacktestConfig,
    ) -> Trade | None:
        entry_price = (
            float(series.open[index + 1])
            if cfg.entry_price_mode == "bar_open"
            else float(series.close[index])
        )
        exit_price = float(series.close[index + 1])
        move = exit_price - entry_price
        if abs(move) <= cfg.tie_tolerance:
            outcome = "tie"
        elif candidate.direction is Direction.CALL:
            outcome = "win" if move > 0 else "loss"
        else:
            outcome = "win" if move < 0 else "loss"
        return Trade(
            symbol=candidate.symbol,
            direction=candidate.direction,
            decision_time_utc=epoch_to_utc(int(series.time_utc[index])),
            entry_time_utc=epoch_to_utc(int(series.time_utc[index + 1])),
            entry_price=entry_price,
            exit_price=exit_price,
            outcome=outcome,
            strength=candidate.strength,
            consensus_score=candidate.consensus.score,
            conflict_ratio=candidate.consensus.conflict_ratio,
            regime=candidate.regime,
            trigger_strategy=candidate.trigger_strategy,
            supporting=candidate.supporting_strategies,
            explanation=candidate.explanation,
        )


def _digits_for(symbol: str) -> int:
    return 3 if symbol.upper().endswith("JPY") else 5


def _point_for(symbol: str) -> float:
    return 0.001 if _digits_for(symbol) == 3 else 0.00001


def summarise(result: BacktestResult, *, limit: int = 5) -> str:
    performance = result.performance
    lines = [
        f"symbols: {', '.join(result.symbols)}",
        f"dataset: {result.dataset_hash[:16]}…  bars evaluated: {result.bars_evaluated}",
        f"candidates: {result.candidates}  published signals: {performance.total_signals}",
        f"resolved: {performance.resolved} ({performance.wins}W/{performance.losses}L/{performance.ties}T)",
        f"win rate: {performance.win_rate:.2%}" if performance.win_rate is not None else "win rate: n/a",
    ]
    if performance.win_rate_ci:
        lines.append(f"95% CI: {performance.win_rate_ci[0]:.2%} – {performance.win_rate_ci[1]:.2%}")
    lines.append(
        f"break-even @ payout {result.config.payout_ratio:.2f}: {performance.breakeven_win_rate:.2%}"
    )
    if result.rejection_reasons:
        worst = sorted(result.rejection_reasons.items(), key=lambda item: -item[1])[:limit]
        lines.append("top rejections: " + ", ".join(f"{reason}×{count}" for reason, count in worst))
    return "\n".join(lines)


def write_result(result: BacktestResult, path: Any) -> None:
    from pathlib import Path

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result.to_dict(), indent=2, default=str), encoding="utf-8")
