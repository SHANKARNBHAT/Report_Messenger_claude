"""
Frank Ochoa's Central Pivot Range (Secrets of a Pivot Boss), per week, month, calendar quarter and calendar year,
from daily candles (start, open, high, low, close).

A period's CPR comes from the previous finished period's high, low and close:
    Pivot = (H + L + C) / 3,  BC = (H + L) / 2,  TC = 2 * Pivot - BC   (top / bottom: the higher / lower of BC, TC)
The rules the Pre open page reads from it:
  * width: a narrow CPR (narrow for this stock and period) points to a trending period, a wide one to a range;
  * the open above the CPR is bullish, below bearish, inside undecided; the CPR then acts as support / resistance;
  * the two-period relationship: this CPR against the last one (higher / lower value, overlapping, inside: a
    breakout is coming, outside: sideways);
  * a virgin CPR: last period's CPR that price never traded through in that period; a magnet price tends to
    come back to.
"""

from __future__ import annotations

from datetime import date, datetime

import dhan_data

PERIODS = {"Weekly": "W", "Monthly": "M", "3M": "Q", "1Y": "Y"}  # the Pre open page's period names, short names
NARROW, WIDE = 0.25, 0.75  # a width in this stock's lowest (highest) quarter of the period's widths
MIN_HISTORY = 6  # widths needed to call a CPR narrow or wide


def period_key(d: date, period: str) -> tuple:
    if period == "Weekly":
        return tuple(d.isocalendar()[:2])
    if period == "Monthly":
        return d.year, d.month
    if period == "3M":
        return d.year, (d.month - 1) // 3
    return (d.year,)


def finished(daily: list, today: date, period: str) -> list[tuple]:
    """[(key, high, low, close)] of the whole periods before today's, oldest first; the first one is left out (the
    candles may start part-way through it)."""
    out: dict[tuple, list] = {}
    now_key = period_key(today, period)
    for t, o, h, l, c in daily:
        d = datetime.fromtimestamp(t, dhan_data.IST).date()
        k = period_key(d, period)
        if k >= now_key:
            continue
        if k not in out:
            out[k] = [h, l, c]
        else:
            row = out[k]
            row[0], row[1], row[2] = max(row[0], h), min(row[1], l), c
    return [(k, *v) for k, v in list(out.items())[1:]]


def levels(h: float, l: float, c: float) -> dict:
    pivot = (h + l + c) / 3
    bc = (h + l) / 2
    tc = 2 * pivot - bc
    top, bottom = max(tc, bc), min(tc, bc)
    return {"Pivot": pivot, "TC": tc, "BC": bc, "Top": top, "Bottom": bottom,
            "Width %": (top - bottom) / pivot * 100 if pivot else 0.0}


def relation(cur: dict, prev: dict) -> str:
    """This CPR against the last one (Ochoa's two-day relationship, per period)."""
    if cur["Bottom"] > prev["Top"]:
        return "Higher value"
    if cur["Top"] < prev["Bottom"]:
        return "Lower value"
    if cur["Top"] <= prev["Top"] and cur["Bottom"] >= prev["Bottom"]:
        return "Inside" if (cur["Top"], cur["Bottom"]) != (prev["Top"], prev["Bottom"]) else "Unchanged"
    if cur["Top"] >= prev["Top"] and cur["Bottom"] <= prev["Bottom"]:
        return "Outside"
    return "Overlapping higher" if cur["Pivot"] > prev["Pivot"] else "Overlapping lower"


RELATION_TILT = {"Higher value": 1, "Overlapping higher": 1, "Lower value": -1, "Overlapping lower": -1}


def read(daily: list, today: date) -> dict[str, dict]:
    """{period: this period's CPR, its width rank, the relationship to the last one and the virgin CPR} for each of
    PERIODS (left out where the candles don't reach back far enough)."""
    out = {}
    for period in PERIODS:
        done = finished(daily, today, period)
        if not done:
            continue
        cur = levels(*done[-1][1:])
        # The widths of every earlier period's CPR (each from the one before), for narrow / wide.
        widths = [levels(*a[1:])["Width %"] for a in done[:-1]]
        rank = sum(w < cur["Width %"] for w in widths) / len(widths) if len(widths) >= MIN_HISTORY else None
        size = "" if rank is None else "Narrow" if rank <= NARROW else "Wide" if rank >= WIDE else "Normal"
        row = cur | {"Rank": rank, "Size": size, "Relation": "", "Virgin": None}
        if len(done) >= 2:
            prev = levels(*done[-2][1:])
            row["Relation"] = relation(cur, prev)
            # Last period's CPR (from the one before it) never traded through during last period: virgin.
            h, l = done[-1][1], done[-1][2]
            if l > prev["Top"] or h < prev["Bottom"]:
                row["Virgin"] = prev["Pivot"]
        out[period] = row
    return out


def where(price: float, row: dict) -> str:
    return "above" if price > row["Top"] else "below" if price < row["Bottom"] else "inside"


def bias(row: dict, op: float, now: float | None = None) -> str:
    """Bullish / Bearish / Range / Mixed from where the price (the last, else the open) sits and the relationship."""
    side = where(now if now is not None else op, row)
    tilt = RELATION_TILT.get(row["Relation"], 0)
    if side == "above":
        return "Bullish" if tilt >= 0 else "Mixed"
    if side == "below":
        return "Bearish" if tilt <= 0 else "Mixed"
    return "Range"
