# Strategy specifications

Five engines vote on the next M1 candle. Each one is deterministic, uses only
trailing windows, and abstains explicitly rather than guessing. A signal is
published only when the consensus layer accepts the votes (see
[`ARCHITECTURE.md`](ARCHITECTURE.md)).

> **No engine, alone or combined, is claimed to be profitable.** The
> specifications below describe *rules*, not *edges*. The backtest in
> [`research/backtest-synthetic-2026-12-07.md`](research/backtest-synthetic-2026-12-07.md)
> shows a 50.89 % win rate against a 54.05 % break-even on a synthetic
> dataset — i.e. no demonstrated edge.

## Contents

| # | Engine | Module | Default | Role |
|---|---|---|---|---|
| 1 | Market Structure | `strategies/structure_strategy.py` | enabled | direction |
| 2 | Momentum / Trend | `strategies/momentum_strategy.py` | enabled | direction |
| 3 | Volatility Regime | `strategies/volatility_strategy.py` | enabled | direction + regime gate |
| 4 | Liquidity / Key Levels | `strategies/liquidity_strategy.py` | enabled | direction (inferred behaviour) |
| 5 | Statistical Pattern | `strategies/statistical_strategy.py` | **disabled** | research only |

All engines share the `Strategy` base class
([`strategies/base.py`](../src/binary_bot/strategies/base.py)) and emit the same
`StrategyEvaluation`: `direction`, `strength` (0–0.9, a *score*, never a
probability), human-readable `reasons`, machine-readable `conditions`,
`invalidators`, and an `abstain_reason`.

## 1. Market Structure

**Hypothesis.** One-minute continuation is more likely while price is making
confirmed higher highs/higher lows (or the mirror) and leaves a swing with
displacement. A failed extension (change of character) flips the bias.

**Inputs.** Confirmed swing highs/lows (a swing at bar *i* becomes known at
*i + lookback*, `swing_lookback = 3`), ATR(14), candle geometry
(`body_ratio`, `upper_wick`, `lower_wick`).

**Rules.**

* Break up: `close > last_swing_high + 0.10·ATR` with `body_ratio ≥ 0.45`,
  and either confirmed bullish structure or a prior lower-high series broken.
* Break down: mirror condition below `last_swing_low`.
* Rejection branch: bullish structure with lower wick ≥ 55 % of range and
  body ≤ 45 %, or the mirror.
* Strength: 0.30 base, +0.20 for confirmed HH/HL (or +0.12 for change of
  character), +0.08 for a dominant body, +0.10·distance/ATR capped.

**Abstentions.** `insufficient_history`, `atr_unavailable`,
`insufficient_confirmed_swings`, `no_decisive_structure`.

**Known limitation.** Swing confirmation lags by three bars; the engine will
miss the first part of fast breaks by design (no repainting).

## 2. Momentum / Trend

**Hypothesis.** Strong, multi-horizon directional movement tends to continue
for the next minute; a spike without follow-through is noise.

**Inputs.** ADX(14), RSI(14), ROC(3/5/10), EMA(9)/EMA(21), path efficiency,
5-bar acceleration.

**Rules.**

* Reject when `ADX < 18`.
* Five checks per direction: `ROC3`, `ROC5`, `ROC10` sign, EMA alignment,
  RSI > 52 (bullish) or < 48 (bearish).
* Require a net vote of at least 3/5 in one direction.
* Reject spikes: `|ROC5| ≥ 0.35 %` with efficiency < 0.25 and no supporting
  acceleration.
* Strength: 0.28 + trend component + alignment + efficiency + acceleration,
  capped at 0.90.

**Abstentions.** `insufficient_history`, `indicator_warmup`,
`trend_too_weak`, `mixed_momentum`, `spike_without_follow_through`.

**Known limitation.** ADX is lagging; in the synthetic demo dataset this
engine supplies ~97 % of all trades, so portfolio-level results are dominated
by its behaviour.

## 3. Volatility Regime

**Hypothesis.** Volatility state conditions what "continuation" means:
expansion favours continuation, ranges at a Bollinger extreme favour mean
reversion, abnormal conditions favour no trade.

