# Backtest — synthetic demo dataset (2026-12-07)

> **This is a synthetic dataset, not market data.** It exists to prove the
> pipeline is reproducible end to end and to show how the acceptance gate
> behaves. It says nothing about any real instrument or broker.
>
> **How to reproduce**
>
> ```bash
> python scripts/generate_demo_dataset.py --output /tmp/demo_dataset --bars 1200
> python -m binary_bot.research.cli backtest \
>   --dataset /tmp/demo_dataset --report report.md --json result.json
> ```
>
> The dataset manifest is marked `"synthetic": true`; the GUI reads that flag and
> labels replay sessions accordingly.

# Binary Bot research report

Generated: 2026-12-07 05:57:56 UTC  
Application: 1.0.0  
Dataset: synthetic demo dataset (regenerable, see *How to reproduce*)  
Dataset fingerprint: `95b32e5c3164796fe5624725c5fd6348ac6af88362e0e31e02926c3ddd2a4f42`

> These results describe the MT5 reference feed only. Binary-option platforms use their own
> prices, payouts and expiry rules, so platform outcomes can differ. Nothing here is a
> forecast, a recommendation, or a guarantee. Past performance does not predict future results.

## Configuration

| Parameter | Value |
|---|---|
| payout_ratio | 0.85 |
| warmup_bars | 500 |
| context_window | 500 |
| min_history | 500 |
| min_agreeing | 2 |
| min_score | 0.45 |
| max_conflict_ratio | 0.55 |
| entry_price_mode | bar_open |
| allow_overlap | True |

## Aggregate results

| Metric | Value |
|---|---|
| Symbols | AUDUSD, EURUSD, GBPUSD, USDCHF, USDJPY |
| Bars evaluated | 3500 |
| Candidates | 943 |
| Published signals | 943 |
| CALL / PUT | 410 / 533 |
| Resolved | 943 |
| Wins / losses / ties | 430 / 415 / 98 |
| Win rate | 50.89% |
| 95% Wilson interval | 47.52% – 54.25% |
| Break-even win rate (payout 0.85) | 54.05% |
| Edge vs break-even | -3.17% |
| Max losing streak | 9 |

## Rejection reasons

| Reason | Count |
|---|---|
| insufficient_evidence | 2550 |
| regime_unsuitable | 7 |

## By strategy

| Strategy | Signals | Resolved | Win rate | 95% CI |
|---|---|---|---|---|
| liquidity | 1 | 1 | 0.00% | — |
| momentum | 916 | 821 | 50.79% | 47.4%–54.2% |
| structure | 26 | 23 | 56.52% | 36.8%–74.4% |

## By pair

| Pair | Signals | Resolved | Win rate |
|---|---|---|---|
| AUDUSD | 179 | 155 | 51.61% |
| EURUSD | 215 | 186 | 50.54% |
| GBPUSD | 187 | 174 | 53.45% |
| USDCHF | 184 | 167 | 49.70% |
| USDJPY | 178 | 163 | 49.08% |

## By regime

| Regime | Signals | Resolved | Win rate |
|---|---|---|---|
| ranging | 67 | 62 | 62.90% |
| trending_down | 493 | 442 | 51.81% |
| trending_up | 373 | 332 | 47.29% |
| unsuitable | 2 | 2 | 50.00% |
| volatility_contraction | 8 | 7 | 57.14% |

## Strength calibration

The strength score is a ranking heuristic, not a probability.

```
strength bucket | signals | wins | losses | win rate | 95% interval
0.00-0.20 | 0 | 0 | 0 | — | —
0.20-0.40 | 0 | 0 | 0 | — | —
0.40-0.60 | 29 | 16 | 10 | 61.5% | 42.5%–77.6%
0.60-0.80 | 789 | 353 | 353 | 50.0% | 46.3%–53.7%
0.80-1.00 | 125 | 61 | 52 | 54.0% | 44.8%–62.9%
```

Ordering check (higher strength → higher win rate): FAIL / insufficient data

## Acceptance gate

- PASS — **sample_size**: 943 resolved signals (need ≥ 200)
- FAIL — **win_rate_vs_breakeven**: win rate 50.89% vs break-even 54.05% (margin -3.17%, need ≥ +2.00%)

**Verdict: NOT ACCEPTED**

A strategy that fails the gate stays research-only (disabled in the default configuration).

## Limitations

- Entry/exit use MT5 bar data; a real binary platform executes at its own quote.
- Ties are excluded from the win rate denominator and reported separately.
- No costs other than the stated payout ratio are modelled.
- The sample is limited to the supplied dataset; a different broker feed or period can change results.
