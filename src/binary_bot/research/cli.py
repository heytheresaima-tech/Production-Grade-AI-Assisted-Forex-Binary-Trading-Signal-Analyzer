"""Research command line interface.

Examples
--------
Export history from MT5 (Windows, terminal running)::

    binary-bot-research export --dataset ./data/m1 --days 90

Backtest a dataset and write a report::

    binary-bot-research backtest --dataset ./data/m1 --report out/report.md --json out/result.json

Walk-forward and sensitivity::

    binary-bot-research walkforward --dataset ./data/m1 --train-days 60 --test-days 20
    binary-bot-research sensitivity --dataset ./data/m1
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from binary_bot import VERSION
from binary_bot.config.settings import load_settings
from binary_bot.core.exceptions import BinaryBotError
from binary_bot.data.historical_data import export_bars, load_bars, summarise
from binary_bot.research.backtester import BacktestConfig, Backtester
from binary_bot.research.reporting import evaluate_acceptance, render_markdown, write_report
from binary_bot.research.sensitivity import analyse as sensitivity_analyse
from binary_bot.research.walk_forward import WalkForwardAnalyzer
from binary_bot.strategies.strategy_manager import StrategyManager
from binary_bot.strategies.types import StrategyParams
from binary_bot.utils.logging import configure_logging, get_logger


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="binary-bot-research",
        description="Reproducible research tools for Binary Bot (signal-only)",
    )
    parser.add_argument("--config", type=Path, help="user configuration to read strategy settings from")
    parser.add_argument("--log-level", default="INFO")
    parser.add_argument("--version", action="version", version=f"Binary Bot research {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    export = sub.add_parser("export", help="download M1 history from MT5 into a dataset folder")
    export.add_argument("--dataset", type=Path, required=True)
    export.add_argument("--days", type=int, default=90)
    export.add_argument("--symbols", nargs="*", default=None)

    explain = sub.add_parser("describe", help="print dataset coverage")
    explain.add_argument("--dataset", type=Path, required=True)

    backtest = sub.add_parser("backtest", help="run a historical backtest")
    backtest.add_argument("--dataset", type=Path, required=True)
    backtest.add_argument("--symbols", nargs="*", default=None)
    backtest.add_argument("--start", default="")
    backtest.add_argument("--end", default="")
    backtest.add_argument("--payout", type=float, default=None)
    backtest.add_argument("--min-score", type=float, default=None)
    backtest.add_argument("--min-agreeing", type=int, default=None)
    backtest.add_argument("--report", type=Path, default=None)
    backtest.add_argument("--json", type=Path, default=None)

    walk = sub.add_parser("walkforward", help="walk-forward evaluation of a dataset")
    walk.add_argument("--dataset", type=Path, required=True)
    walk.add_argument("--symbols", nargs="*", default=None)
    walk.add_argument("--train-days", type=int, default=None)
    walk.add_argument("--test-days", type=int, default=None)
    walk.add_argument("--report", type=Path, default=None)

    sens = sub.add_parser("sensitivity", help="parameter-sensitivity grid")
    sens.add_argument("--dataset", type=Path, required=True)
    sens.add_argument("--symbols", nargs="*", default=None)
    sens.add_argument("--report", type=Path, default=None)
    return parser


def _settings(args: argparse.Namespace):
    return load_settings(args.config)


def _manager(settings) -> StrategyManager:
    params = StrategyParams(**settings.strategies.params.model_dump())
    return StrategyManager(
        params=params,
        enabled=settings.strategies.enabled(),
        weights=settings.signals.weights,
    )


def _load(args: argparse.Namespace, settings):
    series = load_bars(args.dataset)
    symbols = args.symbols or list(settings.symbols.monitored)
    selected = {symbol.upper(): series[symbol.upper()] for symbol in symbols if symbol.upper() in series}
    if not selected:
        raise BinaryBotError(f"None of {symbols} exist in {args.dataset}")
    missing = [symbol for symbol in symbols if symbol.upper() not in series]
    if missing:
        get_logger("research").warning("Symbols missing from dataset: %s", ", ".join(missing))
    return selected


def _base_config(args: argparse.Namespace, settings) -> BacktestConfig:
    return BacktestConfig(
        payout_ratio=args.payout
        if getattr(args, "payout", None) is not None
        else settings.research.net_payout_ratio,
        min_score=args.min_score
        if getattr(args, "min_score", None) is not None
        else settings.signals.min_consensus_score,
        min_agreeing=(
            args.min_agreeing
            if getattr(args, "min_agreeing", None) is not None
            else settings.signals.min_agreeing_strategies
        ),
        max_conflict_ratio=settings.signals.max_conflict_ratio,
        min_history=settings.symbols.min_history_bars,
        warmup_bars=max(settings.symbols.min_history_bars, 300),
        start_utc=_parse_date(getattr(args, "start", "")),
        end_utc=_parse_date(getattr(args, "end", "")),
    )


def _parse_date(value: str) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def command_export(args: argparse.Namespace) -> int:
    from binary_bot.data.mt5_connector import MT5DataSource, MT5Error

    settings = _settings(args)
    symbols = args.symbols or settings.symbols.monitored
    source = MT5DataSource(
        symbols=symbols,
        symbol_mapping=settings.symbols.mapping,
        terminal_path=settings.mt5.terminal_path,
        auto_start_terminal=settings.mt5.auto_start_terminal,
        startup_timeout_s=settings.mt5.startup_timeout_s,
    )
    try:
        state = source.start()
        if not getattr(state, "is_usable", False):
            print(f"[error] MT5 not usable: {state.label} — {state.guidance}", file=sys.stderr)
            return 1
        end = datetime.now(tz=UTC)
        start = end - timedelta(days=args.days)
        collected = {}
        for symbol in symbols:
            series = source.history(symbol, start, end)
            collected[symbol] = series
            print(f"{symbol}: {len(series)} bars ({series.first_time_utc} → {series.last_time_utc})")
        target = export_bars(collected, args.dataset)
        print(f"Dataset written to {target}")
        return 0
    except MT5Error as exc:
        print(f"[error] {exc.user_message()}", file=sys.stderr)
        return 1
    finally:
        source.stop()


def command_describe(args: argparse.Namespace) -> int:
    series = load_bars(args.dataset)
    for symbol, info in summarise(series).items():
        print(f"{symbol}: {info['rows']} bars  {info['first_utc']} → {info['last_utc']}")
    return 0


def command_backtest(args: argparse.Namespace) -> int:
    settings = _settings(args)
    series = _load(args, settings)
    config = _base_config(args, settings)
    backtester = Backtester(_manager(settings))
    result = backtester.run(series, config)
    performance = result.performance
    print(
        f"{performance.total_signals} signals, {performance.resolved} resolved, "
        f"win rate {performance.win_rate:.2%}"
        if performance.win_rate is not None
        else f"{performance.total_signals} signals, no resolved outcomes"
    )
    print(f"break-even: {performance.breakeven_win_rate:.2%} (payout {config.payout_ratio:.2f})")
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(result.to_dict(), indent=2, default=str), encoding="utf-8")
        print(f"JSON written to {args.json}")
    if args.report:
        markdown = render_markdown(
            result,
            acceptance=evaluate_acceptance(result),
            dataset_path=str(args.dataset),
        )
        write_report(markdown, args.report)
        print(f"Report written to {args.report}")
    return 0


def command_walkforward(args: argparse.Namespace) -> int:
    settings = _settings(args)
    series = _load(args, settings)
    config = _base_config(args, settings)
    result = Backtester(_manager(settings)).run(series, config)
    analyzer = WalkForwardAnalyzer(
        train_days=args.train_days or settings.research.walk_forward_train_days,
        test_days=args.test_days or settings.research.walk_forward_test_days,
    )
    walk = analyzer.run(result)
    aggregate = walk.aggregate_test
    print(f"windows: {len(walk.windows)}  positive: {walk.positive_windows}")
    if aggregate.win_rate is not None:
        print(f"out-of-sample win rate: {aggregate.win_rate:.2%} ({aggregate.resolved} resolved)")
    else:
        print("out-of-sample: no resolved outcomes")
    if args.report:
        markdown = render_markdown(
            result,
            walk_forward=walk,
            acceptance=evaluate_acceptance(result, walk),
            dataset_path=str(args.dataset),
            title="Binary Bot walk-forward report",
        )
        write_report(markdown, args.report)
        print(f"Report written to {args.report}")
    return 0


def command_sensitivity(args: argparse.Namespace) -> int:
    settings = _settings(args)
    series = _load(args, settings)
    config = _base_config(args, settings)
    backtester = Backtester(_manager(settings))
    sensitivity = sensitivity_analyse(backtester, series, config)
    for variant in sensitivity.variants:
        rate = f"{variant.win_rate:.2%}" if variant.win_rate is not None else "—"
        print(f"{variant.label}: {variant.signals} signals, win rate {rate}")
    spread = sensitivity.win_rate_spread
    print(f"spread: {spread:.2%}" if spread is not None else "spread: n/a")
    if args.report:
        result = backtester.run(series, config)
        markdown = render_markdown(
            result,
            sensitivity=sensitivity,
            acceptance=evaluate_acceptance(result, sensitivity=sensitivity),
            dataset_path=str(args.dataset),
            title="Binary Bot sensitivity report",
        )
        write_report(markdown, args.report)
        print(f"Report written to {args.report}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configure_logging(level=args.log_level, console=True)
    handlers = {
        "export": command_export,
        "describe": command_describe,
        "backtest": command_backtest,
        "walkforward": command_walkforward,
        "sensitivity": command_sensitivity,
    }
    try:
        return handlers[args.command](args)
    except BinaryBotError as exc:
        print(f"[error] {exc.user_message()}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:  # pragma: no cover - interactive
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
