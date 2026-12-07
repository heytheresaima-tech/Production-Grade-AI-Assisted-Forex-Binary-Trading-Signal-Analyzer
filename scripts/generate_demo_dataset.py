#!/usr/bin/env python3
"""Generate a SYNTHETIC M1 dataset for UI demos and integration tests.

The data produced here is explicitly artificial (random walk with regime
switches). It exists so the GUI can be exercised without a broker connection.
Every file it writes carries ``"synthetic": true`` in the manifest, and the
application banner shows REPLAY whenever such a dataset is loaded.

Never present this dataset as market data.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

#: base price, per-bar volatility (≈ ATR of a quiet M1), digits
DEFAULT_SYMBOLS = {
    "EURUSD": (1.0850, 0.000110, 5),
    "GBPUSD": (1.2720, 0.000140, 5),
    "USDJPY": (151.20, 0.0160, 3),
    "USDCHF": (0.8840, 0.000100, 5),
    "AUDUSD": (0.6570, 0.000090, 5),
}


def generate_symbol(
    symbol: str,
    *,
    bars: int,
    start: datetime,
    base_price: float,
    volatility: float,
    digits: int,
    seed: int,
) -> dict[str, list[float] | list[str]]:
    if not symbol.isalpha():
        raise ValueError(f"invalid symbol name: {symbol!r}")
    rng = np.random.default_rng(seed)
    # Volatility switches between calm and active regimes to exercise the
    # regime classifier; drift changes sign so structure/momentum both trigger.
    regime = np.ones(bars)
    block = 45
    for index in range(0, bars, block):
        regime[index : index + block] = rng.choice([0.55, 1.0, 1.9], p=[0.3, 0.45, 0.25])
    # Trending segments: a sustained drift large enough for structure and
    # momentum engines to agree, alternating direction.
    drift = np.zeros(bars)
    for index in range(0, bars, 150):
        direction = 1.0 if (index // 150) % 2 == 0 else -1.0
        strength = rng.uniform(0.25, 0.45)
        drift[index : index + 150] = direction * volatility * strength

    shocks = rng.normal(0, 1, bars) * volatility * regime
    returns = shocks + drift
    prices = base_price + np.cumsum(returns)
    opens = prices
    closes = prices + rng.normal(0, volatility * 0.4, bars)
    highs = np.maximum(opens, closes) + np.abs(rng.normal(0, volatility * 0.5, bars))
    lows = np.minimum(opens, closes) - np.abs(rng.normal(0, volatility * 0.5, bars))
    spread_points = np.round(rng.uniform(6, 18, bars)).astype(int)
    times = [start + timedelta(minutes=index) for index in range(bars)]
    round_to = digits
    return {
        "time_utc": [stamp.isoformat() for stamp in times],
        "open": [round(float(value), round_to) for value in opens],
        "high": [round(float(value), round_to) for value in highs],
        "low": [round(float(value), round_to) for value in lows],
        "close": [round(float(value), round_to) for value in closes],
        "tick_volume": [int(value) for value in rng.integers(20, 160, bars)],
        "spread_points": [int(value) for value in spread_points],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("demo_dataset"))
    parser.add_argument("--bars", type=int, default=900)
    parser.add_argument("--seed", type=int, default=20260101)
    parser.add_argument("--start", default="")
    args = parser.parse_args()

    start = (
        datetime.fromisoformat(args.start).replace(tzinfo=UTC)
        if args.start
        else (datetime.now(tz=UTC) - timedelta(minutes=args.bars)).replace(second=0, microsecond=0)
    )
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    import pandas as pd

    manifest = {"synthetic": True, "generated_at": start.isoformat(), "bars": args.bars, "symbols": {}}
    for index, (symbol, (price, volatility, digits)) in enumerate(DEFAULT_SYMBOLS.items()):
        payload = generate_symbol(
            symbol,
            bars=args.bars,
            start=start,
            base_price=price,
            volatility=volatility,
            digits=digits,
            seed=args.seed + index,
        )
        frame = pd.DataFrame({**payload, "symbol": symbol})
        target = output / f"{symbol}_M1.csv"
        frame.to_csv(target, index=False)
        manifest["symbols"][symbol] = {
            "rows": args.bars,
            "first_utc": start.isoformat(),
            "last_utc": (start + timedelta(minutes=args.bars - 1)).isoformat(),
            "file": target.name,
        }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Synthetic dataset written to {output} ({args.bars} bars per symbol)")
    print("This dataset is artificial and is only for UI/demo and tests.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
