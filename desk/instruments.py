"""What can be traded: NIFTY, BANKNIFTY and the F&O stocks, each with its lot size and strike gap.

Stocks: Dhan security ids and strike gaps from strike_steps.json, lot sizes from "futures stocks.csv" (the trading
app's own files, next to report_app.py)."""

from __future__ import annotations

import csv
import json
from functools import lru_cache
from pathlib import Path

import dhan_data as dd

HERE = Path(__file__).parent.parent  # the repo root
INDEX_LOTS = {"NIFTY": 65, "BANKNIFTY": 30}


@lru_cache(maxsize=1)
def _lots() -> dict[str, int]:
    out = {}
    with open(HERE / "futures stocks.csv", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                out[row["Symbol"].strip()] = int(float(row["Lot size"]))
            except (KeyError, ValueError):
                continue
    return out | INDEX_LOTS


@lru_cache(maxsize=1)
def _steps() -> dict:
    return json.loads((HERE / "strike_steps.json").read_text(encoding="utf-8"))


def names() -> list[str]:
    """The indices first, then the stocks with an id, a strike gap and a lot size, A to Z."""
    saved, lots = _steps(), _lots()
    stocks = sorted(s for s in saved["steps"] if s in saved.get("ids", {}) and s in lots)
    return [*dd.INDICES, *stocks]


def underlying(name: str) -> dict:
    """The dhan_data underlying dict, with "lot" added."""
    if name in dd.INDICES:
        return {**dd.INDICES[name], "lot": INDEX_LOTS[name]}
    saved = _steps()
    return {**dd.stock(name, saved["ids"][name], saved["steps"][name]), "lot": _lots()[name]}
