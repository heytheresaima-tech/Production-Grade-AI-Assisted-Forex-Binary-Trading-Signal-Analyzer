"""Research report generation and the strategy acceptance gate."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from binary_bot import VERSION
from binary_bot.research.backtester import BacktestResult
from binary_bot.research.calibration import CalibrationRow, calibration_table, is_ordered
from binary_bot.research.calibration import summarise as calibration_summary
from binary_bot.research.sensitivity import SensitivityResult
from binary_bot.research.walk_forward import WalkForwardResult


@dataclass(frozen=True, slots=True)
class AcceptanceCriteria:
    """Pre-registered thresholds for calling a strategy validated.

    These are deliberately conservative and must be decided *before* looking at
    the results (they live in version control for that reason).
    """

    min_resolved: int = 200
    min_win_rate_margin: float = 0.02
    min_oos_resolved: int = 100
    min_positive_window_ratio: float = 0.5
    require_ci_lower_above_breakeven: bool = False
    max_sensitivity_spread: float = 0.10

    def to_dict(self) -> dict[str, Any]:
        return {
            "min_resolved": self.min_resolved,
            "min_win_rate_margin": self.min_win_rate_margin,
            "min_oos_resolved": self.min_oos_resolved,
            "min_positive_window_ratio": self.min_positive_window_ratio,
            "require_ci_lower_above_breakeven": self.require_ci_lower_above_breakeven,
            "max_sensitivity_spread": self.max_sensitivity_spread,
        }


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    passed: bool
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "passed": self.passed, "detail": self.detail}


@dataclass(frozen=True, slots=True)
class AcceptanceReport:
    criteria: AcceptanceCriteria
    checks: tuple[CheckResult, ...]

    @property
    def passed(self) -> bool:
        return all(check.passed for check in self.checks)

    @property
    def failed(self) -> tuple[CheckResult, ...]:
        return tuple(check for check in self.checks if not check.passed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "criteria": self.criteria.to_dict(),
            "passed": self.passed,
            "checks": [check.to_dict() for check in self.checks],
        }


def evaluate_acceptance(
    result: BacktestResult,
    walk_forward: WalkForwardResult | None = None,
    sensitivity: SensitivityResult | None = None,
    criteria: AcceptanceCriteria | None = None,
) -> AcceptanceReport:
    rules = criteria or AcceptanceCriteria()
    performance = result.performance
    checks: list[CheckResult] = []

    samples_ok = performance.resolved >= rules.min_resolved
    checks.append(
        CheckResult(
            "sample_size",
            samples_ok,
            f"{performance.resolved} resolved signals (need ≥ {rules.min_resolved})",
        )
    )

    margin = None
    if performance.win_rate is not None:
        margin = performance.win_rate - performance.breakeven_win_rate
    edge_ok = margin is not None and margin >= rules.min_win_rate_margin
    checks.append(
        CheckResult(
            "win_rate_vs_breakeven",
            edge_ok,
            (
                f"win rate {performance.win_rate:.2%} vs break-even {performance.breakeven_win_rate:.2%} "
                f"(margin {margin:+.2%}, need ≥ {rules.min_win_rate_margin:+.2%})"
                if performance.win_rate is not None and margin is not None
                else "no resolved signals"
            ),
        )
    )

    if rules.require_ci_lower_above_breakeven:
        interval = performance.win_rate_ci
        ci_ok = interval is not None and interval[0] > performance.breakeven_win_rate
        checks.append(
            CheckResult(
                "confidence_interval",
                ci_ok,
                f"95% CI lower bound {interval[0]:.2%}" if interval else "interval unavailable",
            )
        )

    if walk_forward is not None:
        oos_resolved = walk_forward.aggregate_test.resolved
        checks.append(
            CheckResult(
                "out_of_sample_sample",
                oos_resolved >= rules.min_oos_resolved,
                f"{oos_resolved} out-of-sample outcomes (need ≥ {rules.min_oos_resolved})",
            )
        )
        ratio = (
            walk_forward.positive_windows / walk_forward.windows_with_sample
            if walk_forward.windows_with_sample
            else 0.0
        )
        checks.append(
            CheckResult(
                "out_of_sample_stability",
                ratio >= rules.min_positive_window_ratio,
                f"{ratio:.0%} of test windows above break-even "
                f"(need ≥ {rules.min_positive_window_ratio:.0%})",
            )
        )

    if sensitivity is not None:
        spread = sensitivity.win_rate_spread
        stable = spread is not None and spread <= rules.max_sensitivity_spread
        checks.append(
            CheckResult(
                "parameter_sensitivity",
                stable,
                f"win-rate spread {spread:.2%} across grid (need ≤ {rules.max_sensitivity_spread:.2%})"
                if spread is not None
                else "insufficient grid results",
            )
        )

    return AcceptanceReport(criteria=rules, checks=tuple(checks))


def render_markdown(
    result: BacktestResult,
    *,
    walk_forward: WalkForwardResult | None = None,
    sensitivity: SensitivityResult | None = None,
    acceptance: AcceptanceReport | None = None,
    title: str = "Binary Bot research report",
    dataset_path: str | None = None,
) -> str:
    performance = result.performance
    generated = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    lines: list[str] = [
        f"# {title}",
        "",
        f"Generated: {generated}  ",
        f"Application: {VERSION}  ",
        f"Dataset: `{dataset_path or 'n/a'}`  ",
        f"Dataset fingerprint: `{result.dataset_hash}`",
        "",
        "> These results describe the MT5 reference feed only. Binary-option platforms use their own",
        "> prices, payouts and expiry rules, so platform outcomes can differ. Nothing here is a",
        "> forecast, a recommendation, or a guarantee. Past performance does not predict future results.",
        "",
        "## Configuration",
        "",
        "| Parameter | Value |",
        "|---|---|",
    ]
    for key, value in result.config.to_dict().items():
        lines.append(f"| {key} | {value} |")
    lines.extend(
        [
            "",
            "## Aggregate results",
            "",
            "| Metric | Value |",
            "|---|---|",
            f"| Symbols | {', '.join(result.symbols)} |",
            f"| Bars evaluated | {result.bars_evaluated} |",
            f"| Candidates | {result.candidates} |",
            f"| Published signals | {performance.total_signals} |",
            f"| CALL / PUT | {performance.call_signals} / {performance.put_signals} |",
            f"| Resolved | {performance.resolved} |",
            f"| Wins / losses / ties | {performance.wins} / {performance.losses} / {performance.ties} |",
            f"| Win rate | {performance.win_rate:.2%} |"
            if performance.win_rate is not None
            else "| Win rate | n/a |",
            (
                "| 95% Wilson interval | "
                f"{performance.win_rate_ci[0]:.2%} – {performance.win_rate_ci[1]:.2%} |"
                if performance.win_rate_ci
                else "| 95% Wilson interval | n/a (sample too small) |"
            ),
            f"| Break-even win rate (payout {result.config.payout_ratio:.2f}) | "
            f"{performance.breakeven_win_rate:.2%} |",
            (
                f"| Edge vs break-even | {performance.edge:+.2%} |"
                if performance.edge is not None
                else "| Edge vs break-even | n/a |"
            ),
            f"| Max losing streak | {performance.max_losing_streak} |",
            "",
            "## Rejection reasons",
            "",
        ]
    )
    if result.rejection_reasons:
        lines.extend(["| Reason | Count |", "|---|---|"])
        for reason, count in sorted(result.rejection_reasons.items(), key=lambda item: -item[1]):
            lines.append(f"| {reason} | {count} |")
    else:
        lines.append("_No rejections recorded._")

    lines.extend(
        [
            "",
            "## By strategy",
            "",
            "| Strategy | Signals | Resolved | Win rate | 95% CI |",
            "|---|---|---|---|---|",
        ]
    )
    for key, group in performance.by_strategy.items():
        rate = f"{group.win_rate:.2%}" if group.win_rate is not None else "—"
        interval = f"{group.win_rate_ci[0]:.1%}–{group.win_rate_ci[1]:.1%}" if group.win_rate_ci else "—"
        lines.append(f"| {key} | {group.signals} | {group.wins + group.losses} | {rate} | {interval} |")

    lines.extend(["", "## By pair", "", "| Pair | Signals | Resolved | Win rate |", "|---|---|---|---|"])
    for key, group in performance.by_symbol.items():
        rate = f"{group.win_rate:.2%}" if group.win_rate is not None else "—"
        lines.append(f"| {key} | {group.signals} | {group.wins + group.losses} | {rate} |")

    lines.extend(["", "## By regime", "", "| Regime | Signals | Resolved | Win rate |", "|---|---|---|---|"])
    for key, group in performance.by_regime.items():
        rate = f"{group.win_rate:.2%}" if group.win_rate is not None else "—"
        lines.append(f"| {key} | {group.signals} | {group.wins + group.losses} | {rate} |")

    rows: list[CalibrationRow] = calibration_table(list(result.trades))
    lines.extend(
        [
            "",
            "## Strength calibration",
            "",
            "The strength score is a ranking heuristic, not a probability.",
            "",
            "```",
            calibration_summary(rows),
            "```",
            "",
            f"Ordering check (higher strength → higher win rate): "
            f"{'PASS' if is_ordered(rows) else 'FAIL / insufficient data'}",
        ]
    )

    if walk_forward is not None:
        lines.extend(
            [
                "",
                "## Walk-forward (out-of-sample)",
                "",
                "| Window | Test period | Signals | Win rate | Break-even |",
                "|---|---|---|---|---|",
            ]
        )
        for window in walk_forward.windows:
            test = window.test_performance
            rate = f"{test.win_rate:.2%}" if test.win_rate is not None else "—"
            lines.append(
                f"| {window.index} | {window.test_start:%Y-%m-%d} → {window.test_end:%Y-%m-%d} "
                f"| {test.total_signals} | {rate} | {test.breakeven_win_rate:.2%} |"
            )
        aggregate = walk_forward.aggregate_test
        lines.extend(
            [
                "",
                f"Out-of-sample aggregate: {aggregate.resolved} resolved, win rate {aggregate.win_rate:.2%}"
                if aggregate.win_rate is not None
                else "Out-of-sample aggregate: n/a",
                "",
                *[f"- {note}" for note in walk_forward.notes],
            ]
        )

    if sensitivity is not None:
        lines.extend(
            [
                "",
                "## Parameter sensitivity",
                "",
                "| Variant | Signals | Resolved | Win rate | Edge |",
                "|---|---|---|---|---|",
            ]
        )
        for variant in sensitivity.variants:
            rate = f"{variant.win_rate:.2%}" if variant.win_rate is not None else "—"
            edge = f"{variant.edge:+.2%}" if variant.edge is not None else "—"
            lines.append(f"| {variant.label} | {variant.signals} | {variant.resolved} | {rate} | {edge} |")
        spread = sensitivity.win_rate_spread
        lines.extend(
            [
                "",
                f"Win-rate spread across the grid: {spread:.2%}" if spread is not None else "Spread: n/a",
                f"Stable: {'yes' if sensitivity.stable else 'no'}",
            ]
        )

    if acceptance is not None:
        lines.extend(["", "## Acceptance gate", ""])
        for check in acceptance.checks:
            lines.append(f"- {'PASS' if check.passed else 'FAIL'} — **{check.name}**: {check.detail}")
        lines.extend(
            [
                "",
                f"**Verdict: {'ACCEPTED' if acceptance.passed else 'NOT ACCEPTED'}**",
                "",
                "A strategy that fails the gate stays research-only (disabled in the default configuration).",
            ]
        )

    lines.extend(
        [
            "",
            "## Limitations",
            "",
            "- Entry/exit use MT5 bar data; a real binary platform executes at its own quote.",
            "- Ties are excluded from the win rate denominator and reported separately.",
            "- No costs other than the stated payout ratio are modelled.",
            "- The sample is limited to the supplied dataset; a different broker feed or period "
            "can change results.",
            "",
        ]
    )
    return "\n".join(lines)


def write_report(markdown: str, path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(markdown, encoding="utf-8")
    return path


@dataclass
class ReportBundle:
    """Convenience container for CLI output."""

    markdown: str
    payload: dict[str, Any] = field(default_factory=dict)
