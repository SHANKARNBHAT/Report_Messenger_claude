"""
The weekly and monthly volume profile of one option contract, drawn on its CE / PE chart (option_charts.ha_chart):
POC, VAH, VAL and High lines and the volume at each price as bars from the chart's left edge. Made from Dhan's 15-minute
candles of the contract's own premium with volume_profile.py's sums (each candle's volume spread evenly over its
range, 70% value area). Unlike the stocks' stored profiles, "This week" and "This month" run up to now.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import numpy as np
import plotly.graph_objects as go
import streamlit as st

import dhan_data as dd
import volume_profile as vp

# Period -> (short name on the chart, colour, side of the chart its labels are on)
PERIODS = {"This week": ("W", "#7b3fb5", "right"), "This month": ("M", "#0e8f9e", "left"),
           "Last week": ("LW", "#b07ad6", "right"), "Last month": ("LM", "#5fb3bd", "left")}
DEFAULT = ("This week", "This month")
DAYS = 62  # calendar days of candles: always back to the 1st of last month
ROWS = 50  # price rows from the period's low to its high
LEVELS = {"POC": "solid", "VAH": "dot", "VAL": "dot", "High": "dash"}  # level -> its line
TARGETS = ("VAH", "High")  # offered as a paper trade's target when above the premium
TICK = 0.05  # NSE's smallest option price step
WIDEST = 0.28  # the longest volume bar, as a share of the chart's width
MARGIN = 0.15  # levels and rows this share of the candles' range beyond them are still drawn


@st.cache_data(ttl=300, show_spinner=False)  # its own longer cache: the charts' candles are asked every minute
def load_history(security_id: int, instrument: str) -> list[tuple]:
    return dd.candles(security_id, minutes=15, days=DAYS, instrument=instrument)


def spans(today: date) -> dict[str, tuple[date, date]]:
    """Period -> its first and last day; weeks start on Monday."""
    week, month = today - timedelta(days=today.weekday()), today.replace(day=1)
    month_end = month - timedelta(days=1)
    return {"This week": (week, today), "This month": (month, today),
            "Last week": (week - timedelta(days=7), week - timedelta(days=1)),
            "Last month": (month_end.replace(day=1), month_end)}


def one_profile(bars: list[tuple]) -> dict | None:
    """POC, VAH, VAL and High of (start, open, high, low, close, volume) bars, with the price rows' "edges" and
    volumes ("bins"); None when nothing traded."""
    traded = [b for b in bars if (b[5] or 0) > 0]
    if not traded:
        return None
    high, low, volume = (np.array([b[k] for b in traded], dtype=float) for k in (2, 3, 5))
    step = max(round((high.max() - low.min()) / ROWS / TICK) * TICK, TICK)
    edges, bins = vp.profile(high, low, volume, step)
    poc, bottom, top = vp.value_area(bins)
    return {"POC": round(float(edges[poc] + edges[poc + 1]) / 2, 2), "VAH": round(float(edges[top + 1]), 2),
            "VAL": round(float(edges[bottom]), 2), "High": round(float(high.max()), 2),
            "edges": edges, "bins": bins}


def profiles(bars: list[tuple], periods, today: date) -> dict[str, dict]:
    """{period: one_profile} of the `periods` in which the contract traded."""
    out = {}
    for period in periods:
        first, last = spans(today)[period]
        found = one_profile([b for b in bars if first <= datetime.fromtimestamp(b[0], dd.IST).date() <= last])
        if found:
            out[period] = found
    return out


def picker(prefix: str) -> list[str]:
    """The periods to draw, picked above the charts; `prefix`: the page's."""
    return st.pills("Volume profile", list(PERIODS), selection_mode="multi", default=list(DEFAULT),
                    key=f"{prefix}-leg-vp",
                    help="The contract's own volume at each premium: POC (solid), VAH and VAL (dotted: the 70% value "
                         "area), High (dashed) and the volume bars at the left. Premiums lose time value, so an old level can stand "
                         "for a different index / stock price than now: the weekly one is the more useful.") or []


def for_contract(security_id: int, instrument: str, periods) -> dict[str, dict]:
    """The contract's profiles; {} with none picked. If Dhan does not answer, the last ones it gave, else {}: the
    chart shows without them."""
    if not periods:
        return {}
    import option_charts as oc  # the last data when Dhan does not answer

    try:
        bars = oc.fetch(load_history, int(security_id), instrument)
    except dd.DhanError as e:
        st.caption(f"No volume profile: {e}")
        return {}
    return profiles(bars, periods, datetime.now(dd.IST).date())


def targets(found: dict[str, dict], price: float) -> dict[str, float]:
    """{"W VAH": level, ...}: each period's VAH and High above `price`: the VAHs first (the Highs are reached less
    often), each nearest first; of equal ones the first."""
    above = sorted((TARGETS.index(level), p[level], f"{PERIODS[period][0]} {level}")
                   for period, p in found.items() for level in TARGETS if p[level] > price)
    out: dict[str, float] = {}
    for _, value, name in above:
        if value not in out.values():
            out[name] = value
    return out


def draw(figure: go.Figure, found: dict[str, dict], low: float, high: float) -> None:
    """The profiles on a chart whose candles run from `low` to `high`. Far levels and rows are left out, as they
    would squash the candles (caption() has every level)."""
    if not found:
        return
    room = (high - low) * MARGIN
    floor, ceiling = low - room, high + room
    for period, p in found.items():
        short, color, side = PERIODS[period]
        middle = (p["edges"][:-1] + p["edges"][1:]) / 2
        near = (middle >= floor) & (middle <= ceiling) & (p["bins"] > 0)
        if near.any():
            figure.add_trace(go.Bar(  # hover skipped: a tap still picks the candle's price, not a bar's
                x=p["bins"][near] / p["bins"].max(), y=middle[near], width=p["edges"][1] - p["edges"][0],
                orientation="h", xaxis="x2", name=f"{period} volume", hoverinfo="skip",
                marker=dict(color=color, opacity=0.22, line=dict(width=0))))
        for level, dash in LEVELS.items():
            if floor <= p[level] <= ceiling:
                figure.add_hline(y=p[level], line=dict(color=color, width=1.6 if level == "POC" else 1,
                                                       dash=dash),
                                 annotation_text=f"{short} {level} {p[level]:,.2f}",
                                 annotation_position=f"top {side}", annotation_font=dict(size=9, color=color))
    figure.update_layout(barmode="overlay", xaxis2=dict(overlaying="x", range=[0, 1 / WIDEST], visible=False,
                                                        fixedrange=True))


def caption(found: dict[str, dict], periods) -> None:
    """Every level in words, also those too far from the candles to be drawn."""
    if periods:
        st.caption(" · ".join(
            f"**{period}** POC {p['POC']:,.2f}, VAH {p['VAH']:,.2f}, VAL {p['VAL']:,.2f}, High {p['High']:,.2f}"
            if (p := found.get(period)) else f"**{period}** no volume" for period in periods))
