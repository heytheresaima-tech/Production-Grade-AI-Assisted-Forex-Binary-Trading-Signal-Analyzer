"""Historical M1 dataset I/O used by research and replay.

A *dataset* is a directory (or a single CSV/Parquet file) containing M1 bars
with at least ``symbol,time_utc,open,high,low,close``. ``tick_volume`` and
``spread_points`` are optional. Every dataset export writes a JSON manifest so a
research report can be traced back to exact inputs (row counts, date ranges,
file hashes).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from binary_bot.core.exceptions import DataUnavailableError
from binary_bot.data.models import BarSeries
from binary_bot.utils.logging import get_logger
from binary_bot.utils.timeutil import ensure_utc

COLUMNS = ("symbol", "time_utc", "open", "high", "low", "close", "tick_volume", "spread_points")


@dataclass(frozen=True, slots=True)
class DatasetManifest:
    """Provenance record for a bar dataset."""

    path: str
    created_at: str
    symbols: dict[str, dict[str, Any]]
    sha256: str
    synthetic: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "created_at": self.created_at,
            "sha256": self.sha256,
            "synthetic": self.synthetic,
            "symbols": self.symbols,
        }


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def bars_to_frame(series: BarSeries) -> pd.DataFrame:
    frame = series.to_dataframe().reset_index()
    frame.insert(0, "symbol", series.symbol)
    return frame


def export_bars(series_by_symbol: dict[str, BarSeries], directory: Path, *, synthetic: bool = False) -> Path:
    """Write one CSV per symbol plus ``manifest.json``.

    ``synthetic`` marks artificially generated data. It travels with the
    dataset so the UI can never present a demo dataset as market data.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    counts: dict[str, dict[str, Any]] = {}
    hashes: list[str] = []
    for symbol, series in sorted(series_by_symbol.items()):
        if series.is_empty:
            continue
        frame = bars_to_frame(series)
        target = directory / f"{symbol}_M1.csv"
        frame.to_csv(target, index=False)
        counts[symbol] = {
            "rows": len(series),
            "first_utc": series.first_time_utc.isoformat() if series.first_time_utc else None,
            "last_utc": series.last_time_utc.isoformat() if series.last_time_utc else None,
            "file": target.name,
        }
        hashes.append(_hash_file(target))
    combined = hashlib.sha256("".join(sorted(hashes)).encode()).hexdigest()
    manifest = DatasetManifest(
        path=str(directory),
        created_at=datetime.now(tz=ensure_utc(datetime.now()).tzinfo).isoformat(),
        symbols=counts,
        sha256=combined,
        synthetic=synthetic,
    )
    (directory / "manifest.json").write_text(json.dumps(manifest.to_dict(), indent=2), encoding="utf-8")
    return directory


def _normalise_frame(frame: pd.DataFrame, symbol: str | None) -> dict[str, BarSeries]:
    frame = frame.copy()
    if "symbol" not in frame.columns:
        if symbol is None:
            raise DataUnavailableError("Dataset has no 'symbol' column and no symbol was given")
        frame["symbol"] = symbol
    frame.columns = [str(column).strip().lower() for column in frame.columns]
    if "time_utc" not in frame.columns:
        candidates = [column for column in frame.columns if "time" in column]
        if not candidates:
            raise DataUnavailableError("Dataset is missing a time column")
        frame = frame.rename(columns={candidates[0]: "time_utc"})
    missing = {"symbol", "time_utc", "open", "high", "low", "close"} - set(frame.columns)
    if missing:
        raise DataUnavailableError(f"Dataset is missing required columns: {sorted(missing)}")
    if pd.api.types.is_datetime64_any_dtype(frame["time_utc"]):
        frame["time_utc"] = pd.to_datetime(frame["time_utc"], utc=True)
    else:
        frame["time_utc"] = pd.to_datetime(frame["time_utc"], utc=True, errors="coerce", format="ISO8601")
    frame = frame.dropna(subset=["time_utc", "open", "high", "low", "close"])
    frame = frame.sort_values(["symbol", "time_utc"])
    result: dict[str, BarSeries] = {}
    for symbol_name, group in frame.groupby("symbol", sort=True):
        indexed = group.set_index("time_utc")
        for column in ("open", "high", "low", "close", "tick_volume", "spread_points"):
            if column not in indexed.columns:
                indexed[column] = 0.0
            indexed[column] = pd.to_numeric(indexed[column], errors="coerce")
        indexed = indexed.dropna(subset=["open", "high", "low", "close"])
        if indexed.empty:
            continue
        series = BarSeries.from_dataframe(str(symbol_name).upper(), indexed)
        result[str(symbol_name).upper()] = series
    if not result:
        raise DataUnavailableError("Dataset contains no usable rows")
    return result


def load_bars(path: Path, symbol: str | None = None) -> dict[str, BarSeries]:
    """Load a dataset from a CSV/Parquet file or a directory of CSVs."""
    path = Path(path)
    if path.is_dir():
        frames = []
        files = sorted(list(path.glob("*.csv")) + list(path.glob("*.parquet")))
        if not files:
            raise DataUnavailableError(f"No CSV/Parquet files found in {path}")
        for file in files:
            frame = pd.read_parquet(file) if file.suffix == ".parquet" else pd.read_csv(file)
            if "symbol" not in frame.columns:
                frame["symbol"] = file.name.split("_")[0].upper()
            frames.append(frame)
        return _normalise_frame(pd.concat(frames, ignore_index=True), symbol)
    if not path.is_file():
        raise DataUnavailableError(
            f"Replay dataset not found: {path}",
            hint="Set app.replay_dataset to a CSV/Parquet file or a directory of CSVs",
        )
    frame = pd.read_parquet(path) if path.suffix == ".parquet" else pd.read_csv(path)
    return _normalise_frame(frame, symbol)


def align_symbols(series_by_symbol: dict[str, BarSeries], symbols: Iterable[str]) -> dict[str, BarSeries]:
    """Return only the requested symbols, sorted."""
    result: dict[str, BarSeries] = {}
    for symbol in symbols:
        series = series_by_symbol.get(symbol.upper())
        if series is not None and not series.is_empty:
            result[symbol.upper()] = series
    if not result:
        raise DataUnavailableError("None of the configured symbols exist in the dataset")
    return result


def summarise(series_by_symbol: dict[str, BarSeries]) -> dict[str, dict[str, Any]]:
    summary: dict[str, dict[str, Any]] = {}
    for symbol, series in sorted(series_by_symbol.items()):
        summary[symbol] = {
            "rows": len(series),
            "first_utc": series.first_time_utc.isoformat() if series.first_time_utc else None,
            "last_utc": series.last_time_utc.isoformat() if series.last_time_utc else None,
        }
    return summary


def load_manifest(directory: Path) -> DatasetManifest | None:
    path = Path(directory) / "manifest.json"
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        get_logger("research").warning("Unreadable dataset manifest: %s", path)
        return None
    return DatasetManifest(
        path=str(payload.get("path", directory)),
        created_at=str(payload.get("created_at", "")),
        symbols=dict(payload.get("symbols", {})),
        sha256=str(payload.get("sha256", "")),
    )
