"""
A CASH page stock's chart data, end of day only and without Dhan (stock_chart_page.py, ?cash=1):
  * daily_bars()   the stock's daily candles from Yahoo (NSE, about 2 years; no login), today's while the market
                   is open included.
  * profile_row()  its volume profile levels (Weekly, Monthly, 3M, 6M, 1Y, 2Y: POC, VAH, VAL, High, Low) as
                   volume_profile.py works them out, but on the daily bars: each day's volume spread evenly from
                   its low to its high, so coarser than the hourly-bar levels of the futures stocks (a week is
                   only 5 bars).
  * cprs()         its Weekly / Monthly / Quarterly / Yearly CPR from the finished daily candles (cpr.read).
"""

from __future__ import annotations

from datetime import date, datetime
from urllib.parse import quote

import pandas as pd
import requests

import cpr
import volume_profile as vp

RANGE = "2y"


def daily_bars(symbol: str) -> list[tuple]:
    """(start epoch, open, high, low, close, volume) daily candles of an NSE stock, oldest first."""
    reply = requests.get(vp.YAHOO_CHART_URL.format(quote(f"{symbol}.NS", safe="")),
                         params={"interval": "1d", "range": RANGE}, headers=vp.HEADERS, timeout=30)
    if reply.status_code == 404:
        return []
    reply.raise_for_status()
    result = (reply.json()["chart"]["result"] or [None])[0]
    if not result or not result.get("timestamp"):
        return []
    q = result["indicators"]["quote"][0]
    rows = zip(result["timestamp"], q["open"], q["high"], q["low"], q["close"], q["volume"])
    return [(int(t), o, h, l, c, v or 0) for t, o, h, l, c, v in rows if None not in (o, h, l, c)]


def _day(t: int) -> date:
    return datetime.fromtimestamp(t, vp.IST).date()


def profile_row(symbol: str, bars: list[tuple]) -> dict:
    """The stock's levels as a row of volume_profile_levels.json ("Weekly POC", ...); {} without bars."""
    if not bars:
        return {}
    frame = pd.DataFrame(bars, columns=["t", "open", "high", "low", "close", "volume"])
    frame.index = pd.to_datetime(frame.pop("t"), unit="s", utc=True).dt.tz_convert(vp.IST)
    frame = vp.after_last_gap(frame.astype(float))
    end = vp.last_settled_day(datetime.now(vp.IST))
    frame = frame[frame.index.tz_localize(None).normalize() <= end]
    return vp.stock_levels(symbol, frame, end) if not frame.empty else {}


def cprs(bars: list[tuple], today: date) -> dict:
    """{period: CPR} for `today` from the daily candles before it."""
    return cpr.read([list(b[:5]) for b in bars if _day(b[0]) < today], today)
