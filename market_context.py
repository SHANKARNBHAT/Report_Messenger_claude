"""
Market context stamped on each paper position when the Auto trader first sees it open (within one 15-minute run of
its entry), and carried into its closed trade as "context", so the results can be sliced by market condition later
(the scorecard / Breakdown): is a strategy only good when VIX is high, or NIFTY above its 20-day average?

  vix          India VIX at the time (global_cues.india_vix)
  vix_rank     where that VIX sits in its last year, 0-100
  nifty_day    NIFTY's change on the day, %
  nifty_sma20  NIFTY against its 20-day average, % (above > 0)
  range_pct    the morning predictor's expected NIFTY range (pre-open/nifty/<date>.json) as % of its middle
  dte          days from the entry to the option's expiry (options only)
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path


def nifty_vs_sma20() -> float | None:
    import futures_simulator as fs

    try:
        result = fs.yahoo_chart("^NSEI", "1d", "3mo")
        closes = [c for c in result["indicators"]["quote"][0]["close"] if c is not None]
        price = result["meta"]["regularMarketPrice"]
    except Exception:  # noqa: BLE001 (any failure: no value)
        return None
    if len(closes) < 21 or not price:
        return None
    sma = sum(closes[-20:]) / 20
    return round(100 * (price / sma - 1), 2)


def expected_range(data_dir: Path, day: str) -> float | None:
    path = Path(data_dir) / "pre-open" / "nifty" / f"{day}.json"
    try:
        low, high = json.loads(path.read_text(encoding="utf-8"))["range"]
        return round(100 * (high - low) / ((high + low) / 2), 2)
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError):
        return None


def now(data_dir: Path, day: str) -> dict:
    """The context right now; a value that can't be read is left out."""
    import futures_simulator as fs

    out: dict = {}
    try:
        import global_cues

        vix = global_cues.india_vix()
        if vix:
            out["vix"], out["vix_rank"] = round(vix["price"], 2), round(vix["rank"])
    except Exception:  # noqa: BLE001
        pass
    for key, value in (("nifty_day", fs.nifty_change()), ("nifty_sma20", nifty_vs_sma20()),
                       ("range_pct", expected_range(data_dir, day))):
        if value is not None:
            out[key] = value
    return out


def dte(position: dict, tz) -> int | None:
    """Days from the position's entry to its expiry (an option), else None."""
    try:
        entered = datetime.fromtimestamp(position["time"] / 1000, tz).date()
        return (datetime.fromisoformat(position["expiry"]).date() - entered).days
    except (KeyError, TypeError, ValueError):
        return None


def stamp(positions: list[dict], data_dir: Path, day: str, tz) -> int:
    """Give each open position without a context the current one; how many were stamped."""
    fresh = [p for p in positions if "context" not in p]
    if not fresh:
        return 0
    context = now(data_dir, day)
    for p in fresh:
        p["context"] = {**context, **({"dte": d} if (d := dte(p, tz)) is not None else {})}
    return len(fresh)