**Inputs.** ATR(14) and its fast/slow ratio, Bollinger width (20, 2σ), realised
volatility, spread-to-ATR.

**Rules.**

* `expansion_threshold = 1.30`: expansion + trend agreement → continuation.
* Range + close outside the Bollinger band + negative short momentum →
  mean reversion.
* Abstain on spread/ATR blow-out, insufficient history, or no regime edge.
* Also exposes `assess_regime()`: `trending_up`, `trending_down`, `ranging`,
  `volatile`, `abnormal` — the label shown on every card and stored with every
  signal.

**Abstentions.** `insufficient_history`, `unsuitable_regime`,
`indicator_warmup`, `no_regime_edge`.

**Known limitation.** Regime labels are descriptive, not predictive; the same
label can precede different outcomes.

## 4. Liquidity / Key Levels

**Hypothesis.** Objectively identified levels (swing points, previous-day
extremes, equal highs/lows) attract reactions. A decisive close through a level
suggests continuation; a failed break suggests reversal.

**Honest framing.** MT5 retail Forex exposes tick volume only — no central
order book, no institutional flow. Every statement here is *inferred price
behaviour*, never "smart money" or "stop hunting".

**Inputs.** Swing levels, previous-day high/low, equal-high/low clusters
(tolerance in ATR), candle wicks, displacement.

**Rules.**

* Proximity gate: `0.35·ATR` to a level.
* Failed break: price trades through by `0.15·ATR` but closes back inside,
  with a rejection wick ≥ 45 % → reversal.
* Displacement break: close beyond the level by `0.15·ATR` with a dominant
  body → continuation.
* Otherwise abstain with `no_level_interaction`.

**Abstentions.** `insufficient_history`, `atr_unavailable`,
`no_confirmed_levels`, `no_level_interaction`.

**Known limitation.** Levels are recomputed from trailing data; a level that
was obvious in hindsight may not have been identifiable in real time.

## 5. Statistical Pattern (research only)

**Hypothesis.** Conditional return signs may depend on the previous bar's
direction and size relative to recent volatility.

**Rules.** Trailing conditional probability with Laplace smoothing,
volatility-adjusted buckets, and a Wilson interval that must exclude 50 % by
more than the `probability_edge` margin before any vote is emitted.

**Status: disabled by default.** It is implemented and unit-tested, but it has
not passed the project's out-of-sample acceptance gate. That gate is:

1. ≥ 300 resolved out-of-sample signals;
2. Wilson 95 % lower bound of the win rate **above** the payout break-even
   (54.05 % at 0.85 payout);
3. stability across at least three walk-forward folds;
4. no dependence on a single pair.

Because (2) is not satisfied on any dataset available to this project, the
engine cannot authorise a signal. Enabling it changes nothing alone: the
consensus layer still requires two agreeing engines.

## Consensus and conflict resolution

The consensus layer is documented in [`ARCHITECTURE.md`](ARCHITECTURE.md) and
implemented in [`signals/validator.py`](../src/binary_bot/signals/validator.py)
and [`signals/conflict_resolver.py`](../src/binary_bot/signals/conflict_resolver.py):

* weighted support `S`, weighted opposition `O`, neutral `N`;
* `score = S / (S + 0.5·N)`, configurable weights (structure 1.0, momentum 1.0,
  volatility 0.8, liquidity 0.9, statistical 1.0);
* publish only if `agreeing ≥ 2`, `score ≥ 0.45`, `O / S ≤ 0.55`, and the
  regime is not `abnormal`;
* rejections are recorded with a machine-readable reason
  (`insufficient_evidence`, `conflict`, `regime_unsuitable`, …) and shown in
  the GUI.

## What would make an engine "validated"

A profitability claim would require: a data licence that permits redistribution
of the evaluation window, a pre-registered hypothesis, out-of-sample and
walk-forward evaluation with the Wilson lower bound above break-even, a
sensitivity analysis showing the result is not a parameter artefact, and a
stated execution model with spread, slippage and payout differences from the
binary platform. None of that is present, so none of it is claimed.
