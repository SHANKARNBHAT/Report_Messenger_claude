"""
Pre open page: the F&O stocks whose opening price jumps across a daily SMA (5, 14, 20, 50, 200), and
whether it lifts the RSI (14) above 60 (or drops it below 40) on 2H, 4H and Daily (pre_open.py).

The GitHub workflow (pre_open.yml) works it out by itself every trading morning and saves it on the
auto-trader-data branch (pre-open/<date>.json); this page shows the latest. "Run it here" does the same
from the page, for a morning the workflow missed.
"""

from __future__ import annotations

import numbers
import importlib
import json
import os
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import requests
import streamlit as st

import dhan_data
import futures_simulator as fs
import nse_daily
import candle_store as cs
import chart_marks
import cpr
import pre_open as po
import lazy_tabs
import predictions
from vp_rules import (BIAS_MARK, CPR_RULES, TARGET_PERIODS, VIEW_PERIODS, VP_NAMES, VP_RULES, half_hours,
                      nearest_level, rule_rows, rules_prompt, view, vp_rule)
from ai_brief import render_ai_brief

# Streamlit Cloud keeps imported modules in memory when it pulls new code, so a pre_open.py changed
# since the server started is reloaded here (else the 15m history is never loaded and the page stays empty).
if Path(po.__file__).stat().st_mtime > getattr(po, "_loaded_at", 0):
    po = importlib.reload(po)
    po._loaded_at = Path(po.__file__).stat().st_mtime
import chartink_dashboard

# The same for chartink_dashboard.py (the VOLUME PROFILE tab's show_volume_profile).
if Path(chartink_dashboard.__file__).stat().st_mtime > getattr(chartink_dashboard, "_loaded_at", 0):
    chartink_dashboard = importlib.reload(chartink_dashboard)
    chartink_dashboard._loaded_at = Path(chartink_dashboard.__file__).stat().st_mtime
from chartink_dashboard import OPTIONS_SNAPSHOT, VOLUME_PROFILE_TAB, fetch_volume_profile, show_volume_profile

CACHE = os.path.join(po.HERE, ".pre_open_cache.json")
DAYS_BACK = 7


@st.cache_data(ttl=120, show_spinner=False)
def saved(day: str) -> dict | None:
    """The workflow's result for `day`, or None."""
    try:
        response = fs.data_file(f"{po.FOLDER}/{day}.json")
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError):
        return None


@st.cache_data(ttl=300, show_spinner=False)
def profile_rows() -> dict:
    """{symbol: its volume profile levels} (the VOLUME PROFILE tab's file; made once a day)."""
    return {r["Symbol"]: r for r in fetch_volume_profile()["stocks"]}


def latest() -> dict | None:
    day = datetime.now(dhan_data.IST).date()
    for back in range(DAYS_BACK):
        found = saved((day - timedelta(days=back)).isoformat())
        if found:
            return found
    return None


def load_cache() -> dict:
    try:
        with open(CACHE, encoding="utf-8") as f:
            data = json.load(f)
        return data if data.get("date") == po.today() else {}
    except (OSError, ValueError):
        return {}


def colour(v):
    if isinstance(v, str) and ("UP" in v or "▲" in v):
        return "background-color: #d9f2e3; color: #0b6b3a; font-weight: 600"
    if isinstance(v, str) and ("DOWN" in v or "▼" in v):
        return "background-color: #fbe0e0; color: #9b1c1c; font-weight: 600"
    return ""


TABS = {"15m": "15m", "2H": "2H", "4H": "4H", "D": "Daily"}
RSI_MARK = {"▲": "▲60", "▼": "▼40"}


def crosses(row: pd.Series, tf: str) -> str:
    """What the open crossed on one timeframe: "SMA ▲14 ▲20 · RSI ▲60" ("" for nothing)."""
    if f"SMA cross {tf}" not in row or pd.isna(row[f"SMA cross {tf}"]):
        return ""  # a result saved before this timeframe was added
    rsi = next((RSI_MARK[x[0]] for x in row["RSI cross"].split() if x[1:] == tf), "")
    return " · ".join(x for x in (f"SMA {row[f'SMA cross {tf}']}" if row[f"SMA cross {tf}"] else "",
                                  f"RSI {rsi}" if rsi else "") if x)


def on_phone() -> bool:
    """True when the page is open in a phone's browser (by its user agent), for the phone-only layouts;
    a desktop or a tablet gets the usual ones."""
    try:
        agent = st.context.headers.get("User-Agent", "")
    except Exception:  # no request headers (as in tests): the desktop layout
        return False
    return "Mobi" in agent or ("Android" in agent and "Tablet" not in agent)


CHART_PAGE = "/chart"  # stock_chart_page.py: one stock's chart on a page of its own


def chart_url(stock: str, tf: str = "15m") -> str:
    """This app's chart of the stock (stock_chart_page.py) on `tf`."""
    return f"{CHART_PAGE}?stock={quote(stock, safe='')}&tf={tf}"


def chart_links(frame: pd.DataFrame, tf: str = "15m") -> pd.DataFrame:
    """The frame with each Stock as a link to its Chartink chart, with the OPTIONS pages' snapshot
    (chartink_dashboard.OPTIONS_SNAPSHOT), and after it Chart: a link opening this app's chart of the stock
    (on `tf`) in a new browser tab."""
    out = frame.assign(Stock=frame["Stock"].map(lambda s: f"{OPTIONS_SNAPSHOT}&symbol={quote(s, safe='')}"))
    if "Chart" not in out:
        out.insert(out.columns.get_loc("Stock") + 1, "Chart",
                   frame["Stock"].map(lambda s: f"{CHART_PAGE}?stock={quote(s, safe='')}&tf={tf}"))
    return out


def num_fmt(spec: str):
    """A Styler formatter: `spec` for a number, other cells as they are (a blank stays blank instead of crashing)."""
    return lambda v: spec.format(v) if isinstance(v, numbers.Real) and not isinstance(v, bool) and v == v else (
        "" if v is None or v != v else v)


# The Stock column shows the symbol out of its chart link (chart_links).
STOCK_LINK = {"Stock": st.column_config.LinkColumn("Stock", display_text=r"[?&]symbol=([^&]+)$",
                                                   help="Opens the chart"),
              "Chart": st.column_config.LinkColumn("Chart", display_text="📈", width="small",
                                                   help="Opens the stock's chart with its volume profile levels "
                                                        "in a new browser tab")}


def table(frame: pd.DataFrame, cols: list[str], marked: list[str], key: str) -> None:
    # The first-candle check and the "still holding" ones after the Stock; the nearest volume profile levels
    # after the Gap %.
    cols = cols[:1] + [c for c in frame if c in CHECKS.values() or c.startswith("Held ") or c in ("Holding now", "Trend")] + cols[1:]
    vp = [c for c in frame if c.startswith(("▲ ", "▼ "))]
    at = cols.index("Gap %") + 1 if "Gap %" in cols else len(cols)
    cols = cols[:at] + vp + cols[at:]
    st.dataframe(chart_links(frame[cols]).style.map(colour, subset=marked)
                 .format({"Prev close": "{:.2f}", "Open": "{:.2f}", "Gap %": "{:+.2f}"}
                         | {c: "{:.2f}" for c in vp if c.endswith(" %")}, na_rep=""),
                 hide_index=True, width="stretch", height=min(600, 40 + 35 * len(frame)), key=key,
                 column_config=STOCK_LINK)


# Each tab's volume profile period for the nearest levels: 15m the Weekly, 2H / 4H the Monthly, Daily the 3M.
VP_PERIODS = {"15m": ("Weekly",), "2H": ("Monthly",), "4H": ("Monthly",), "D": ("3M", "1Y")}


TARGETS_TAB = "TARGETS"



# The TARGETS tab's chart: (Dhan bar minutes, days fetched, candle minutes to build, candles shown) per timeframe.
CHART_TFS = {"15m": (15, 20, None, 125), "2H": (60, 90, 120, 120), "4H": (60, 90, 240, 100), "D": ("D", 500, None, 200),
             "W": ("D", 800, None, 110)}  # Weekly: grouped from the daily candles (week_bars)
CHART_TF_NAMES = TABS | {"W": "Weekly"}
# The candles each timeframe opens with in view (the rest of CHART_TFS's are a pan to the left away), a few
# empty candle widths right of the last.
CHART_VIEW = {"15m": 75, "2H": 60, "4H": 50, "D": 120, "W": 80}
CHART_VIEW_RIGHT = 2  # the chart's timeframe names (TABS, the page's tabs, has no Weekly)
CHART_SMAS = {8: "#f59e0b", 20: "#2563eb", 50: "#9333ea"}
SMA_WIDTHS = {8: 2, 20: 4, 50: 6}  # thicker for the longer SMAs, to tell them apart
DAILY_ONLY_SMAS = {200: ("#ef4444", 8)}  # the Daily chart's SMA 200 (colour, width): on no other timeframe
# Anchored VWAPs: from the start of the 200th / 400th trading day back, on every timeframe (anchored_vwaps).
AVWAP_COLOURS = {200: "#0891b2", 400: "#65a30d"}
# RSI 14 and its SMA 14 in a pane under the candles (RSI_PANE of the chart's height), 40 / 60 dotted.
LEGEND_ROW = 24  # px a row of the chart's legend takes (under the chart: show_chart)
RSI_LENGTH, RSI_COLOUR, RSI_SMA_COLOUR, RSI_LINES, RSI_PANE = 14, "#7c3aed", "#374151", (40, 60), 0.22
LEVEL_COLOURS = {"Weekly": "#e91e63", "Monthly": "#0d9488", "3M": "#f97316", "6M": "#64748b", "1Y": "#7c3aed",
                 "2Y": "#92400e"}
# Short names on the chart's level labels, so labels of nearby levels overlap less.
LEFT_LABELS = {"3M", "6M", "1Y", "2Y"}  # labelled inside the chart's left edge; Weekly / Monthly in its right margin
SHORT_PERIODS = {"Weekly": "W", "Monthly": "M", "3M": "Q", "6M": "6M", "1Y": "Y", "2Y": "2Y"}
# The levels every chart opens with (the Levels box can add 6M or take any off).
CHART_LEVELS = ["Weekly", "Monthly", "3M", "1Y", "2Y"]
LEVEL_DASH = {"POC": "solid", "VAH": "dash", "VAL": "dash", "LV top": "dot", "LV bottom": "dot"}


@st.cache_resource(ttl=12 * 3600, show_spinner=False)
def stored_candles(day: str, stamp: str) -> tuple[str | None, dict]:
    """(its day, {kind: {symbol: bars}}) of the newest past-candles file the Pre open workflow saved (in the
    last 7 days); kept all day (`stamp` changes at 9:15, by when the morning's is saved), shared and
    not copied (cache_resource: read only)."""
    for d in cs.last_days(7, date.fromisoformat(day)):
        try:
            response = fs.data_file(cs.file_name(d))
            if response.status_code == 200:
                return d, cs.load(response.content)["kinds"]
        except (requests.RequestException, OSError, ValueError, KeyError):
            continue
    return None, {}


@st.cache_data(ttl=12 * 3600, show_spinner=False)
def fetched_past(sid: int, day: str) -> dict[str, list]:
    """A stock's past candles from Dhan, when no saved file has it: once a day."""
    return {kind: cs.past(sid, kind, day) for kind in cs.KINDS}


def past_of(stock: str, sid: int) -> tuple[str, dict[str, list]]:
    """(the day its new bars start, {kind: the stock's candles before it})."""
    day = po.today()
    since, kinds = stored_candles(day, cs.bucket(None))
    if since and stock in kinds.get("15", {}):
        return since, {kind: kinds[kind].get(stock, []) for kind in cs.KINDS}
    return day, fetched_past(sid, day)


@st.cache_resource(show_spinner=False)
def recent_store() -> dict:
    """{since: (when fetched, {symbol: 15-minute bars since `since`})}: today's bars, shared by every tab
    and every visitor."""
    return {}


def recent_bars(stocks: list[tuple[str, int]], since: str, minutes: int | None) -> dict[str, list]:
    """The stocks' 15-minute bars since `since`: the last fetch if it was made after the last `minutes`
    candle finished (so the 2H tab uses the 15m tab's), else fetched now (about 15 s for all)."""
    store = recent_store()
    at, bars = store.get(since, (None, {}))
    wanted = {s for s, _ in stocks}
    if at and at >= cs.last_close(minutes) and wanted <= set(bars):
        return bars
    now = datetime.now(dhan_data.IST)
    got = cs.recent(stocks, since)
    store[since] = (now, (bars if at and at >= cs.last_close(15) else {}) | got)
    return store[since][1]


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def recent_stock(sid: int, since: str, stamp: str) -> list:
    return cs.recent_one(sid, since)


def recent_one(stock: str, sid: int, since: str) -> list:
    """One stock's bars since `since`: from the shared fetch when it is fresh, else this stock alone."""
    at, bars = recent_store().get(since, (None, {}))
    if at and at >= cs.last_close(15) and stock in bars:
        return bars[stock]
    return recent_stock(sid, since, cs.bucket(15))


def chart_bars(stock: str, sid: int, tf: str, new: list | None = None) -> list[tuple]:
    """(start, open, high, low, close) candles of a stock on `tf`, oldest first: the saved past candles plus
    today's 15-minute bars (`new`, else fetched for this stock alone, again when a 15m candle finishes).
    2H / 4H are grouped from hourly (and today's 15-minute) bars, each day from 9:15 (as Chartink's: 9:15,
    11:15, 13:15, 15:15 / 9:15, 13:15)."""
    since, past = past_of(stock, sid)
    if new is None:
        new = recent_one(stock, sid, since)
    minutes, _, build, _ = CHART_TFS[tf]
    bars = cs.combine(past, new, since)["D" if minutes == "D" else str(minutes)]
    return week_bars(bars) if tf == "W" else group_bars(bars, build)


def week_bars(bars: list) -> list[tuple]:
    """Daily candles grouped into weekly ones (Monday to Friday), each starting at its week's first day."""
    out, key = [], None
    for start, o, h, l, c, *_ in bars:
        k = datetime.fromtimestamp(start, dhan_data.IST).isocalendar()[:2]
        if k != key:
            out.append([start, o, h, l, c])
            key = k
        else:
            out[-1][2], out[-1][3], out[-1][4] = max(out[-1][2], h), min(out[-1][3], l), c
    return [tuple(b) for b in out]


def group_bars(bars: list, build: int | None) -> list[tuple]:
    """Hourly / 15-minute bars grouped into `build`-minute candles, each day from 9:15 (None: as they are)."""
    if not build:
        return [tuple(b) for b in bars]
    out, key = [], None
    for start, o, h, l, c in bars:
        t = datetime.fromtimestamp(start, dhan_data.IST)
        k = (t.date(), (t.hour * 60 + t.minute - 9 * 60 - 15) // build)
        if k != key:
            out.append([start, o, h, l, c])
            key = k
        else:
            out[-1][2], out[-1][3], out[-1][4] = max(out[-1][2], h), min(out[-1][3], l), c
    return [tuple(b) for b in out]


# Today's bars on each tab: fetched again only when the tab's own candle finishes (minutes; Daily: at 3:30).
TF_MINUTES = {"15m": 15, "2H": 120, "4H": 240, "D": None}


# --- Charts of other than the Options stocks (stock_chart_page.py) ------------------------------------------
INDEX_TFS = {"15m": (15, 20), "2H": (60, 90), "4H": (60, 90), "D": ("D", 800), "W": ("D", 800)}  # Dhan bars: kind, days


@st.cache_data(ttl=15 * 60, show_spinner=False)
def index_bars(name: str, tf: str, stamp: str) -> list[tuple]:
    """NIFTY / BANKNIFTY candles on `tf` from Dhan, today's included (again when a 15m candle finishes: `stamp`)."""
    if tf == "W":
        return week_bars(index_bars(name, "D", stamp))
    idx = dhan_data.INDICES[name]
    minutes, days = INDEX_TFS[tf]
    if minutes == "D":
        bars = [tuple(b[:5]) for b in dhan_data.daily_candles(idx["id"], days=days, instrument="INDEX",
                                                              segment=idx["segment"])]
        today = po.today()
        if bars and cs.ist_date(bars[-1][0]) < today:  # Dhan's daily candle of today comes after the close
            fine = [b for b in index_bars(name, "15m", stamp) if cs.ist_date(b[0]) == today]
            if fine:
                bars.append((fine[0][0], fine[0][1], max(b[2] for b in fine), min(b[3] for b in fine), fine[-1][4]))
        return bars
    bars = [tuple(b[:5]) for b in dhan_data.candles(idx["id"], minutes=minutes, days=days, instrument="INDEX",
                                                    segment=idx["segment"])]
    return group_bars(bars, CHART_TFS[tf][2])


@st.cache_data(ttl=30 * 60, show_spinner=False)
def index_volumes(name: str, day: str) -> list[tuple]:
    """NIFTY / BANKNIFTY's daily candles from Yahoo with their stocks' traded shares as the volume: NSE's own figure
    (in thousands there), checked against its daily index file."""
    import volume_profile as vp
    reply = requests.get(vp.YAHOO_CHART_URL.format(quote(vp.INDEX_MEMBERS[name][0], safe="")),
                         params={"interval": "1d", "range": "2y"}, headers=vp.HEADERS, timeout=30)
    reply.raise_for_status()
    result = reply.json()["chart"]["result"][0]
    q = result["indicators"]["quote"][0]
    rows = zip(result["timestamp"], q["open"], q["high"], q["low"], q["close"], q["volume"])
    return [(int(t), o, h, l, c, 1000 * v) for t, o, h, l, c, v in rows if None not in (o, h, l, c) and v]


def index_feed(name: str) -> dict:
    """The chart's data of NIFTY / BANKNIFTY: Dhan candles, the index's volume profile levels (its member stocks'
    turnover as the volume, volume_profile.py) and CPRs."""
    row = next((r for r in fetch_volume_profile().get("indices", []) if r["Symbol"] == name), {})
    stamp = cs.bucket(15)
    daily = index_bars(name, "D", stamp)
    day = po.today()
    return {"tfs": list(INDEX_TFS), "bars": lambda tf: index_bars(name, tf, stamp), "row": row,
            "cprs": cpr.read([list(b) for b in daily if cs.ist_date(b[0]) < day], date.fromisoformat(day)),
            "volume": lambda: index_volumes(name, day),
            "note": "Volume profile: the index's member stocks' turnover as its volume."}


@st.cache_data(ttl=3 * 3600, show_spinner=False)
def cash_daily(symbol: str, day: str) -> list[tuple]:
    import cash_stocks
    return cash_stocks.daily_bars(symbol)


@st.cache_data(ttl=15 * 60, show_spinner=False)
def cash_hourly(symbol: str, stamp: str) -> list[tuple]:
    """(start, open, high, low, close) hourly candles of an NSE stock from Yahoo, the last 3 months, 9:15 to
    15:15 ([] when Yahoo has none); again every 15 minutes (`stamp`)."""
    import volume_profile as vp
    reply = requests.get(vp.YAHOO_CHART_URL.format(quote(f"{symbol}.NS", safe="")),
                         params={"interval": "60m", "range": "3mo"}, headers=vp.HEADERS, timeout=30)
    if reply.status_code == 404:
        return []
    reply.raise_for_status()
    result = (reply.json()["chart"]["result"] or [None])[0]
    if not result or not result.get("timestamp"):
        return []
    q = result["indicators"]["quote"][0]
    rows = zip(result["timestamp"], q["open"], q["high"], q["low"], q["close"])
    return [(int(t), o, h, l, c) for t, o, h, l, c in rows if None not in (o, h, l, c)]


def cash_bars(symbol: str, tf: str, daily: list) -> list[tuple]:
    """A CASH stock's candles on `tf`: 2H / 4H grouped from Yahoo's hourly ones, Daily, or Weekly from the daily."""
    if tf in ("2H", "4H"):
        return group_bars(cash_hourly(symbol, cs.bucket(15)), CHART_TFS[tf][2])
    bars = [tuple(b[:5]) for b in daily]
    return week_bars(bars) if tf == "W" else bars


def cash_feed(symbol: str) -> dict:
    """The chart's data of a CASH page stock, end of day only and not from Dhan (cash_stocks.py): Yahoo's daily
    candles and the CPRs from them; the volume profile levels saved each evening (profile_rows: the futures stocks),
    else worked out from those candles."""
    import cash_stocks
    day = po.today()
    bars = cash_daily(symbol, day)
    try:
        saved = profile_rows().get(symbol)
    except (OSError, ValueError, KeyError):
        saved = None
    return {"tfs": ["2H", "4H", "D", "W"], "bars": lambda tf: cash_bars(symbol, tf, bars),
            "marks": lambda tf: cash_trigger_marks(symbol, day) if tf == "D" else [],
            "volume": lambda: bars, "row": saved or cash_stocks.profile_row(symbol, bars),
            "cprs": cash_stocks.cprs(bars, date.fromisoformat(day)),
            "note": "Yahoo's candles: 2H / 4H from its hourly ones (the last 3 months), Weekly from the daily; the "
                    "volume profile levels " + ("saved each evening from 15m and hourly bars." if saved else
                                                "worked out from the daily candles (each day's volume spread over its "
                                                "range, so coarser than the futures stocks' hourly ones).")}



# --- The Technical Triggers strategies' arrows on the chart (trigger_marks.py) ----------------------------------
@st.cache_data(ttl=12 * 3600, show_spinner=False)
def trigger_history(sid: int, day: str) -> tuple[list, list]:
    """(hourly, daily) candles with volume of an Options stock before `day`, from Dhan: once a day (about 240
    days hourly and 5 years daily, 4 requests), shared by the 2H / 4H / Daily arrows."""
    import trigger_marks as tm
    hourly = [b for b in tm.dhan_hourly(sid) if cs.ist_date(b[0]) < day]
    daily = [b for b in dhan_data.daily_candles(sid, days=tm.DAILY_DAYS) if cs.ist_date(b[0]) < day]
    return hourly, daily


@st.cache_data(ttl=15 * 60, show_spinner=False)
def todays_hourly(sid: int, day: str, stamp: str) -> list:
    """Today's hourly candles with volume (one Dhan request; [] before 9:15 or when Dhan has none)."""
    import trigger_marks as tm
    now = datetime.now(dhan_data.IST)
    if now.date().isoformat() != day:
        return []
    try:
        return tm.dhan_hourly(sid, now.replace(hour=9, minute=15, second=0, microsecond=0))
    except dhan_data.DhanError:
        return []


@st.cache_data(ttl=15 * 60, show_spinner=False)
def stock_trigger_marks(sid: int, tf: str, stamp: str) -> list[dict]:
    """Where the `tf` strategies triggered on an Options stock's candles (Dhan's, with volume): the past ones
    kept all day (trigger_history) plus today's, again when a 15-minute candle finishes (`stamp`)."""
    import trigger_marks as tm
    day = po.today()
    past_hourly, past_daily = trigger_history(sid, day)
    hourly = past_hourly + todays_hourly(sid, day, stamp)
    return tm.marks(tf, hourly) if tf in ("2H", "4H") else tm.marks(tf, tm.with_today(past_daily, hourly))


@st.cache_data(ttl=3 * 3600, show_spinner=False)
def cash_trigger_marks(symbol: str, day: str) -> list[dict]:
    """Where the Daily and Weekly strategies triggered on a CASH page stock's daily candles (Yahoo's)."""
    import trigger_marks as tm
    return tm.marks("D", tm.yahoo_daily(symbol))


def stock_daily(sid: int, stamp: str) -> list[tuple]:
    """An Options stock's daily candles with volume, today's so far included (trigger_history, todays_hourly)."""
    import trigger_marks as tm
    day = po.today()
    return tm.with_today(trigger_history(sid, day)[1], todays_hourly(sid, day, stamp))


def anchored_vwaps(daily: list[tuple]) -> dict[int, dict[str, float]]:
    """{days: {date: VWAP at that day's close}} for each of AVWAP_COLOURS' anchors: the volume-weighted average of
    the typical price (high + low + close) / 3 from the start of the `days`-th trading day back (the latest day
    counted as the first). `daily`: (start, open, high, low, close, volume), oldest first; days without volume
    are left out. An anchor with fewer days of history than that: no line."""
    by_day = {}
    for b in daily:
        if len(b) > 5 and b[5]:
            by_day[datetime.fromtimestamp(b[0], dhan_data.IST).date().isoformat()] = ((b[2] + b[3] + b[4]) / 3, b[5])
    days = sorted(by_day)
    out = {}
    for n in AVWAP_COLOURS:
        if len(days) < n:
            continue
        pv = vol = 0.0
        out[n] = {}
        for d in days[-n:]:
            price, volume = by_day[d]
            pv, vol = pv + price * volume, vol + volume
            out[n][d] = pv / vol
    return out


def avwap_traces(fig, frame: pd.DataFrame, x: list[str], vwaps: dict[int, dict[str, float]], tf: str) -> list[float]:
    """The anchored VWAP lines on the chart's candles: a Daily candle at its day's close, a Weekly one at its
    week's last day, a 15m / 2H / 4H one at the day before's close (the volume is daily, so the line steps
    once a day there). Returns the values drawn."""
    import bisect

    drawn = []
    for n, values in vwaps.items():
        dates = sorted(values)
        y = []
        for t in frame["t"]:
            d = datetime.fromtimestamp(t, dhan_data.IST).date()
            if tf == "D":
                v = values.get(d.isoformat())
            elif tf == "W":
                i = bisect.bisect_right(dates, (d + timedelta(days=6)).isoformat()) - 1
                v = values[dates[i]] if i >= 0 and dates[i] >= d.isoformat() else None
            else:
                i = bisect.bisect_left(dates, d.isoformat()) - 1
                v = values[dates[i]] if i >= 0 else None
            y.append(v)
        if any(v is not None for v in y):
            fig.add_scatter(x=x, y=y, mode="lines", name=f"AVWAP {n}d", connectgaps=False,
                            line=dict(color=AVWAP_COLOURS[n], width=2.5, dash="dash"),
                            hovertemplate=f"AVWAP {n}d %{{y:,.2f}}<extra></extra>")
            drawn += [v for v in y if v is not None]
    return drawn


TRIGGER_TFS = ("2H", "4H", "D")  # the timeframes with strategies (15m has none)
TRIGGER_COLOURS = {True: "#16a34a", False: "#dc2626"}


def trigger_traces(fig, frame: pd.DataFrame, x: list[str], fmt: str, found: list[dict]) -> None:
    """The strategies' arrows on the chart: a small ▲ under the candle (bullish) or ▼ over it (bearish), the
    Weekly ones a bit bigger with a W; the strategy's name on hover. `found`: trigger_marks.marks."""
    at = {label: i for i, label in enumerate(x)}
    step = (frame["h"].max() - frame["l"].min()) * 0.025
    lows, highs = list(frame["l"]), list(frame["h"])
    for weekly in (False, True):
        for up in (True, False):
            pts = [(at[k], m["name"]) for m in found if bool(m.get("weekly")) == weekly and m["up"] == up
                   and (k := datetime.fromtimestamp(m["t"], dhan_data.IST).strftime(fmt)) in at]
            if not pts:
                continue
            fig.add_scatter(
                x=[x[i] for i, _ in pts], y=[lows[i] - step if up else highs[i] + step for i, _ in pts],
                mode="markers+text" if weekly else "markers", text=["W"] * len(pts) if weekly else None,
                textposition="bottom center" if up else "top center", textfont=dict(size=9, color=TRIGGER_COLOURS[up]),
                marker=dict(symbol="triangle-up" if up else "triangle-down", size=11 if weekly else 8,
                            color=TRIGGER_COLOURS[up], line=dict(width=0)),
                hovertext=[name for _, name in pts], hoverinfo="text+x",
                name=f"{'▲' if up else '▼'} {'Weekly' if weekly else 'Trigger'} {'bullish' if up else 'bearish'}")


def delivery_marks(fig, frame: pd.DataFrame, x: list[str], stock: str, weekly: bool = False) -> None:
    """🔥 over each high-delivery day (nse_daily.hot_days: delivery % at least 1.5× its 5-day average and 40%+):
    on its daily candle, or its first candle on 2H / 4H / 15m; the figures on hover. `weekly`: one 🔥 over each
    week's candle that had any, with every such day of the week on hover."""
    try:
        hot = nse_daily.hot_days().get(stock) or {}
        hot_weeks = (nse_daily.hot_weeks().get(stock) or {}) if weekly else {}
    except Exception:  # the marks are extra: the chart shows without them
        return
    if not hot and not hot_weeks:
        return
    if weekly:
        import bisect

        starts = [datetime.fromtimestamp(t, dhan_data.IST).date().isoformat() for t in frame["t"]]
        weeks: dict[int, list[str]] = {}
        for d in sorted(hot):
            i = bisect.bisect_right(starts, d) - 1  # the week candle starting on or before the day
            if i >= 0:
                weeks.setdefault(i, []).append(d)
        whole: dict[int, list] = {}  # the Weekly 🔥 weeks (the week's delivery % against the 4 weeks before)
        for monday, v in hot_weeks.items():
            i = bisect.bisect_right(starts, (date.fromisoformat(monday) + timedelta(days=4)).isoformat()) - 1
            if i >= 0:
                whole[i] = v
                weeks.setdefault(i, [])
        if not weeks:
            return
        step = (frame["h"].max() - frame["l"].min()) * 0.06
        highs, idx = list(frame["h"]), sorted(weeks)
        fig.add_scatter(x=[x[i] for i in idx], y=[highs[i] + step for i in idx], mode="text",
                        text=["🔥"] * len(idx), textfont=dict(size=13), name="🔥 High delivery",
                        hovertext=["🔥 Week of " + x[i] + (
                            f"<br>Week delivery {whole[i][0]:.1f}% (4-week average {whole[i][1]:.1f}%)"
                            if i in whole else "") + "".join(
                            f"<br>{date.fromisoformat(d):%a %d %b}: delivery {hot[d][0]:.1f}% (5-day average "
                            f"{hot[d][1]:.1f}%)" for d in weeks[i]) for i in idx], hoverinfo="text")
        return
    first: dict[str, int] = {}
    span: dict[str, list[float]] = {}  # the day's high and low: where those buyers' / sellers' stops would sit
    for i, (t, h, l) in enumerate(zip(frame["t"], frame["h"], frame["l"])):
        d = datetime.fromtimestamp(t, dhan_data.IST).date().isoformat()
        first.setdefault(d, i)
        hi, lo = span.get(d, [h, l])
        span[d] = [max(hi, h), min(lo, l)]
    pts = sorted((first[d], d, v) for d, v in hot.items() if d in first)
    if not pts:
        return
    step = (frame["h"].max() - frame["l"].min()) * 0.06
    highs = list(frame["h"])
    fig.add_scatter(x=[x[i] for i, _, _ in pts], y=[highs[i] + step for i, _, _ in pts], mode="text",
                    text=["🔥"] * len(pts), textfont=dict(size=13), name="🔥 High delivery",
                    hovertext=[f"🔥 {date.fromisoformat(d):%a %d %b %Y}<br>Delivery {p:.1f}% (5-day average {a:.1f}%)"
                               f"<br>Day high {span[d][0]:,.2f} · low {span[d][1]:,.2f}"
                               for _, d, (p, a) in pts], hoverinfo="text")


def volume_marks(fig, frame: pd.DataFrame, x: list[str], daily: list[tuple],
                 unit: str = "shares") -> None:
    """A diamond under each day of more than nse_daily.BIG_VOLUME times the average volume of the AVG_DAYS days
    before: on its daily candle, its first one on 2H / 4H / 15m, or its week's. `daily`: (start, open, high, low,
    close, volume), today's so far included. Drawn last: it goes below a ▲ or ★ already under its candle
    (the 🔥 is over the candle, so the two never cover each other)."""
    import bisect

    n = nse_daily.AVG_DAYS
    days = [(datetime.fromtimestamp(b[0], dhan_data.IST).date().isoformat(), b[5] or 0) for b in daily if len(b) > 5]
    big = []
    for i in range(n, len(days)):
        usual = sum(v for _, v in days[i - n:i]) / n
        if usual and days[i][1] > nse_daily.BIG_VOLUME * usual:
            big.append((days[i][0], days[i][1], days[i][1] / usual))
    starts = [datetime.fromtimestamp(t, dhan_data.IST).date().isoformat() for t in frame["t"]]
    weekly = len(starts) > 1 and (date.fromisoformat(starts[-1]) - date.fromisoformat(starts[0])).days / len(starts) > 5
    at: dict[int, list[tuple]] = {}
    for d, volume, times in big:
        i = bisect.bisect_right(starts, d) - 1 if weekly else bisect.bisect_left(starts, d)
        if 0 <= i < len(starts) and (weekly or starts[i] == d):
            at.setdefault(i, []).append((d, volume, times))
    if not at:
        return
    height, lows, idx = frame["h"].max() - frame["l"].min(), list(frame["l"]), sorted(at)
    place = {label: i for i, label in enumerate(x)}
    under = {i: lows[i] - height * 0.035 for i in idx}
    for d in fig.data:
        if d.type == "scatter" and "markers" in (d.mode or ""):
            gap = height * (0.07 if "text" in d.mode else 0.04)  # a Weekly ▲ has its W below it
            for label, y in zip(d.x, d.y):
                i = place.get(label)
                if i in under and y < lows[i]:
                    under[i] = min(under[i], y - gap)
    fig.add_scatter(x=[x[i] for i in idx], mode="markers", name=f"◆ Volume {nse_daily.BIG_VOLUME:g}×+",
                    y=[under[i] for i in idx],
                    marker=dict(symbol="diamond", size=9, color="#0ea5e9", line=dict(width=0.5, color="#333")),
                    hovertext=["<br>".join(f"◆ {date.fromisoformat(d):%a %d %b %Y}: volume {times:.1f}× its {n}-day "
                                           f"average ({volume / 1e5:,.1f} lakh {unit})" for d, volume, times in at[i])
                               for i in idx], hoverinfo="text")


def delivered_marks(fig, frame: pd.DataFrame, x: list[str], stock: str) -> None:
    """A purple square under each day whose delivered value was more than nse_daily.BIG_DELIVERED times its usual
    (nse_daily.big_days): on its daily candle, its first one on 2H / 4H / 15m, or its week's (every such day of
    the week on hover). Below a ▲ or ★ already under its candle; the ◆ volume mark goes below it."""
    import bisect

    try:
        big = nse_daily.big_days().get(stock) or {}
    except Exception:  # the marks are extra: the chart shows without them
        return
    if not big:
        return
    starts = [datetime.fromtimestamp(t, dhan_data.IST).date().isoformat() for t in frame["t"]]
    weekly = len(starts) > 1 and (date.fromisoformat(starts[-1]) - date.fromisoformat(starts[0])).days / len(starts) > 5
    at: dict[int, list[str]] = {}
    for d in sorted(big):
        i = bisect.bisect_right(starts, d) - 1 if weekly else bisect.bisect_left(starts, d)
        if 0 <= i < len(starts) and (weekly or starts[i] == d):
            at.setdefault(i, []).append(d)
    if not at:
        return
    height, lows, idx = frame["h"].max() - frame["l"].min(), list(frame["l"]), sorted(at)
    place = {label: i for i, label in enumerate(x)}
    under = {i: lows[i] - height * 0.035 for i in idx}
    for d in fig.data:
        if d.type == "scatter" and "markers" in (d.mode or ""):
            gap = height * (0.07 if "text" in d.mode else 0.04)
            for label, y in zip(d.x, d.y):
                i = place.get(label)
                if i in under and y < lows[i]:
                    under[i] = min(under[i], y - gap)
    fig.add_scatter(x=[x[i] for i in idx], mode="markers", name=f"■ Delivered {nse_daily.BIG_DELIVERED:g}×+",
                    y=[under[i] for i in idx],
                    marker=dict(symbol="square", size=8, color="#a855f7", line=dict(width=0.5, color="#333")),
                    hovertext=["<br>".join(f"■ {date.fromisoformat(d):%a %d %b %Y}: delivered {big[d][0]:.1f}× its "
                                           f"usual day (delivery {big[d][1]:.1f}%)" for d in at[i]) for i in idx],
                    hoverinfo="text")


def deal_marks(fig, frame: pd.DataFrame, x: list[str], stock: str) -> None:
    """A dot over each day with a named buyer or seller in NSE's bulk / block deals (bulk_deals.marks: trading
    desks left out), green when the day's deals were net buying, red net selling: on its daily candle, its first
    one on 2H / 4H / 15m, or its week's. Above any 🔥 already over its candle; who and how much on hover."""
    import bisect

    import bulk_deals

    try:
        days = bulk_deals.marks().get(stock) or {}
    except Exception:  # the marks are extra: the chart shows without them
        return
    if not days:
        return
    starts = [datetime.fromtimestamp(t, dhan_data.IST).date().isoformat() for t in frame["t"]]
    weekly = len(starts) > 1 and (date.fromisoformat(starts[-1]) - date.fromisoformat(starts[0])).days / len(starts) > 5
    at: dict[int, list[str]] = {}
    for d in sorted(days):
        i = bisect.bisect_right(starts, d) - 1 if weekly else bisect.bisect_left(starts, d)
        if 0 <= i < len(starts) and (weekly or starts[i] == d):
            at.setdefault(i, []).append(d)
    if not at:
        return
    height, highs, idx = frame["h"].max() - frame["l"].min(), list(frame["h"]), sorted(at)
    place = {label: i for i, label in enumerate(x)}
    over = {i: highs[i] + height * 0.035 for i in idx}
    for d in fig.data:
        if d.type == "scatter" and "markers" in (d.mode or "") or d.type == "scatter" and "text" in (d.mode or ""):
            for label, y in zip(d.x, d.y):
                i = place.get(label)
                if i in over and y is not None and y > highs[i]:
                    over[i] = max(over[i], y + height * 0.05)
    net = {i: sum(v for d in at[i] for _, v, _ in days[d]) for i in idx}

    def lines(d: str) -> str:
        who = sorted(days[d], key=lambda r: -abs(r[1]))
        shown = [f"{'🏦 ' if fund else ''}{client.title()} {'bought' if v > 0 else 'sold'} ₹{abs(v):,.1f} cr"
                 for client, v, fund in who[:6]]
        more = f"<br>  +{len(who) - 6} more" if len(who) > 6 else ""
        return f"● {date.fromisoformat(d):%a %d %b %Y}:<br>  " + "<br>  ".join(shown) + more

    fig.add_scatter(x=[x[i] for i in idx], y=[over[i] for i in idx], mode="markers", name="● Bulk / block deals",
                    marker=dict(symbol="circle", size=9, color=["#16a34a" if net[i] > 0 else "#dc2626" for i in idx],
                                line=dict(width=1, color="#111")),
                    hovertext=["<br>".join(lines(d) for d in at[i]) for i in idx], hoverinfo="text")


def stake_marks(fig, frame: pd.DataFrame, x: list[str], stock: str) -> None:
    """A hexagon over each day someone traded in a 5% stake filing (filings.stake_marks: SEBI's takeover rules),
    on the last trade day the filing gives: green when the day's filings were net buying, red net selling, grey
    neither (a transfer, a pledge...). On its daily candle, its first one on 2H / 4H / 15m, or its week's. Above
    the ● deal dots and 🔥 already over its candle; who, how much and how on hover."""
    import bisect

    import filings

    try:
        days = filings.stake_marks().get(stock) or {}
    except Exception:  # the marks are extra: the chart shows without them
        return
    if not days:
        return
    starts = [datetime.fromtimestamp(t, dhan_data.IST).date().isoformat() for t in frame["t"]]
    weekly = len(starts) > 1 and (date.fromisoformat(starts[-1]) - date.fromisoformat(starts[0])).days / len(starts) > 5
    at: dict[int, list[str]] = {}
    for d in sorted(days):
        i = bisect.bisect_right(starts, d) - 1 if weekly else bisect.bisect_left(starts, d)
        if 0 <= i < len(starts) and (weekly or starts[i] == d):
            at.setdefault(i, []).append(d)
    if not at:
        return
    height, highs, idx = frame["h"].max() - frame["l"].min(), list(frame["h"]), sorted(at)
    place = {label: i for i, label in enumerate(x)}
    over = {i: highs[i] + height * 0.035 for i in idx}
    for d in fig.data:
        if d.type == "scatter" and ("markers" in (d.mode or "") or "text" in (d.mode or "")):
            for label, y in zip(d.x, d.y):
                i = place.get(label)
                if i in over and y is not None and y > highs[i]:
                    over[i] = max(over[i], y + height * 0.05)
    net = {i: sum(r[2] for d in at[i] for r in days[d]) for i in idx}

    def lines(d: str) -> str:
        shown = []
        for who, promoter, change, after, kind, how, filed in days[d][:6]:
            verb = "bought" if change > 0 else "sold" if change < 0 else kind.lower() or "filed"
            shown.append(f"{'👤 ' if promoter else ''}{who} {verb} {abs(change):.2f}% → holds {after:.2f}% "
                         f"({how or 'n/a'}; filed {date.fromisoformat(filed):%d %b})")
        more = f"<br>  +{len(days[d]) - 6} more" if len(days[d]) > 6 else ""
        return f"⬢ {date.fromisoformat(d):%a %d %b %Y}:<br>  " + "<br>  ".join(shown) + more

    fig.add_scatter(x=[x[i] for i in idx], y=[over[i] for i in idx], mode="markers", name="⬢ 5% stake filings",
                    marker=dict(symbol="hexagon", size=10, line=dict(width=1, color="#111"),
                                color=["#16a34a" if net[i] > 0 else "#dc2626" if net[i] < 0 else "#9ca3af" for i in idx]),
                    hovertext=["<br>".join(lines(d) for d in at[i]) for i in idx], hoverinfo="text")


SPURT_COLOURS = {"Long build-up": "#16a34a", "Short covering": "#86efac", "Short build-up": "#dc2626",
                 "Long unwinding": "#fdba74"}  # the ⚡ marks: fresh positions dark, exits light


def spurt_marks(fig, frame: pd.DataFrame, x: list[str], stock: str, weekly: bool = False) -> None:
    """A star under each OI spurt day's candle (nse_daily.oi_spurts: futures OI 5%+ in a day), coloured by the
    build-up (the price and OI move): its first candle on 2H / 4H / 15m; `weekly`: the week's candle, with every
    spurt of the week on hover."""
    try:
        spurts = nse_daily.oi_spurts().get(stock) or {}
    except Exception:  # the marks are extra: the chart shows without them
        return
    if not spurts:
        return
    days = [datetime.fromtimestamp(t, dhan_data.IST).date().isoformat() for t in frame["t"]]
    at: dict[int, list[str]] = {}
    if weekly:
        import bisect

        for d in sorted(spurts):
            i = bisect.bisect_right(days, d) - 1
            if i >= 0:
                at.setdefault(i, []).append(d)
    else:
        first: dict[str, int] = {}
        for i, d in enumerate(days):
            first.setdefault(d, i)
        for d in sorted(spurts):
            if d in first:
                at.setdefault(first[d], []).append(d)
    if not at:
        return
    kind = lambda d: nse_daily.BUILD_UP[(spurts[d][1] >= 0, spurts[d][0] >= 0)]
    step = (frame["h"].max() - frame["l"].min()) * 0.05
    lows, idx = list(frame["l"]), sorted(at)
    fig.add_scatter(x=[x[i] for i in idx], y=[lows[i] - step for i in idx], mode="markers", name="⚡ OI spurt",
                    marker=dict(symbol="star", size=11, color=[SPURT_COLOURS[kind(at[i][-1])] for i in idx],
                                line=dict(width=0.5, color="#333")),
                    hovertext=["<br>".join(f"⚡ {date.fromisoformat(d):%a %d %b %Y}: {kind(d)}<br>Futures OI "
                                           f"{spurts[d][0]:+.1f}%, price {spurts[d][1]:+.2f}%" for d in at[i])
                               for i in idx], hoverinfo="text")


SPAN_PERIODS = ("Weekly", "Monthly", "3M")  # drawn from their period's start; 6M and 1Y across the whole chart


def period_starts(stamps: pd.Series) -> dict[str, int]:
    """The position of the first candle of the current week, month and quarter (of the chart's last candle) for
    the SPAN_PERIODS, where their levels and CPR start; left out when that is the chart's first candle or
    before it (then they run across the whole chart)."""
    days = pd.Series([datetime.fromtimestamp(t, dhan_data.IST).date() for t in stamps])
    last = pd.Timestamp(days.iloc[-1])
    begins = {"Weekly": last - pd.Timedelta(days=last.weekday()), "Monthly": last.replace(day=1),
              "3M": last.replace(month=(last.month - 1) // 3 * 3 + 1, day=1)}
    starts = {}
    for period in SPAN_PERIODS:
        at = int((days < begins[period].date()).sum())
        if at > 0:
            starts[period] = at
    return starts


HOVER_ROWS = 300  # the price grid read under the cursor: about 0.3% of the chart's height apart


def spread_labels(labels: list[dict], bottom: float, top: float, pixels: float, gap: float) -> list[dict]:
    """The labels on the chart's y range (bottom to top, `pixels` high), each moved up just enough to sit at
    least `gap` pixels above the one below it, so close levels' labels don't cover each other."""
    if top <= bottom:
        return labels
    scale = pixels / (top - bottom)
    out, last = [], None
    for a in sorted((a for a in labels if bottom <= a["y"] <= top), key=lambda a: a["y"]):
        at = (a["y"] - bottom) * scale
        if last is not None and at < last + gap:
            a = a | {"yshift": last + gap - at}
            at = last + gap
        out.append(a)
        last = at
    return out


def show_chart(stocks: list[str], profile: dict, opens: dict, key: str, stock: str | None = None,
               start_tf: str = "15m", levels: list[str] | None = None, start_candles: str = "Normal",
               feed: dict | None = None) -> None:
    """A stock's candles on 15m / 2H / 4H / Daily with SMA 8 / 20 / 50 (and 200 on Daily), the volume profile levels of the
    chosen periods (Weekly, Monthly, 3M, 1Y and 2Y by default: CHART_LEVELS) and the open. With `stock` given (a row tapped in a
    table) that stock is charted, without the stock picker; `start_tf` is the timeframe it opens on. `feed`: the
    data of a stock or index that isn't an Options stock (index_feed, cash_feed) instead of the Dhan stock candles."""
    import plotly.graph_objects as go

    phone = on_phone()
    # Timeframe and Candles on a row of their own (every button showing, Weekly too), Levels and CPR below.
    if stock is None:
        c1, c2, c4 = st.columns([2, 3.2, 2])
        stock = c1.selectbox("**Chart**", stocks, key=f"pre-open-chart-stock-{key}")
    else:
        c2, c4 = st.columns([3.2, 2])
    marks_row = st.container()  # the Indicators dropdown, across the page
    c3, c5 = st.columns(2)
    style = c4.segmented_control("**Candles**", ["Normal", "Heikin Ashi"], default=start_candles,
                                 key=f"pre-open-chart-candles-{key}") or start_candles
    # The Technical Triggers strategies' arrows: on an Options stock's chart, or a feed that has them (CASH).
    can_mark = ("marks" in feed) if feed else True
    # The lines, arrows and marks in one dropdown, the picks kept for every chart (chart_marks.picker); those that
    # need the volume (AVWAPs, ◆, ■) only when it is known.
    has_volume = feed is None or "volume" in feed
    without = (() if can_mark else ("triggers",)) + (() if has_volume else ("volume", "delivered", "avwap200",
                                                                            "avwap400"))
    shown = chart_marks.picker(key, without=without, where=marks_row)
    rsi_pane = shown["rsi14"] or shown["rsisma14"]
    show_marks = can_mark and shown["triggers"]
    daily_volume = {}

    def volume_days():
        """The daily candles with volume (the ◆ marks' and the AVWAPs'), fetched once for every timeframe."""
        if "bars" not in daily_volume:
            daily_volume["bars"] = feed["volume"]() if feed else stock_daily(sid, cs.bucket(15))
        return daily_volume["bars"]

    tfs = feed["tfs"] if feed else list(CHART_TFS)
    start_tf = start_tf if start_tf in tfs else tfs[-1]
    tf = c2.segmented_control("**Timeframe**", tfs, default=start_tf, key=f"pre-open-chart-tf-{key}",
                              format_func=lambda t: CHART_TF_NAMES[t]) or start_tf
    # The volume profile's Levels box and the CPR box only with their item picked in the Indicators dropdown.
    periods = c3.multiselect("**Levels**", list(LEVEL_COLOURS), default=list(levels or CHART_LEVELS),
                             key=f"pre-open-chart-levels-{key}") if shown["vp"] else []
    cpr_periods = (c5 if shown["vp"] else c3).multiselect(
        "**CPR**", list(TARGET_PERIODS), default=CPR_LINES, format_func=TARGET_PERIODS.get,
        key=f"pre-open-chart-cpr-{key}") if shown["cpr"] else []
    sid = None if feed else po.stock_ids().get(stock)
    try:
        cprs = feed["cprs"] if feed else cpr_of(stock, sid, po.today()) if sid and cpr_periods else {}
    except dhan_data.DhanError:
        cprs = {}
    row = feed["row"] if feed else profile.get(stock) or {}
    op = opens.get(stock)

    def build(tf):
        """(the `tf` chart, its y range, a note on the trigger arrows); None when there are no candles."""
        bars = feed["bars"](tf) if feed else chart_bars(stock, sid, tf) if sid else []
        if not bars:
            return None
        frame = pd.DataFrame(bars, columns=["t", "o", "h", "l", "c"])
        smas = {n: (colour, SMA_WIDTHS[n]) for n, colour in CHART_SMAS.items() if shown[f"sma{n}"]} | (
            {n: v for n, v in DAILY_ONLY_SMAS.items() if shown[f"sma{n}"]} if tf == "D" else {})
        for n in smas:  # on the normal closes, whichever candles are drawn
            frame[f"sma{n}"] = frame["c"].rolling(n).mean()
        if rsi_pane:  # Wilder's RSI 14 (as Chartink's) and its SMA 14, on the normal closes too
            import trigger_marks as tm
            frame["rsi"] = tm.rsi(frame["c"], RSI_LENGTH)
            frame["rsisma"] = frame["rsi"].rolling(RSI_LENGTH).mean()
        if style == "Heikin Ashi":
            frame[["o", "h", "l", "c"]] = [list(b[1:]) for b in heikin_ashi(bars)]
        frame = frame.tail(CHART_TFS[tf][3])
        fmt = "%d %b %y" if tf == "W" else "%d %b" if tf == "D" else "%d %b %H:%M"
        x = [datetime.fromtimestamp(t, dhan_data.IST).strftime(fmt) for t in frame["t"]]
        fig = go.Figure(go.Candlestick(x=x, open=frame["o"], high=frame["h"], low=frame["l"], close=frame["c"],
                                       name=f"{stock} HA" if style == "Heikin Ashi" else stock, increasing_line_color="#16a34a", decreasing_line_color="#dc2626"))
        for n, (colour, width) in smas.items():
            fig.add_scatter(x=x, y=frame[f"sma{n}"], mode="lines", name=f"SMA {n}", line=dict(color=colour, width=width))
        for item, column, name, colour in (("rsi14", "rsi", f"RSI {RSI_LENGTH}", RSI_COLOUR),
                                           ("rsisma14", "rsisma", f"RSI SMA {RSI_LENGTH}", RSI_SMA_COLOUR)):
            if shown[item]:
                fig.add_scatter(x=x, y=frame[column], mode="lines", name=name, yaxis="y2",
                                line=dict(color=colour, width=1.5), hovertemplate=f"{name} %{{y:.1f}}<extra></extra>")
        marks_note = ""
        if show_marks and tf in TRIGGER_TFS:
            try:
                with st.spinner("Checking the Technical Triggers strategies on past candles..."):
                    found = feed["marks"](tf) if feed else stock_trigger_marks(sid, tf, cs.bucket(15)) if sid else []
                trigger_traces(fig, frame, x, fmt, found)
            # Any failure: the arrows are extra, the chart shows without them. (A DhanError raised after the app
            # reloaded dhan_data is a new class that `except dhan_data.DhanError` here may not match.)
            except Exception as e:
                marks_note = f" Trigger arrows unavailable: {e}"
        if shown["delivery"]:
            delivery_marks(fig, frame, x, stock, weekly=tf == "W")
        if shown["spurts"]:
            spurt_marks(fig, frame, x, stock, weekly=tf == "W")
        if shown.get("delivered"):
            delivered_marks(fig, frame, x, stock)
        if shown.get("deals"):
            deal_marks(fig, frame, x, stock)
        if shown.get("stakes"):
            stake_marks(fig, frame, x, stock)
        if shown["volume"] and has_volume and (feed or sid):
            try:
                volume_marks(fig, frame, x, volume_days(), (feed or {}).get("volume_unit", "shares"))
            except Exception:  # the marks are extra: the chart shows without them
                pass
        marks = [y for d in fig.data if d.type == "scatter" and d.mode in ("markers", "text") for y in d.y]
        low, high = min([frame["l"].min(), *marks]), max([frame["h"].max(), *marks])  # the marks in full
        picked = {n: v for n, v in AVWAP_COLOURS.items() if shown[f"avwap{n}"]}
        if picked and has_volume and (feed or sid):
            try:
                vwaps = {n: v for n, v in anchored_vwaps(volume_days()).items() if n in picked}
                drawn = avwap_traces(fig, frame, x, vwaps, tf)
            except Exception:  # the lines are extra: the chart shows without them
                drawn = []
            # The chart reaches to an AVWAP near the candles; a far one would squash them (it is then off the chart).
            span_ = high - low
            near = [v for v in drawn if low - span_ <= v <= high + span_]
            if near:
                low, high = min(low, *near), max(high, *near)
        # The level lines and labels, added in one go (Plotly's add_hline one by one takes about 1.5 s).
        shapes, labels = [], []
        for level in RSI_LINES if rsi_pane else ():  # the RSI pane's 40 / 60, the RSI strategies' thresholds
            shapes.append(dict(type="line", xref="paper", x0=0, x1=1, yref="y2", y0=level, y1=level,
                               line=dict(color="#9ca3af", width=1, dash="dot")))
        starts = period_starts(frame["t"])

        def span(period=None):
            """The x reference and ends of a period's line or band: from its first candle on the chart to the right
            edge (period_starts), or the whole width."""
            at = starts.get(period)
            return dict(xref="x", x0=at - 0.5, x1=len(frame) - 0.5) if at else dict(xref="paper", x0=0, x1=1)

        def hline(y, line, text, colour, period=None):
            # Weekly / Monthly (and the open) labelled in the margin right of the chart, off the newest candles;
            # Quarterly, 6M, Yearly and 2Y inside its left edge (LEFT_LABELS). Spread apart below: spread_labels.
            shapes.append(dict(type="line", **span(period), yref="y", y0=y, y1=y, line=line))
            left = period in LEFT_LABELS
            labels.append(dict(xref="paper", x=0 if left else 1, yref="y", y=y, text=text, showarrow=False,
                               xanchor="left", yanchor="middle", font=dict(size=9 if phone else 10, color=colour),
                               bgcolor="rgba(255,255,255,0.8)" if left else None, borderpad=1))
        for period in periods:
            # The POC zone (volume_profile.poc_zone): a band with a thin border (the CPR's band has none).
            zone = row.get(f"{period} POC bottom"), row.get(f"{period} POC top")
            zone = zone if all(v is not None and not pd.isna(v) for v in zone) and zone[1] > zone[0] else None
            if zone:
                shapes.append(dict(type="rect", **span(period), yref="y", y0=zone[0], y1=zone[1],
                                   fillcolor=LEVEL_COLOURS[period], opacity=0.09, layer="below",
                                   line=dict(color=LEVEL_COLOURS[period], width=1)))
            for lv, dash in LEVEL_DASH.items():
                value = row.get(f"{period} {lv}")
                if value is None or pd.isna(value):
                    continue
                hline(value, dict(color=LEVEL_COLOURS[period], width=2 if lv == "POC" else 1, dash=dash),
                      f"{SHORT_PERIODS[period]} {VP_NAMES[lv]} {value:.0f}"
                      + (f" ({zone[0]:.0f}–{zone[1]:.0f})" if lv == "POC" and zone and not phone else ""),
                      LEVEL_COLOURS[period], period)
            # The chart reaches to the targets: the nearest level above and below the open.
            for up in (True, False):
                got = nearest_level(row, period, op or frame["c"].iloc[-1], up)
                if got and not pd.isna(got[1]):
                    low, high = min(low, got[1]), max(high, got[1])
        # CPR: a shaded band from BC to TC with the pivot dotted, in the period's colour, labelled on its side.
        for period in cpr_periods:
            c = cprs.get(period)
            if not c:
                continue
            colour = LEVEL_COLOURS[period]
            shapes.append(dict(type="rect", **span(period), yref="y", y0=c["Bottom"], y1=c["Top"],
                               fillcolor=colour, opacity=0.13, line=dict(width=0), layer="below"))
            hline(c["Pivot"], dict(color=colour, width=1, dash="dot"),
                  f"{SHORT_PERIODS[period]} CPR {c['Pivot']:.0f}" + (f" ({c['Size'].lower()})" if c["Size"] else ""),
                  colour, period)
            low, high = min(low, c["Bottom"]), max(high, c["Top"])
        if op:
            hline(op, dict(color="#6b7280", width=1, dash="dashdot"), f"Open {op:.0f}", "#6b7280")
        # A feed's extra lines (the GIFT NIFTY tab: GIFT Nifty's implied NIFTY open): (label, price, colour).
        for label, value, colour in (feed or {}).get("lines", []):
            hline(value, dict(color=colour, width=2, dash="dash"), f"{label} {value:.0f}", colour)
            low, high = min(low, value), max(high, value)
        pad = (high - low) * 0.05 or high * 0.01
        plot = (height - margin["t"] - margin["b"]) * (1 - RSI_PANE - 0.05 if rsi_pane else 1)  # the price pane's px
        fig.update_layout(shapes=shapes, annotations=[a for side in (0, 1) for a in spread_labels(
            [a for a in labels if a["x"] == side], low - pad, high + pad, plot, gap)])
        # The price under the cursor anywhere on the chart: an invisible grid of HOVER_ROWS prices behind the
        # candles, read in one hover box with the candle's open / high / low / close and the SMAs, and a crosshair.
        prices = [low - pad + (high - low + 2 * pad) * (i + 0.5) / HOVER_ROWS for i in range(HOVER_ROWS)]
        fig.add_trace(go.Heatmap(x=x, y=prices, z=[[0] * len(x)] * HOVER_ROWS, opacity=0, showscale=False,
                                 hovertemplate="Price %{y:,.2f}<extra></extra>", showlegend=False))
        fig.data = (fig.data[-1],) + fig.data[:-1]  # behind the candles: a candle's own box wins over it
        return fig, [low - pad, high + pad], marks_note

    # Every timeframe in one figure, each on its own x axis, the chosen one shown: the buttons on the chart switch
    # between them (they work in full screen too, where the Timeframe choice above isn't).
    height, margin = (510, dict(l=44, r=92, t=56, b=50)) if phone else (560, dict(l=60, r=160, t=70, b=10))
    height += 130 if rsi_pane else 0  # the RSI pane's room, the candles as tall as without it
    gap = 11 if phone else 13
    built = {}
    try:
        for t in [tf] + [t for t in tfs if t != tf]:
            got = build(t)
            if got:
                built[t] = got
    except (dhan_data.DhanError, requests.RequestException) as e:
        if tf not in built:
            st.error(str(e))
            return
    if tf not in built:
        st.info(f"No {CHART_TF_NAMES[tf]} candles for {stock}.")
        return
    order = [t for t in tfs if t in built]
    axis = {t: "x" if k == 0 else f"x{k + 1}" for k, t in enumerate(order)}
    fig, owner = go.Figure(), []
    for t in order:
        for trace in built[t][0].data:
            trace.update(xaxis=axis[t], visible=t == tf)
            fig.add_trace(trace)
            owner.append(t)

    def view(t):
        """The layout of timeframe `t`: its shapes on its x axis, its labels, y range and title."""
        part = built[t][0].layout
        shapes = [dict(sh.to_plotly_json(), xref=axis[t] if sh.xref == "x" else sh.xref) for sh in part.shapes]
        return {"shapes": shapes, "annotations": [a.to_plotly_json() for a in part.annotations],
                "yaxis.range": built[t][1], "title.text": f"{stock} · {CHART_TF_NAMES[t]}",
                **{f"xaxis{'' if axis[o] == 'x' else axis[o][1:]}.visible": o == t for o in order}}

    spikes = dict(showspikes=True, spikemode="across", spikesnap="cursor", spikethickness=1, spikedash="dot",
                  spikecolor="#9ca3af")
    xstyle = (dict(type="category", nticks=5, tickfont=dict(size=10), tickangle=0) if phone
              else dict(type="category", nticks=10)) | spikes | dict(rangeslider=dict(visible=False), automargin=True)
    first = view(tf)
    candles = {t: next(len(d.x) for d in built[t][0].data if d.type == "candlestick") for t in order}
    fig.update_layout(**{f"xaxis{'' if axis[t] == 'x' else axis[t][1:]}": dict(
        xstyle, visible=t == tf, anchor="y", range=[max(candles[t] - CHART_VIEW.get(t, candles[t]), 0) - 0.5,
                                                    candles[t] - 0.5 + CHART_VIEW_RIGHT],
        **({} if axis[t] == "x" else {"overlaying": "x"})) for t in order})
    fig.update_layout(shapes=first["shapes"], annotations=first["annotations"])
    if len(order) > 1:
        fig.update_layout(updatemenus=[dict(
            type="buttons", direction="right", showactive=True, active=order.index(tf),
            # Phone: under the dates (the legend wraps over the top); desktop: right of the title, left of the tools.
            x=0.5 if phone else 0.35, xanchor="center" if phone else "left", y=0 if phone else 1.13,
            yanchor="top" if phone else "bottom", pad=dict(t=26 if phone else 0, b=0, l=0, r=0),
            font=dict(size=10 if phone else 11), bgcolor="#f3f4f6",
            buttons=[dict(label=CHART_TF_NAMES[t], method="update",
                          args=[{"visible": [o == t for o in owner]}, view(t)]) for t in order])])
    fig.update_layout(hovermode="closest", hoverdistance=8, spikedistance=-1)
    if rsi_pane:  # the RSI in a pane under the candles, the dates under it
        fig.update_layout(yaxis_domain=[RSI_PANE + 0.05, 1],
                          yaxis2=dict(domain=[0, RSI_PANE], range=[0, 100], fixedrange=True, side="left",
                                      tickvals=[*RSI_LINES], title=dict(text="RSI", font=dict(size=10)),
                                      gridcolor="rgba(128,128,128,0.15)"),
                          **{f"xaxis{'' if axis[t] == 'x' else axis[t][1:]}.anchor": "y2" for t in order})
    marks_note = built[tf][2]
    # The legend under the whole chart (the dates, and the phone's timeframe buttons, above it), in room of its own:
    # over the candles it hid them once the indicators grew to several rows. Its rows: the most any timeframe has.
    entries = max(len({d.legendgroup or d.name for d in built[t][0].data if d.showlegend is not False and d.name})
                  for t in order)
    legend_height = LEGEND_ROW * -(-entries // (2 if phone else 4))
    height += legend_height
    margin = {**margin, "b": margin["b"] + legend_height}
    legend = dict(orientation="h", yref="container", y=0, yanchor="bottom", x=0, xanchor="left",
                  font=dict(size=10 if phone else 12))
    marks_note = built[tf][2]
    if not phone:
        fig.update_layout(height=height, margin=margin, xaxis_rangeslider_visible=False,
                          yaxis=dict(range=first["yaxis.range"], side="left", fixedrange=True) | spikes,
                          legend=legend,
                          title=dict(text=first["title.text"], font=dict(size=14)), dragmode="pan")
        # The mouse wheel zooms the dates; the price axis fits the candles in view (report_app.py's script).
        st.plotly_chart(fig, width="stretch", key=f"pre-open-chart-{key}", config={"scrollZoom": True})
    # On a phone: smaller labels, thin margins, few dates, and no drag-to-zoom, so a finger
    # scrolling the page over the chart scrolls the page (the chart's tooltips still show on a tap).
    else:
        fig.update_layout(height=height, margin=margin, xaxis_rangeslider_visible=False,
                          yaxis=dict(range=first["yaxis.range"], side="left", tickfont=dict(size=10),
                                     tickformat=",.0f") | spikes,
                          legend=legend,
                          title=dict(text=first["title.text"], font=dict(size=13), y=0.99, yanchor="top"),
                          dragmode=False)
        st.plotly_chart(fig, width="stretch", key=f"pre-open-chart-{key}",
                        config={"displayModeBar": False, "scrollZoom": False})
    with st.expander("📖 How to read it"):
        st.caption("POC zone: the band with a thin border around each POC (its high volume node: the prices next to "
                   "the POC with at least 70% of its volume; price often turns at the zone's near edge), its range in "
                   "the POC's label. CPR: the shaded band without a border (BC to TC) with the pivot dotted, this "
                   "week's / month's / quarter's / year's. Weekly, Monthly and Quarterly levels and CPRs start at "
                   "their week's / month's / quarter's first candle; 6M, Yearly and 2Y run across the chart. "
                   "Labels: W Weekly, M Monthly, Q Quarterly (3M), 6M, Y Yearly (1Y), 2Y the last 2 years. Lines: POC solid (thicker), VAH / VAL dashed, the period's High / Low dotted; grey dash-dot: the "
                   "open. SMA 8 (amber), 20 (blue), 50 (purple) on the chart's own candles. AVWAP 200d (cyan) / 400d "
                   "(green), dashed: the volume-weighted average price since the start of the 200th / 400th trading "
                   "day back, from daily volume (on 15m / 2H / 4H it moves once a day, at the day before's close). "
                   "RSI 14 (violet) and its SMA 14 (dark grey) in the pane under the candles, 40 / 60 dotted. "
                   "Pick what shows in the Indicators dropdown (CPR, volume profile levels, SMAs, RSI, AVWAPs, the "
                   "arrows and marks): your picks are kept for every chart. 2H / 4H "
                   "built from hourly bars from 9:15. The chart's height reaches to each period's targets; farther "
                   "levels may be off the chart." + (f" {feed['note']}" if feed else "")
                   + (" ▲ / ▼: where a Technical Triggers RSI strategy would have triggered (bullish under the candle, "
                      "bearish over it; W: the Weekly one, on its week's last candle; the name on hover), on 2H, 4H and "
                      "Daily, the rules worked out from the candles with volume (trigger_marks.py), so one right at a "
                      "threshold may differ from other charting sites'." if show_marks else "") + marks_note)


SHOW_SMA_TABS = False  # the SMA / RSI cross tabs (15m, 2H, 4H, Daily, Common) hidden; True shows them again
POC_TABS = {"ABOVE POC": True, "BELOW POC": False}
SHOW_POC_TABS = False  # ABOVE POC / BELOW POC hidden for now; True shows them again


def show_poc_side(df: pd.DataFrame, profile: dict, above: bool, key: str) -> None:
    """ABOVE POC / BELOW POC tab: the stocks whose open is above (below) the POC of each timeframe's volume
    profile period (VP_PERIODS: 15m Weekly, 2H / 4H Monthly, Daily 3M and 1Y), the nearest to it first."""
    side = "above" if above else "below"
    tf = st.segmented_control("Timeframe", list(TABS), default="15m", format_func=lambda t: TABS[t],
                              key=f"pre-open-poc-{side}-{key}") or "15m"
    for period in VP_PERIODS[tf]:
        rows = []
        for stock, op in zip(df["Stock"], df["Open"]):
            row = profile.get(stock) or {}
            poc = row.get(f"{period} POC")
            if poc is None or pd.isna(poc) or (op > poc) != above or op == poc:
                continue
            rows.append({"Stock": stock, "Open": op, f"{period} POC": poc,
                         "From POC %": round((op / poc - 1) * 100, 2),
                         f"{period} VAH": row.get(f"{period} VAH"), f"{period} VAL": row.get(f"{period} VAL")})
        st.markdown(f"**{'🟢' if above else '🔴'} {side.capitalize()} the {period} POC** · {len(rows)} stock(s) · "
                    f"{TABS[tf]} tab's period")
        if not rows:
            st.info("None.")
            continue
        table = pd.DataFrame(rows).sort_values("From POC %", key=abs).reset_index(drop=True)
        picked = st.dataframe(chart_links(table).style.format(precision=2, na_rep="")
                              .format({"From POC %": "{:+.2f}"}), hide_index=True, width="stretch",
                              height=min(600, 40 + 35 * len(table)), key=f"pre-open-poc-{side}-{key}-{tf}-{period}",
                              column_config=STOCK_LINK, on_select="rerun", selection_mode="single-row")
        if picked.selection.rows:
            # The tapped stock's chart, on this timeframe, as on the TARGETS tab.
            show_chart(list(table["Stock"]), profile, dict(zip(df["Stock"], df["Open"])),
                       f"poc-{side}-{key}-{tf}-{period}", stock=table.loc[picked.selection.rows[0], "Stock"],
                       start_tf=tf)
        else:
            st.caption("Tap a row (the box at its left) to see the stock's chart here.")
    st.caption(f"The open vs the POC (the price with the most volume) of the {TABS[tf]} tab's volume profile period: "
               "15m Weekly, 2H / 4H Monthly, Daily 3M and 1Y. From POC %: how far the open is from it, the nearest "
               "first.")


HA_TAB = "HA AT LEVELS"
HA_BODY = 0.6        # strong: the HA body at least this part of the HA candle's range
HA_NEAR_PCT = 0.5    # near: the HA low (green) / high (red) within this % of a level
# The levels a strong candle is checked at: green at the support side, red at the resistance side.
HA_LEVELS = {True: ("POC", "VAL", "LV bottom"), False: ("POC", "VAH", "LV top")}


def heikin_ashi(bars: list[tuple]) -> list[tuple]:
    """(start, open, high, low, close) Heikin Ashi candles of (start, open, high, low, close) bars."""
    out, prev = [], None
    for t, o, h, l, c, *_ in bars:
        hc = (o + h + l + c) / 4
        ho = (o + c) / 2 if prev is None else (prev[1] + prev[4]) / 2
        prev = (t, ho, max(h, ho, hc), min(l, ho, hc), hc)
        out.append(prev)
    return out


def candle_end(start: float, tf: str) -> datetime:
    """When the `tf` candle that starts at `start` closes (at 15:30 at the latest)."""
    t = datetime.fromtimestamp(start, dhan_data.IST)
    close = t.replace(hour=15, minute=30, second=0, microsecond=0)
    if tf == "D":
        return close
    build = CHART_TFS[tf][2] or CHART_TFS[tf][0]
    open_ = t.replace(hour=9, minute=15, second=0, microsecond=0)
    k = int((t - open_).total_seconds() // 60) // build
    return min(open_ + timedelta(minutes=build * (k + 1)), close)


def ha_at_level(stock: str, sid: int, tf: str, row: dict, now: datetime, new: list) -> dict | None:
    """The last finished `tf` HA candle if it is strong (HA_BODY) and its low (green) / high (red) is near
    (HA_NEAR_PCT) one of HA_LEVELS of the tab's volume profile periods (VP_PERIODS), else None."""
    ha = heikin_ashi(chart_bars(stock, sid, tf, new))
    done = [c for c in ha if candle_end(c[0], tf) <= now]
    if not done:
        return None
    t, o, h, l, c = done[-1]
    if h <= l or abs(c - o) < HA_BODY * (h - l):
        return None
    green = c > o
    price = l if green else h
    near = []
    for period in VP_PERIODS[tf]:
        for lv in HA_LEVELS[green]:
            value = row.get(f"{period} {lv}")
            if value is None or pd.isna(value) or not value:
                continue
            off = (price / value - 1) * 100
            if abs(off) <= HA_NEAR_PCT:
                near.append((abs(off), off, f"{SHORT_PERIODS[period]} {VP_NAMES[lv]}", value))
    if not near:
        return None
    _, off, name, value = min(near)
    return {"Signal": "🟢 Green" if green else "🔴 Red", "Near": name, "Level": value,
            "HA low / high": price, "Off %": round(off, 2), "Body %": round(abs(c - o) / (h - l) * 100),
            "Candle": datetime.fromtimestamp(t, dhan_data.IST).strftime("%d %b" if tf == "D" else "%d %b %H:%M"),
            "Also near": ", ".join(n for _, _, n, _ in sorted(near)[1:])}


def todays_bars(df: pd.DataFrame, tf: str, ids: dict) -> dict[str, list] | None:
    """Today's bars of the table's stocks for chart_bars on `tf`, read from Dhan in groups (None, with the error
    shown, when Dhan fails)."""
    groups: dict[str, list] = {}
    try:
        for s in df["Stock"]:
            if s in ids:
                groups.setdefault(past_of(s, ids[s])[0], []).append((s, ids[s]))
    except dhan_data.DhanError as e:
        st.error(str(e))
        return None
    new = {}
    for since, part in groups.items():
        # Daily before 3:30: the last finished candle is yesterday's, in the saved file; no fetch.
        if TF_MINUTES[tf] or since < po.today() or cs.bucket(None).endswith("closed"):
            new |= recent_bars(part, since, TF_MINUTES[tf])
    return new


SETUP_TAB = "POC SETUPS"
SETUP_PERIODS = ("1Y", "6M", "3M", "Monthly")  # the priority: the Yearly POC first
SETUP_SMA = 50


def poc_setup(stock: str, sid: int, tf: str, row: dict, now: datetime, new: list) -> dict | None:
    """The stock's last finished `tf` candle as a POC setup: below a SETUP_PERIODS POC and crossing above the
    SMA 50 or a strong green HA candle (long), or above one and crossing below the SMA 50 or a strong red HA
    candle (short); None when neither."""
    bars = [b for b in chart_bars(stock, sid, tf, new) if candle_end(b[0], tf) <= now]
    if len(bars) < SETUP_SMA + 1:
        return None
    closes = pd.Series([b[4] for b in bars])
    sma = closes.rolling(SETUP_SMA).mean()
    close, prev, s_now, s_prev = closes.iloc[-1], closes.iloc[-2], sma.iloc[-1], sma.iloc[-2]
    t, o, h, l, c = heikin_ashi(bars)[-1]
    strong = h > l and abs(c - o) >= HA_BODY * (h - l)
    pocs = {p: row.get(f"{p} POC") for p in SETUP_PERIODS}
    pocs = {p: v for p, v in pocs.items() if v is not None and not pd.isna(v) and v}
    for long in (True, False):
        side = [p for p, v in pocs.items() if (close < v if long else close > v)]
        if not side:
            continue
        crossed = prev <= s_prev and close > s_now if long else prev >= s_prev and close < s_now
        ha = strong and (c > o) == long
        if not (crossed or ha):
            continue
        top = side[0]
        return {"Side": "🟢 Long" if long else "🔴 Short", "Priority": SHORT_PERIODS[top],
                "_rank": SETUP_PERIODS.index(top), "_both": crossed and ha, "_n": -len(side),
                "Below / above POCs": " ".join(SHORT_PERIODS[p] for p in side),
                "Trigger": " + ".join(x for x, on in ((f"SMA {SETUP_SMA} {'▲' if long else '▼'}", crossed),
                                                      (f"strong {'green' if long else 'red'} HA", ha)) if on),
                "POC": pocs[top], "From POC %": round((close / pocs[top] - 1) * 100, 2), "Close": close,
                f"SMA {SETUP_SMA}": round(s_now, 2),
                "Candle": datetime.fromtimestamp(t, dhan_data.IST).strftime("%d %b" if tf == "D" else "%d %b %H:%M")}
    return None


def show_poc_setups(df: pd.DataFrame, profile: dict, key: str) -> None:
    """POC SETUPS tab: longs below the Yearly / 6M / Quarterly / Monthly POC that cross above the SMA 50 or print
    a strong green HA candle, shorts above them crossing below the SMA 50 or a strong red HA candle; the Yearly
    first, then 6M, Quarterly and Monthly."""
    c1, c2 = st.columns([3, 2])
    tf = c1.segmented_control("Timeframe", list(TABS), default="D", format_func=lambda t: TABS[t],
                              key=f"pre-open-setup-tf-{key}") or "D"
    side = c2.segmented_control("Show", ["All", "🟢 Long", "🔴 Short"], default="All",
                                key=f"pre-open-setup-side-{key}") or "All"
    ids, now = po.stock_ids(), datetime.now(dhan_data.IST)
    rows, failed = [], []
    with st.spinner(f"Reading today's {TABS[tf]} candles (once per candle)..."):
        new = todays_bars(df, tf, ids)
        if new is None:
            return
        for stock, op in zip(df["Stock"], df["Open"]):
            if stock not in ids:
                continue
            try:
                got = poc_setup(stock, ids[stock], tf, profile.get(stock) or {}, now, new.get(stock, []))
            except dhan_data.DhanError:
                failed.append(stock)
                continue
            if got and (side == "All" or got["Side"] == side):
                rows.append({"Stock": stock, **got, "Open": op})
    if failed:
        st.caption(f"No {TABS[tf]} candles for {len(failed)}: {', '.join(failed)}.")
    if not rows:
        st.info(f"No stock below / above a Yearly, 6M, Quarterly or Monthly POC with a {TABS[tf]} SMA {SETUP_SMA} "
                "cross or a strong HA candle on the last finished candle.")
    else:
        table = pd.DataFrame(rows)
        # Longs, then shorts; within each the Yearly POC first, then 6M, 3M, Monthly; both triggers, then the
        # most POCs on that side, then the nearest to the POC.
        table = table.assign(_short=table["Side"] != "🟢 Long", _a=table["From POC %"].abs(), _b=~table["_both"])
        table = (table.sort_values(["_short", "_rank", "_b", "_n", "_a"])
                 .drop(columns=[c for c in table.columns if c.startswith("_")]).reset_index(drop=True))
        longs = int((table["Side"] == "🟢 Long").sum())
        st.caption(f"{len(table)} stock(s) · {longs} long, {len(table) - longs} short · last finished {TABS[tf]} "
                   "candle · Yearly POC first, then 6M, Quarterly, Monthly")
        picked = st.dataframe(
            chart_links(table, tf).style.map(lambda v: colour("▲" if "Long" in str(v) else "▼" if "Short" in str(v) else ""),
                                             subset=["Side"])
            .format({"POC": "{:.2f}", "From POC %": "{:+.2f}", "Close": "{:.2f}", f"SMA {SETUP_SMA}": "{:.2f}",
                     "Open": "{:.2f}"}, na_rep=""),
            hide_index=True, width="stretch", height=min(600, 40 + 35 * len(table)), key=f"pre-open-setup-{key}-{tf}",
            on_select="rerun", selection_mode="single-row", column_config=STOCK_LINK)
        if picked.selection.rows:
            show_chart(list(table["Stock"]), profile, dict(zip(df["Stock"], df["Open"])), f"setup-{key}",
                       stock=table.loc[picked.selection.rows[0], "Stock"], start_tf=tf,
                       levels=list(SETUP_PERIODS))
        else:
            st.caption("Tap a row (the box at its left) to see the stock's chart here.")
    with st.expander("📖 The rules"):
        st.caption(f"Long: the last finished {TABS[tf]} candle closed below a Yearly / 6M / Quarterly / Monthly POC and "
                   f"crossed above the SMA {SETUP_SMA} (the candle before closed at or below it) or is a strong green "
                   f"Heikin Ashi candle (body at least {HA_BODY:.0%} of its range). Short: closed above a POC and crossed "
                   f"below the SMA {SETUP_SMA} or a strong red HA candle. Priority: the longest period's POC it is "
                   "below (long) / above (short); Below / above POCs: all of them; POC and From POC %: the priority "
                   "POC. Within a priority: both triggers first, then the most POCs, then the nearest. Daily: "
                   "yesterday's candle until 3:30 PM. Refresh to update.")


def show_ha_levels(df: pd.DataFrame, profile: dict, key: str) -> None:
    """HA AT LEVELS tab: the stocks whose last finished HA candle on the chosen timeframe is a strong green one
    near a POC, VAL or the period's Low, or a strong red one near a VAH, POC or the period's High."""
    c1, c2 = st.columns([3, 2])
    tf = c1.segmented_control("Timeframe", list(TABS), default="15m", format_func=lambda t: TABS[t],
                              key=f"pre-open-ha-tf-{key}") or "15m"
    side = c2.segmented_control("Show", ["All", "🟢 Green", "🔴 Red"], default="All",
                                key=f"pre-open-ha-side-{key}") or "All"
    ids, now = po.stock_ids(), datetime.now(dhan_data.IST)
    rows, failed = [], []
    with st.spinner(f"Reading today's {TABS[tf]} candles (once per candle)..."):
        new = todays_bars(df, tf, ids)
        if new is None:
            return
        for stock, op in zip(df["Stock"], df["Open"]):
            if stock not in ids:
                continue
            try:
                got = ha_at_level(stock, ids[stock], tf, profile.get(stock) or {}, now, new.get(stock, []))
            except dhan_data.DhanError:
                failed.append(stock)
                continue
            if got and (side == "All" or got["Signal"] == side):
                rows.append({"Stock": stock, **got, "Open": op})
    periods = " and ".join(VP_PERIODS[tf])
    if failed:
        st.caption(f"No {TABS[tf]} candles for {len(failed)}: {', '.join(failed)}.")
    if not rows:
        st.info(f"No strong {TABS[tf]} HA candle near a {periods} level on the last finished candle.")
    else:
        table = pd.DataFrame(rows)
        table = table.assign(_g=table["Signal"] != "🟢 Green", _a=table["Off %"].abs()).sort_values(["_g", "_a"]).drop(columns=["_g", "_a"])
        table = table.reset_index(drop=True)
        greens = int((table["Signal"] == "🟢 Green").sum())
        st.caption(f"{len(table)} stock(s) · {greens} green, {len(table) - greens} red · last finished {TABS[tf]} "
                   f"candle · {periods} levels · the nearest first")
        phone = on_phone()
        picked = st.dataframe(
            chart_links(table, tf).style.map(lambda v: colour("▲" if "Green" in str(v) else "▼" if "Red" in str(v) else ""),
                                         subset=["Signal"])
            .format({"Level": "{:.2f}", "HA low / high": "{:.2f}", "Off %": "{:+.2f}", "Open": "{:.2f}"}, na_rep=""),
            hide_index=True, width="stretch", height=min(600, 40 + 35 * len(table)), key=f"pre-open-ha-{key}-{tf}",
            on_select="rerun", selection_mode="single-row",
            column_config=STOCK_LINK | ({"Stock": st.column_config.LinkColumn(
                "Stock", display_text=r"[?&]symbol=([^&]+)$", pinned=True)} if phone else {}))
        if picked.selection.rows:
            show_chart(list(table["Stock"]), profile, dict(zip(df["Stock"], df["Open"])), f"ha-{key}",
                       stock=table.loc[picked.selection.rows[0], "Stock"], start_tf=tf, start_candles="Heikin Ashi")
        else:
            st.caption("Tap a row (the box at its left) to see the stock's chart here, in Heikin Ashi.")
        render_ai_brief(table, f"Pre open HA AT LEVELS {TABS[tf]} (strong Heikin Ashi candles at volume profile "
                        f"{periods} levels)", key=f"pre-open-ha-{key}-{tf}", link=lambda s: chart_url(s, tf))
    with st.expander("📖 The rules"):
        st.caption(f"Strong: the Heikin Ashi body is at least {HA_BODY:.0%} of the HA candle's range. Green: its HA low "
                   f"within {HA_NEAR_PCT:g}% of a POC, VAL or the period's Low; red: its HA high within {HA_NEAR_PCT:g}% "
                   "of a VAH, POC or the period's High. Off %: how far from the level (the nearest one; Also near: the "
                   "others). Levels per timeframe: 15m Weekly, 2H / 4H Monthly, Daily 3M and 1Y. The last finished "
                   "candle: Daily is yesterday's until 3:30 PM. 2H / 4H built from hourly bars "
                   "from 9:15; refresh to update.")


RSI_ZONE_TAB = "RSI 50-60"


def show_rsi_zone(df: pd.DataFrame, key: str) -> None:
    """RSI 50-60 tab: the stocks whose last finished candle's RSI (14) was 50 to 60 on the chosen timeframe (a
    bullish stock often jumps from there straight over 60), with the price at which it would reach 60 and
    whether the open already took it over 60; those first, then the nearest to 60."""
    tf = st.segmented_control("Timeframe", ["15m", "2H", "4H", "D"], default="D", format_func=lambda t: TABS[t],
                              key=f"pre-open-rsi-zone-tf-{key}") or "D"
    if f"RSI prev {tf}" not in df:
        st.info("The RSI 50-60 figures are saved by the morning run from its next run on.")
        return
    prev = pd.to_numeric(df[f"RSI prev {tf}"], errors="coerce")
    zone = df[(prev >= 50) & (prev < 60)].copy()
    if zone.empty:
        st.info(f"No stock's last {TABS[tf]} RSI was between 50 and 60.")
        return
    zone["RSI before"] = prev[zone.index]
    zone["RSI at open"] = pd.to_numeric(zone[f"RSI {tf}"].astype(str).str.extract(r"(\d+(?:\.\d+)?)$")[0],
                                        errors="coerce")
    zone["Over 60 at open"] = zone[f"RSI {tf}"].astype(str).str.startswith("▲60").map({True: "✅", False: ""})
    zone["RSI 60 at"] = pd.to_numeric(zone[f"RSI 60 at {tf}"], errors="coerce")
    zone["To 60 %"] = ((zone["RSI 60 at"] / zone["Open"] - 1) * 100).round(2)
    zone["Trend"] = zone.get(f"Trend {tf}", "")
    zone = zone.sort_values(["Over 60 at open", "To 60 %"], ascending=[False, True])
    shown = chart_links(zone[["Stock", "RSI before", "RSI at open", "Over 60 at open", "RSI 60 at", "Open", "To 60 %",
                              "Gap %", "Trend"]], tf if tf != "D" else "D")
    crossed = int((zone["Over 60 at open"] == "✅").sum())
    st.caption(f"{len(zone)} stocks with the last {TABS[tf]} RSI between 50 and 60; {crossed} over 60 at the open.")
    st.dataframe(shown, hide_index=True, width="stretch",
                 column_config=STOCK_LINK | {
                     "RSI before": st.column_config.NumberColumn(format="%.1f", help=f"The last finished {TABS[tf]} candle's RSI (14)"),
                     "RSI at open": st.column_config.NumberColumn(format="%.0f", help="With the open as the new candle's price"),
                     "RSI 60 at": st.column_config.NumberColumn(format="%.2f", help="The price at which the RSI would be 60"),
                     "Open": st.column_config.NumberColumn(format="%.2f"),
                     "To 60 %": st.column_config.NumberColumn(format="%+.2f%%", help="How far the RSI-60 price is from the open"),
                     "Gap %": st.column_config.NumberColumn(format="%+.2f%%")})
    st.caption("A stock in the 50-60 zone that is bullish often jumps straight over 60: watch the nearest ones "
               "(smallest To 60 %). ✅: the open already took the RSI over 60.")


RULES_TAB = "VP RULES"
RULE_SMAS = (5, 20, 50)  # the VP RULES filters' daily SMAs (pre_open.py's "D SMA<n>" cells: the open vs the SMA)
# VP RULES' Bullish / Bearish lists, per timeframe: (the lower volume profile, the higher ones). Bullish: the lower
# profile's value area near (BREAK_NEAR_PCT) a higher one's VAL, then the close crosses above the lower VAH or High;
# Bearish: near a higher VAH, then below the lower VAL or Low. Daily: the session before the candle's, built from
# 15-minute bars with volume (daily_profiles); Weekly: last week's.
BREAK_PERIODS = {"15m": ("Daily", ("Monthly",)), "2H": ("Weekly", ("Monthly", "3M", "6M")),
                 "4H": ("Weekly", ("Monthly", "3M", "6M")), "D": ("Weekly", ("3M", "6M", "1Y"))}
BREAK_NEAR_PCT = {"15m": 0.5, "2H": 1.0, "4H": 1.0, "D": 2.0}
# And on any timeframe: the close crossing above the 3M, 6M or 1Y VAH (Bullish) / below their VAL (Bearish).
BIG_PERIODS = ("1Y", "6M", "3M")
RULE_NEAR, RULE_BIG = "Value area break", "3M / 6M / 1Y cross"
# And: a new strong Heikin Ashi candle (the one before not strong of that colour). Bullish: green, wholly between
# the Low and the VAL (above the Low, below the VAL) of one or more of the timeframe's HA_RULE_PERIODS profiles. Bearish: red, closing below the Daily
# (the session before) and Weekly Lows while both Lows are above the Monthly, 3M, 6M and 1Y POCs (HA_BEAR_POCS).
HA_RULE_PERIODS = {"15m": ("Daily", "Weekly", "Monthly"), "2H": ("Weekly", "Monthly", "3M"),
                   "4H": ("Weekly", "Monthly", "3M"), "D": ("Monthly", "3M", "1Y")}
HA_BEAR_POCS = ("Monthly", "3M", "6M", "1Y")
RULE_HA = {True: "Strong HA between Low and VAL", False: "Strong HA below D/W Low"}
ALL_TF = "All"
SHORT_PERIODS.setdefault("Daily", "D")


@st.cache_data(ttl=12 * 3600, show_spinner=False)
def daily_profiles(sid: int, today: str) -> dict[str, dict]:
    """{session date: its volume profile levels (volume_profile.levels)} of a stock's sessions in the last week
    before `today`, from Dhan's 15-minute bars with volume ({} when Dhan fails)."""
    import volume_profile
    for attempt in range(4):
        try:
            bars = dhan_data.candles(sid, 15, days=8, instrument="EQUITY", segment="NSE_EQ")
            break
        except dhan_data.DhanError as e:
            if "429" not in str(e) or attempt == 3:
                return {}
            time.sleep(1 + attempt)
    frame = pd.DataFrame(bars, columns=["t", "open", "high", "low", "close", "volume"])
    frame["day"] = frame["t"].map(cs.ist_date)
    out = {}
    for day, part in frame[frame["day"] < today].groupby("day"):
        got = volume_profile.levels(part)
        if got:
            out[day] = got
    return out


def vp_break(stock: str, sid: int, tf: str, row: dict, now: datetime, new: list, back: int, bull: bool) -> dict | None:
    """The stock as a `tf` Bullish (bull) / Bearish, on one of the last `back` finished candles (the candle before
    on the other side), by either rule (its "Rule"): RULE_NEAR, the lower BREAK_PERIODS profile's value area is
    within BREAK_NEAR_PCT of a higher one's VAL (bull) / VAH, and the candle closed above the lower VAH or High
    (bull) / below its VAL or Low; RULE_BIG, the candle closed above a 3M, 6M or 1Y VAH (bull) / below its VAL;
    RULE_HA, a new strong HA candle wholly between an HA_RULE_PERIODS profile's Low and VAL (bull, green) /
    closing below the Daily and Weekly Lows while both are above every HA_BEAR_POCS POC (red). None when none."""
    bars = [b for b in chart_bars(stock, sid, tf, new) if candle_end(b[0], tf) <= now]
    if len(bars) < 2:
        return None
    lower, highers = BREAK_PERIODS[tf]
    pct = BREAK_NEAR_PCT[tf] / 100
    edge = "VAL" if bull else "VAH"  # of the higher profile
    breaks = (("VAH", "VAH"), ("LV top", "High")) if bull else (("VAL", "VAL"), ("LV bottom", "Low"))
    days = daily_profiles(sid, po.today()) if not bull or "Daily" in (lower, *HA_RULE_PERIODS[tf]) else {}
    ha = heikin_ashi(bars)

    def strong(k: int) -> bool:  # a strong HA candle of the side's colour
        _, o, h, l, c = ha[k]
        return h > l and abs(c - o) >= HA_BODY * (h - l) and (c > o) == bull
    for i in range(len(bars) - 1, max(len(bars) - 1 - back, 0), -1):
        if lower == "Daily":  # the session before the candle's
            before = [d for d in days if d < cs.ist_date(bars[i][0])]
            low_vp = days[max(before)] if before else None
        else:
            low_vp = {lv: row.get(f"{lower} {lv}") for lv in ("VAH", "VAL", "LV top", "LV bottom")}
        prev, close = bars[i - 1][4], bars[i][4]
        when = datetime.fromtimestamp(bars[i][0], dhan_data.IST).strftime("%d %b" if tf == "D" else "%d %b %H:%M")
        at, crossed = [], []
        if low_vp and not any(low_vp.get(lv) is None or pd.isna(low_vp.get(lv)) for lv in ("VAH", "VAL")):
            at = [p for p in highers if row.get(f"{p} {edge}") and not pd.isna(row.get(f"{p} {edge}"))
                  and low_vp["VAL"] * (1 - pct) <= row[f"{p} {edge}"] <= low_vp["VAH"] * (1 + pct)]
            crossed = [(name, low_vp[lv]) for lv, name in breaks
                       if low_vp.get(lv) is not None and not pd.isna(low_vp[lv])
                       and (prev <= low_vp[lv] < close if bull else prev >= low_vp[lv] > close)]
        if at and crossed:  # RULE_NEAR
            name, level = crossed[0]
            return {"Rule": RULE_NEAR, "Lower VP": SHORT_PERIODS[lower],
                    f"At {edge} of": " ".join(SHORT_PERIODS[p] for p in at), edge: row[f"{at[0]} {edge}"],
                    "Crossed " + ("above" if bull else "below"): " + ".join(n for n, _ in crossed),
                    "Level": level, "From level %": round((close / level - 1) * 100, 2), "Close": close,
                    "Crossed": when, "_t": bars[i][0]}
        big_edge = "VAH" if bull else "VAL"  # RULE_BIG
        big = [(f"{p} {big_edge}", row[f"{p} {big_edge}"]) for p in BIG_PERIODS
               if row.get(f"{p} {big_edge}") and not pd.isna(row.get(f"{p} {big_edge}"))
               and (prev <= row[f"{p} {big_edge}"] < close if bull else prev >= row[f"{p} {big_edge}"] > close)]
        if big:
            level = big[0][1]
            return {"Rule": RULE_BIG, "Lower VP": "", f"At {edge} of": "", edge: None,
                    "Crossed " + ("above" if bull else "below"): " + ".join(n for n, _ in big),
                    "Level": level, "From level %": round((close / level - 1) * 100, 2), "Close": close,
                    "Crossed": when, "_t": bars[i][0]}
        if strong(i) and not strong(i - 1):  # RULE_HA
            ok = lambda v: v is not None and not pd.isna(v) and v
            before = [d for d in days if d < cs.ist_date(bars[i][0])]
            daily = days[max(before)] if before else {}  # the session before the candle's
            _, _, h, l, hc = ha[i]
            if bull:  # wholly between the Low and VAL of one (or more) HA_RULE_PERIODS profile
                vps = {p: daily if p == "Daily" else {lv: row.get(f"{p} {lv}") for lv in ("VAL", "LV bottom")}
                       for p in HA_RULE_PERIODS[tf]}
                inside = [(p, vp["LV bottom"], vp["VAL"]) for p, vp in vps.items()
                          if ok(vp.get("LV bottom")) and ok(vp.get("VAL")) and vp["LV bottom"] < l and h < vp["VAL"]]
                if inside:
                    level = max(lo for _, lo, _ in inside)
                    return {"Rule": RULE_HA[bull], "Lower VP": "", f"At {edge} of": "", edge: None,
                            "Crossed above": " / ".join(f"{SHORT_PERIODS[p]} Low {lo:g} – VAL {va:g}"
                                                        for p, lo, va in inside),
                            "Level": level, "From level %": round((close / level - 1) * 100, 2), "Close": close,
                            "Crossed": when, "_t": bars[i][0]}
            else:  # closed below the Daily and Weekly Lows, both above every HA_BEAR_POCS POC
                lows = [daily.get("LV bottom"), row.get("Weekly LV bottom")]
                pocs = [row.get(f"{p} POC") for p in HA_BEAR_POCS]
                if all(ok(v) for v in lows + pocs) and min(lows) > max(pocs) and hc < min(lows):
                    level = min(lows)
                    return {"Rule": RULE_HA[bull], "Lower VP": "", f"At {edge} of": "", edge: None,
                            "Crossed below": "D + W Low (above M Q 6M Y POC)",
                            "Level": level, "From level %": round((close / level - 1) * 100, 2), "Close": close,
                            "Crossed": when, "_t": bars[i][0]}
    return None


def side_rows(df: pd.DataFrame, profile: dict, tf: str, back: int, bull: bool) -> pd.DataFrame | None:
    """{Stock (+ Timeframe with ALL_TF) + vp_break's columns} of the stocks that pass vp_break on `tf`, or on each
    timeframe with ALL_TF, a row per trigger (None when Dhan fails)."""
    ids, now = po.stock_ids(), datetime.now(dhan_data.IST)
    rows = []
    for one in (list(TABS) if tf == ALL_TF else [tf]):
        with st.spinner(f"Reading today's {TABS[one]} candles (once per candle)..."):
            new = todays_bars(df, one, ids)
            if new is None:
                return None
            for stock in df["Stock"]:
                if stock not in ids:
                    continue
                try:
                    got = vp_break(stock, ids[stock], one, profile.get(stock) or {}, now, new.get(stock, []), back, bull)
                except dhan_data.DhanError:
                    continue
                if got:
                    rows.append({"Stock": stock, **({"Timeframe": TABS[one]} if tf == ALL_TF else {}), **got})
    return pd.DataFrame(rows)


def strong_ha_daily(df: pd.DataFrame) -> dict[str, str]:
    """{stock: "green" | "red"} for the stocks whose last finished Daily Heikin Ashi candle is strong (body at
    least HA_BODY of its range); stocks without a strong one are left out. Daily is yesterday's until 3:30 PM."""
    ids, now = po.stock_ids(), datetime.now(dhan_data.IST)
    new = todays_bars(df, "D", ids)
    if new is None:
        return {}
    out = {}
    for stock in df["Stock"]:
        if stock not in ids:
            continue
        try:
            ha = heikin_ashi(chart_bars(stock, ids[stock], "D", new.get(stock, [])))
        except dhan_data.DhanError:
            continue
        done = [c for c in ha if candle_end(c[0], "D") <= now]
        if not done:
            continue
        _, o, h, l, c = done[-1]
        if h > l and abs(c - o) >= HA_BODY * (h - l):
            out[stock] = "green" if c > o else "red"
    return out


def rule_filters(key: str) -> dict:
    """The VP RULES filter checkboxes, in a panel that opens on a tap (closed, it keeps the table near the top on
    a phone): the daily SMAs, the strong Daily HA candles and the volume profile periods that count."""
    with st.expander("🔎 Filters"):
        st.caption("Daily SMA (the open above it for bullish stocks, below it for bearish)")
        cols = st.columns(len(RULE_SMAS))
        smas = [n for n, c in zip(RULE_SMAS, cols) if c.checkbox(f"SMA {n}", key=f"pre-open-rules-sma{n}-{key}")]
        st.caption("Strong Daily Heikin Ashi candle (the last finished one)")
        c1, c2 = st.columns(2)
        green = c1.checkbox("🟢 Strong HA green", key=f"pre-open-rules-hag-{key}")
        red = c2.checkbox("🔴 Strong HA red", key=f"pre-open-rules-har-{key}")
        st.caption("Volume profile periods that count for View, Agree and Bullish / Bearish")
        cols = st.columns(len(VIEW_PERIODS))
        periods = [label for label, c in zip(VIEW_PERIODS.values(), cols)
                   if c.checkbox(label, value=True, key=f"pre-open-rules-p{label}-{key}")]
        every = st.checkbox("Every ticked period must agree (Bullish: bullish on all of them; Bearish: bearish on "
                            "all; Range: range on all)", key=f"pre-open-rules-every-{key}")
        deliv = st.number_input("Delivery % at least (NSE, the last trading day; 0: any)", 0, 100, 0, step=5,
                                key=f"pre-open-rules-deliv-{key}",
                                help="The share of the day's traded shares actually delivered: high means real "
                                     "buying or selling, not intraday churn")
    return {"smas": smas, "green": green, "red": red, "periods": periods or list(VIEW_PERIODS.values()),
            "every": every, "deliv": deliv}


def apply_rule_filters(table: pd.DataFrame, df: pd.DataFrame, f: dict, side: str) -> pd.DataFrame:
    """The VP RULES rows left by the filters (rule_filters) and the Show choice, with View and Agree counted over
    the ticked periods only. A stock's side is its Agree's sign; the SMA and HA filters check it on that side."""
    periods = f["periods"]
    biases = table["_biases"].map(lambda b: {p: v for p, v in b.items() if p in periods})
    agree = biases.map(lambda b: sum(v == "Bullish" for v in b.values()) - sum(v == "Bearish" for v in b.values()))
    table = table.assign(Agree=agree, View=[view({x: [p for p in periods if b.get(p) == x]
                                                    for x in ("Bullish", "Bearish", "Range")
                                                    if any(v == x for v in b.values())}, a)
                                               for b, a in zip(biases, agree)])
    if f["every"]:
        same = biases.map(lambda b: len(set(b.values())) == 1 and len(b) == len(periods))
        table = table[same]
    if side != "All":
        table = table[table["Agree"] > 0] if "Bull" in side else table[table["Agree"] < 0] if "Bear" in side \
            else table[table["Agree"] == 0]
    if f["smas"]:
        cells = df.set_index("Stock")
        for n in f["smas"]:
            col = f"D SMA{n}"
            if col not in cells:
                st.caption(f"This morning's result has no Daily SMA {n}: that filter is left out.")
                continue
            cell = table["Stock"].map(cells[col]).fillna("")
            up = cell.str.contains("above|UP", regex=True)
            down = cell.str.contains("below|DOWN", regex=True)
            table = table[((table["Agree"] > 0) & up) | ((table["Agree"] < 0) & down)]
    if f["green"] or f["red"]:
        with st.spinner("Reading the Daily candles for the Heikin Ashi filter..."):
            ha = strong_ha_daily(df[df["Stock"].isin(table["Stock"])])
        got = table["Stock"].map(ha).fillna("")
        if f["green"] and f["red"]:  # each stock on its own side
            keep = ((table["Agree"] > 0) & (got == "green")) | ((table["Agree"] < 0) & (got == "red"))
        else:
            keep = got == ("green" if f["green"] else "red")
        table = table[keep].assign(HA=got[keep].map({"green": "🟢 strong", "red": "🔴 strong"}))
    return table


DAILY_SMA = 5  # VP RULES: a Bullish trigger only with the last daily close at or above its SMA 5, a Bearish one at or below


def daily_close_sma(stock: str, day: str, n: int = DAILY_SMA) -> tuple[float, float] | None:
    """(the last daily close before `day`, the SMA n of the daily closes to it), from the stored candles."""
    sid = po.stock_ids().get(stock)
    if sid is None:
        return None
    closes = [b[4] for b in past_of(stock, sid)[1].get("D", []) if cs.ist_date(b[0]) < day]
    if len(closes) < n:
        return None
    return closes[-1], sum(closes[-n:]) / n


# CLOSE AT VPS (a tab beside VP RULES' Rules; the Rules tab and its filters are not changed): the price in a band of
# a volume profile (below the VAH down to the POC, below the POC down to the VAL, or below the VAL down to the
# period's Low), Bullish with the price above the daily SMA, Bearish below it. Range: in no band.
AT_PERIODS = {"2Y": 16, "1Y": 8, "6M": 4, "3M": 2, "Monthly": 1}  # the periods, longest first, and their weights
AT_SMA = 20  # the daily SMA
AT_PROMPT = f"""You are a concise market analyst for an Indian stock / F&O trader (NSE). You get the trader's CLOSE AT
VPS table: each stock's price (live in market hours, else the last close), its daily SMA {AT_SMA}, and its 2Y, 1Y, 6M,
3M and Monthly volume profile levels (POC, VAH, VAL, Low: the bottom of the lower low volume zone).

The rules the table is sorted by:
1. A band of a profile: below the VAH down to the POC, below the POC down to the VAL, below the VAL down to the Low.
2. Bullish: the price in a band of at least one profile and above its daily SMA {AT_SMA}; Bearish: the same, below
   the SMA. Range: in no band.
3. More profiles with the price in a band = a stronger setup; the longer periods count more (2Y most, then 1Y, 6M,
   3M, Monthly). Bands of several profiles close together make a strong zone.
4. Bullish: the level just below (the band's floor: POC, VAL or Low) is support, the next level above (POC, VAH, or
   a longer period's level) the target. Bearish: the band's ceiling is resistance, the next level below the target.
5. Far from the SMA = stretched; a price near the SMA can flip sides.

Write, readable on a phone:
- **Best calls** (up to 6): Stock - Bullish / Bearish - ⏱ timeframe - which band(s) and periods - target level -
  invalidation level (where the call is wrong: e.g. a close back across the SMA {AT_SMA} or through the band's floor /
  ceiling). ⏱ timeframe: how long the call holds, from the longest profile whose band backs it: Monthly: "A few days
  to 2 weeks"; 3M: "2 to 6 weeks"; 6M: "1 to 3 months"; 1Y / 2Y: "3 months or more". The target is that period's
  level.
- **Avoid**: stocks whose signals conflict, one line.
Use only the numbers in the table, no news. Under 250 words. End with one line: rules-based, not advice."""


def at_zone(levels: dict, period: str, price: float) -> str:
    """The band of the period's profile the price is in ("VAH – POC", "POC – VAL", "VAL – Low"), else ""."""
    poc, vah, val, low = (levels.get(f"{period} {k}") for k in ("POC", "VAH", "VAL", "LV bottom"))
    if any(v is None or pd.isna(v) for v in (poc, vah, val)):
        return ""
    low = None if low is None or pd.isna(low) else low
    return ("VAH – POC" if poc <= price < vah else "POC – VAL" if val <= price < poc else
            "VAL – Low" if low is not None and low <= price < val else "")


# VP RULES' AI prediction reads the Close at VPs table too: its columns get this prefix, and its rules this text.
AT_AI_PREFIX = "CAV "
AT_RULES_FOR_VP = ("\n\nThe table also has each stock's CLOSE AT VPS columns (prefixed \"CAV \"): the price (live in "
                   f"market hours, else the last close), its daily SMA {AT_SMA}, the band it is in on each of the 2Y, "
                   "1Y, 6M, 3M and Monthly volume profiles and those profiles' VAH, POC, VAL and Low. Its rules:"
                   + AT_PROMPT.split("The rules the table is sorted by:", 1)[1].split("\n\nWrite, readable", 1)[0]
                   + "\nRead both: a stock whose VP RULES Agree and CLOSE AT VPS side point the same way is the "
                   "strongest call; when they disagree, say so and prefer to avoid it. A stock in only one of them "
                   "is judged on that one's rules. In each call, say which table(s) back it. ⏱ timeframe of a call "
                   "backed by CLOSE AT VPS, from its longest profile in a band: Monthly: \"A few days to 2 weeks\"; "
                   "3M: \"2 to 6 weeks\"; 6M: \"1 to 3 months\"; 1Y / 2Y: \"3 months or more\" (backed by "
                   "both tables: the longer of the two).")


def close_at_table(df: pd.DataFrame, profile: dict, day: str) -> pd.DataFrame:
    """The Close at VPs rows (no delivery columns), the most profiles in a band first; empty if none."""
    rows = []
    with st.spinner(f"Reading the daily SMA {AT_SMA}..."):
        for r in df.to_dict("records"):
            stock, levels = r["Stock"], profile.get(r["Stock"]) or {}
            now = r.get("_now")
            live = now is not None and not pd.isna(now)
            price = now if live else levels.get("Close")
            got = daily_close_sma(stock, day, AT_SMA)
            if price is None or pd.isna(price) or not got:
                continue
            sma = got[1]
            up = price > sma
            zones = {p: at_zone(levels, p, price) for p in AT_PERIODS}
            hits = [p for p, z in zones.items() if z]
            side = ("🟢 Bullish" if up else "🔴 Bearish") if hits else "⚪ Range"
            mark = "🟢" if up else "🔴"
            rows.append({"Stock": stock, "Side": side, "Periods": len(hits),
                         "_weight": sum(AT_PERIODS[p] for p in hits), "Price": price,
                         "Price is": "Live" if live else "Last close", f"SMA {AT_SMA}": sma,
                         f"vs SMA {AT_SMA} %": 100 * (price / sma - 1),
                         **{p: f"{mark} {z}" if z else "" for p, z in zones.items()}})
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows).sort_values(["Periods", "_weight", f"vs SMA {AT_SMA} %"], ascending=False,
                                          key=lambda c: c.abs() if c.name == f"vs SMA {AT_SMA} %" else c,
                                          kind="stable").drop(columns="_weight").reset_index(drop=True)


def close_at_ai_rows(table: pd.DataFrame, profile: dict) -> pd.DataFrame:
    """The AI's rows of the Close at VPs table: the Bullish and Bearish stocks (strongest first, as sorted) with
    the level prices of each period."""
    if table.empty:
        return pd.DataFrame()
    ai_rows = []
    for r in table[table["Side"] != "⚪ Range"].to_dict("records"):
        levels = profile.get(r["Stock"]) or {}
        ai_rows.append({"Stock": r["Stock"], "Side": r["Side"].split(" ", 1)[1], "Periods": r["Periods"],
                        "Price": r["Price"], f"SMA {AT_SMA}": r[f"SMA {AT_SMA}"],
                        f"vs SMA {AT_SMA} %": r[f"vs SMA {AT_SMA} %"],
                        **{f"{p} band": r[p].split(" ", 1)[1] if r[p] else "" for p in AT_PERIODS},
                        **{f"{p} {name}": levels.get(f"{p} {lv}") for p in AT_PERIODS
                           for name, lv in (("VAH", "VAH"), ("POC", "POC"), ("VAL", "VAL"), ("Low", "LV bottom"))}})
    return pd.DataFrame(ai_rows)


def show_close_at_vps(df: pd.DataFrame, profile: dict, key: str, day: str) -> None:
    """CLOSE AT VPS tab: each stock's price (the live one while the market is open, else the last close) at its
    2Y, 1Y, 6M, 3M and Monthly volume profile levels, Bullish / Bearish by the daily SMA AT_SMA, in tabs."""
    table = close_at_table(df, profile, day)
    if table.empty:
        st.info("No stock has both a price and enough daily candles.")
        return
    table = nse_daily.add_delivery(table, key="Stock")
    first = ["Stock", "Price", "Side", "Periods", *AT_PERIODS, f"SMA {AT_SMA}", f"vs SMA {AT_SMA} %", "Price is"]
    table = table[first + [c for c in table.columns if c not in first]]  # the delivery columns after
    sides = ["🟢 Bullish", "🔴 Bearish", "⚪ Range"]
    phone = on_phone()
    for tab, side in zip(st.tabs([f"{x} ({int((table['Side'] == x).sum())})" for x in sides] + [f"All ({len(table)})"]),
                         sides + ["All"]):
        with tab:
            part = table if side == "All" else table[table["Side"] == side]
            if part.empty:
                st.info("No stock right now.")
                continue
            big = nse_daily.big_delivered if nse_daily.DELIVERED_TIMES in part else lambda styler: styler
            st.dataframe(big(chart_links(part.reset_index(drop=True), "D").style)
                         .format({"Price": "{:.2f}", f"SMA {AT_SMA}": "{:.2f}", f"vs SMA {AT_SMA} %": "{:+.2f}"},
                                 na_rep=""),
                         hide_index=True, width="stretch", height=min(700, 40 + 35 * len(part)),
                         key=f"pre-open-at-{key}-{side}",
                         column_config=STOCK_LINK | nse_daily.COLUMNS | {
                             "Price": st.column_config.NumberColumn(
                                 "Close", help="The current price while the market is open, else the last close "
                                               "(Price is says which)"),
                             "Periods": st.column_config.NumberColumn(
                                 "Periods", help="How many of the 5 periods have the price at a level on its side"),
                             **{p: st.column_config.TextColumn(p, help=f"Where the price is on the {p} volume profile")
                                for p in AT_PERIODS}} | ({"Stock": st.column_config.LinkColumn(
                             "Stock", display_text=r"[?&]symbol=([^&]+)$", pinned=True)} if phone else {}))
    # The AI: the Bullish and Bearish stocks (strongest first, as sorted) with the level prices of each period.
    render_ai_brief(close_at_ai_rows(table, profile), f"Pre open CLOSE AT VPS ({day}, price "
                    f"{'live' if (table['Price is'] == 'Live').any() else 'last close'})",
                    key=f"pre-open-at-{key}", system=AT_PROMPT, label="🤖 AI prediction (close at volume profiles)",
                    button="Predict", link=lambda s: chart_url(s, "D"))
    with st.expander("📖 The rules"):
        st.caption(f"The bands of each of the 2Y, 1Y, 6M, 3M and Monthly volume profiles: below the VAH down to the "
                   "POC (VAH – POC), below the POC down to the VAL (POC – VAL), and below the VAL down to the period's "
                   f"Low, the bottom of its lower low volume zone (VAL – Low). 🟢 Bullish: in a band of at least one "
                   f"profile with the price above its daily SMA {AT_SMA}; 🔴 Bearish: the same, below the SMA. ⚪ Range: "
                   "in no band (above every VAH or below every Low). The price: the live one while the market is "
                   "open, else the last close; the SMA: of the daily closes before today. Periods: how many profiles "
                   "have it in a band; the most first, then the longer periods (2Y counts most), then the furthest "
                   "from the SMA. Monthly: the last finished month; 3M to 2Y up to the last close. The VP RULES tab "
                   "and its filters are separate and unchanged.")


def with_daily_sma(rows: pd.DataFrame, day: str, up: bool) -> pd.DataFrame:
    """The trigger rows whose last daily close is on the trigger's side of the daily SMA DAILY_SMA (Bullish: close
    >= SMA, Bearish: close <= SMA); a stock without enough daily candles is left out."""
    if rows.empty:
        return rows
    got = {s: daily_close_sma(s, day) for s in rows["Stock"].unique()}
    keep = rows["Stock"].map(lambda s: bool(got[s]) and (got[s][0] >= got[s][1] if up else got[s][0] <= got[s][1]))
    return rows[keep].reset_index(drop=True)


def show_vp_rules(df: pd.DataFrame, profile: dict, key: str, day: str) -> None:
    """VP RULES tab: each stock's open (and last price) against the Weekly, Monthly, Quarterly and Yearly value
    areas, what the volume profile rules say (VP_RULES), and an AI prediction from those rules."""
    now = datetime.now(dhan_data.IST)
    today = day == now.date().isoformat() and (now.hour, now.minute) >= (9, 15)
    closes30 = {}
    if today:  # the 80% rule: today's 30-minute closes (the 15-minute bars all tabs share)
        ids = po.stock_ids()
        groups: dict[str, list] = {}
        try:
            for s in df["Stock"]:
                if s in ids:
                    groups.setdefault(past_of(s, ids[s])[0], []).append((s, ids[s]))
            with st.spinner("Reading today's candles (once per candle)..."):
                for since, part in groups.items():
                    for s, bars in recent_bars(part, since, 30).items():
                        closes30[s] = half_hours([b for b in bars if cs.ist_date(b[0]) == day], now)
        except dhan_data.DhanError as e:
            st.caption(f"No 30-minute candles ({e}): the 80% rule is left out.")
    rows, ai_rows = rule_rows(df.to_dict("records"), profile, cpr_all(df, day), closes30, today)
    if not rows:
        st.info("No stocks.")
        return
    table = pd.DataFrame(rows)
    side = st.segmented_control("Show", ["🟢 Bullish", "🔴 Bearish", "⚪ Range", "All"], default="All",
                                key=f"pre-open-rules-side-{key}") or "All"
    bull = None
    if side != "⚪ Range":  # by timeframe: vp_break (All: the Bullish and Bearish triggers, then the Range stocks)
        c1, c2 = st.columns([3, 2])
        tf = c1.segmented_control("Timeframe", [ALL_TF, *TABS], default=ALL_TF,
                                  format_func=lambda t: TABS.get(t, t), key=f"pre-open-rules-bull-tf-{key}") or ALL_TF
        back = int(c2.number_input("Crossed in the last N candles", 1, 10, 1, key=f"pre-open-rules-bull-n-{key}"))
        parts = []
        for name in (("🟢 Bullish", "🔴 Bearish") if side == "All" else (side,)):
            got = side_rows(df, profile, tf, back, name == "🟢 Bullish")
            if got is None:
                return
            got = with_daily_sma(got, day, name == "🟢 Bullish")
            parts.append(got.assign(Signal=name) if side == "All" else got)
        bull = pd.concat(parts, ignore_index=True)
    f = rule_filters(key)
    if bull is not None:  # the Filters' periods still set View / Agree; their SMA / HA / every filters are off here
        base = table
        table = apply_rule_filters(base, df, {**f, "smas": [], "green": False, "red": False, "every": False}, "All")
        table = table.merge(bull, on="Stock") if not bull.empty else table.iloc[0:0]
        if not table.empty:  # the latest trigger first, then the nearest to its level
            table = table.assign(_a=table["From level %"].abs()).sort_values(["_t", "_a"], ascending=[False, True],
                                                                              kind="stable")
            table = table.drop(columns=["_t", "_a"]).reset_index(drop=True)
        if side == "All":  # then the Range stocks (the Range filter, with the Filters panel)
            rng = apply_rule_filters(base, df, f, "⚪ Range").assign(Signal="⚪ Range")
            table = pd.concat([table, rng], ignore_index=True)
    else:
        table = apply_rule_filters(table, df, f, side)
        table = table.sort_values("Agree", key=abs, ascending=False, kind="stable").reset_index(drop=True)
    table = nse_daily.add_delivery(table, key="Stock")  # NSE's delivery % (the last trading day)
    if f["deliv"] and "Deliv %" in table:
        table = table[table["Deliv %"].fillna(0) >= f["deliv"]].reset_index(drop=True)
    n = len(f["periods"])
    on = [f"SMA {x}" for x in f["smas"]] + ([f"delivery ≥ {f['deliv']}%"] if f["deliv"] else []) + (["strong HA green"] if f["green"] else []) + \
         (["strong HA red"] if f["red"] else [])
    st.caption(f"{len(table)} stock(s)" + (f" · filters: {', '.join(on)}" if on else "")
               + ("" if today else " · the market isn't open: the open only"))
    # The rules in words, closed until opened: the count and the table stay in view.
    rules = st.expander("📖 The rules")
    rules.caption(f"View: on which periods ({', '.join(f['periods'])}) the rules say bullish, bearish or range · "
                  f"Agree: the bullish periods minus the bearish ones (+{n} to −{n}), the strongest first")
    if bull is not None:
        up = side == "🟢 Bullish"
        which = list(TABS) if tf == ALL_TF else [tf]
        rule = (f"the lower volume profile's value area (VAL to VAH, ± the near %) holds a higher profile's VAL, and "
                f"a candle (one of the last {back} finished) closed above the lower profile's VAH or High; or "
                f"({RULE_BIG}) the candle closed above the 3M, 6M or 1Y VAH; or ({RULE_HA[True]}) it is a new strong "
                "green Heikin Ashi candle wholly between the Low and the VAL of one of the timeframe's profiles" if up else
                f"the lower volume profile's value area (VAL to VAH, ± the near %) holds a higher profile's VAH, and "
                f"a candle (one of the last {back} finished) closed below the lower profile's VAL or Low; or "
                f"({RULE_BIG}) the candle closed below the 3M, 6M or 1Y VAL; or ({RULE_HA[False]}) it is a new strong "
                "red Heikin Ashi candle closing below the Daily and Weekly Lows while both Lows are above the Monthly, "
                "3M, 6M and 1Y POCs") \
            if side != "All" else \
            (f"🟢 Bullish: a lower profile at a higher profile's VAL and a close above the lower VAH or High, or a "
             f"close above the 3M / 6M / 1Y VAH, or a new strong green HA candle between a profile's Low and VAL; "
             f"🔴 Bearish: at a higher VAH and a close below the lower VAL or Low, or a close below the 3M / 6M / 1Y "
             f"VAL, or a new strong red HA candle closing below the Daily and Weekly Lows while both are above the "
             f"Monthly / 3M / 6M / 1Y POCs (one of the last {back} candles); "
             "then ⚪ Range: the old Range filter (Agree 0, with the Filters panel)")
        rules.caption(f"{side} ({'every timeframe, a row per trigger' if tf == ALL_TF else TABS[tf]}): {rule} "
                   "(the candle before on the other side). "
                   + " · ".join(f"{TABS[t]}: {BREAK_PERIODS[t][0]} at {' / '.join(BREAK_PERIODS[t][1])}, "
                                f"{BREAK_NEAR_PCT[t]:g}%, HA vs {' / '.join(HA_RULE_PERIODS[t])}" for t in which)
                   + f". Only with the last daily close at or above its daily SMA {DAILY_SMA} (Bullish), at or below it "
                   "(Bearish). Daily profile: the session before the candle's; Weekly: last week's. The latest trigger "
                   "first. The Filters panel's SMA / HA / every-period boxes don't apply to the triggers.")
    if table.empty:
        st.info("No stock passes all the ticked filters." if bull is None else
                f"No stock passes the {TABS.get(tf, 'every timeframe') if tf != ALL_TF else 'any timeframe'} "
                + ("Bullish, Bearish or Range rule now." if side == "All" else f"{side[2:]} rule now."))
        return
    phone = on_phone()
    bull_cols = [c for c in ("Signal", "Timeframe", "Rule", "Lower VP", "At VAL of", "At VAH of", "VAL", "VAH", "Crossed above",
                             "Crossed below", "Level", "From level %", "Close", "Crossed")
                 if bull is not None and c in table]
    table = table[["Stock", *bull_cols, "View", "Agree",
                   *[c for c in ("Deliv", "Deliv %", nse_daily.DELIVERED_TIMES, nse_daily.DELIVERED_PREV, "Company %", *nse_daily.TURNOVERS, "HA", "Gap %", "Open", "Now") if c in table]]]
    shown = table.copy()
    text = [c for c in shown if shown[c].dtype == object]  # All mixes trigger rows and Range rows: blank, not None
    shown[text] = shown[text].fillna("")
    shown["Agree"] = shown["Agree"].map(lambda n: f"{n:+d}")
    big = nse_daily.big_delivered if nse_daily.DELIVERED_TIMES in shown else lambda styler: styler
    st.dataframe(big(chart_links(shown).style).map(lambda v: "color: #16a34a; font-weight: 600" if v.startswith("+") and v != "+0"
                                                  else "color: #dc2626; font-weight: 600" if v.startswith("-") else "",
                                                  subset=["Agree"])
                 .format({c: num_fmt(f) for c, f in {"Open": "{:.2f}", "Now": "{:.2f}", "Gap %": "{:+.2f}", "VAL": "{:.2f}",
                                            "VAH": "{:.2f}", "Level": "{:.2f}", "From level %": "{:+.2f}",
                                            "Close": "{:.2f}"}.items() if c in shown}, na_rep=""),
                 hide_index=True, width="stretch", height=min(700, 40 + 35 * len(shown)),
                 key=f"pre-open-rules-{key}",
                 column_config=STOCK_LINK | nse_daily.COLUMNS | ({"Stock": st.column_config.LinkColumn(
                     "Stock", display_text=r"[?&]symbol=([^&]+)$", pinned=True)} if phone else {}))
    ai_table = pd.DataFrame(ai_rows)
    ai_table = ai_table[ai_table["Stock"].isin(table["Stock"])]
    ai_table = ai_table.reindex(ai_table["Agree"].abs().sort_values(ascending=False).index)
    # With the Close at VPs table's Bullish / Bearish stocks (CAV columns): a stock in both is one row, and the
    # ones in both come first, then the rest of VP RULES (by Agree), then the rest of Close at VPs.
    at = close_at_ai_rows(close_at_table(df, profile, day), profile)
    if not at.empty:
        at = at.rename(columns={c: AT_AI_PREFIX + c for c in at.columns if c != "Stock"})
        both = ai_table["Stock"].isin(at["Stock"])
        ai_table = pd.concat([pd.concat([ai_table[both], ai_table[~both]]).merge(at, on="Stock", how="left"),
                              at[~at["Stock"].isin(ai_table["Stock"])]], ignore_index=True)
    render_ai_brief(ai_table, f"Pre open VP RULES + CLOSE AT VPS ({day}, {'market open' if today else 'open only'})",
                    key=f"pre-open-rules-{key}", system=rules_prompt().replace(
                        "\n\nWrite, readable on a phone:", AT_RULES_FOR_VP + "\n\nWrite, readable on a phone:", 1),
                    label="🤖 AI prediction (volume profile + CPR rules + close at VPs)",
                    button="Predict", auto=True, link=chart_url)  # once as the page opens, then kept until Predict is pressed
    rules.caption("The rules: open inside value → range between VAL and VAH. Open outside value and holding "
               "(acceptance) → trend, to the period's High / Low. Open outside and back inside (rejection) → back "
               "across value, to the far edge; 80% rule (Dalton): two 30-minute candles closed back inside → high "
               "odds of reaching the far edge. Beyond the High / Low: low volume, moves fast. Value area: VAL to VAH "
               "(about 70% of the volume); Weekly and Monthly: the last finished week and month; Quarterly and "
               "Yearly: rolling. From Steidlmayer (Market Profile), Dalton (Mind Over Markets) and Ochoa (Money "
               "Zone, Secrets of a Pivot Boss). Rules-based, not advice.")


CPR_TAB = "CPR"
CPR_LINES = ["Weekly", "Monthly"]  # the CPRs every chart opens with (the CPR box adds Quarterly / Yearly)


@st.cache_data(ttl=12 * 3600, show_spinner=False)
def cpr_of(stock: str, sid: int, day: str) -> dict:
    """{period: CPR row} of a stock for `day` (cpr.read on the saved daily candles before it)."""
    _, past = past_of(stock, sid)
    daily = [b for b in past.get("D", []) if cs.ist_date(b[0]) < day]
    return cpr.read(daily, date.fromisoformat(day))


def cpr_all(df: pd.DataFrame, day: str) -> dict[str, dict]:
    ids = po.stock_ids()
    out = {}
    for s in df["Stock"]:
        if s in ids:
            try:
                out[s] = cpr_of(s, ids[s], day)
            except dhan_data.DhanError:
                out[s] = {}
    return out


def cpr_cell(row: dict, op: float, now) -> tuple[str, str]:
    """(the table's text, the bias) of one stock's CPR for one period."""
    price = now if now is not None and not pd.isna(now) else op
    b = cpr.bias(row, op, price)
    bits = [f"{cpr.where(price, row).capitalize()} CPR", row["Relation"].lower() if row["Relation"] else "",
            row["Size"].lower() if row["Size"] else "", f"virgin {row['Virgin']:.0f}" if row["Virgin"] else ""]
    return f"{BIAS_MARK.get(b, '🟡')} " + " · ".join(x for x in bits if x), b


def show_cpr(df: pd.DataFrame, key: str, day: str) -> None:
    """CPR tab: each stock's Weekly, Monthly, Quarterly and Yearly CPR read by Ochoa's rules."""
    now = datetime.now(dhan_data.IST)
    today = day == now.date().isoformat() and (now.hour, now.minute) >= (9, 15)
    cprs = cpr_all(df, day)
    rows = []
    for _, r in df.iterrows():
        row = {"Stock": r["Stock"], "Open": r["Open"]}
        cur = r.get("_now") if today else None
        if today:
            row["Now"] = cur
        row["Gap %"] = r["Gap %"]
        score = 0
        for period, label in TARGET_PERIODS.items():
            c = (cprs.get(r["Stock"]) or {}).get(period)
            if not c:
                row[label] = ""
                continue
            row[label], b = cpr_cell(c, r["Open"], cur)
            score += {"Bullish": 1, "Bearish": -1}.get(b, 0)
            row[f"{label} width %"] = round(c["Width %"], 2)
        row["Agree"] = score
        rows.append(row)
    table = pd.DataFrame(rows).sort_values("Agree", key=abs, ascending=False).reset_index(drop=True)
    side = st.segmented_control("Show", ["All", "🟢 Bullish", "🔴 Bearish", "Narrow CPR"], default="All",
                                key=f"pre-open-cpr-side-{key}") or "All"
    labels = list(TARGET_PERIODS.values())
    if side == "Narrow CPR":
        table = table[table[labels].apply(lambda c: c.str.contains("narrow")).any(axis=1)]
    elif side != "All":
        table = table[table["Agree"] > 0] if "Bull" in side else table[table["Agree"] < 0]
    st.caption(f"{len(table)} stock(s) · Agree: the periods whose CPR says Bullish minus Bearish (+4 to −4), the "
               "strongest first" + ("" if today else " · the market isn't open: the open only"))
    phone = on_phone()
    cols = ["Stock", "Agree", *labels, "Gap %", "Open", *(["Now"] if today else []),
            *[c for c in table if c.endswith("width %")]]
    shown = table[[c for c in cols if c in table]].copy()
    shown["Agree"] = shown["Agree"].map(lambda n: f"{n:+d}")
    st.dataframe(chart_links(shown).style.map(
                     lambda v: "color: #16a34a; font-weight: 600" if v.startswith("+") and v != "+0"
                     else "color: #dc2626; font-weight: 600" if v.startswith("-") else "", subset=["Agree"])
                 .format({c: num_fmt(f) for c, f in ({"Open": "{:.2f}", "Now": "{:.2f}", "Gap %": "{:+.2f}"} |
                         {c: "{:.2f}" for c in shown if c.endswith("width %")}).items()}, na_rep=""),
                 hide_index=True, width="stretch", height=min(700, 40 + 35 * len(shown)), key=f"pre-open-cpr-{key}",
                 column_config=STOCK_LINK | ({"Stock": st.column_config.LinkColumn(
                     "Stock", display_text=r"[?&]symbol=([^&]+)$", pinned=True)} if phone else {}))
    with st.expander("📖 The rules"):
        st.caption("CPR (Frank Ochoa, Secrets of a Pivot Boss) from the previous week's / month's / calendar quarter's / "
                   "calendar year's high, low and close: Pivot = (H+L+C)/3, BC = (H+L)/2, TC = 2×Pivot − BC. Above / "
                   "below: the price (the last, else the open) above the CPR = bullish, below = bearish, the CPR as "
                   "support / resistance. Higher / lower value, overlapping, inside (a breakout is coming), outside "
                   "(sideways): this CPR against the last one. Narrow / wide: for this stock and period (its lowest / "
                   "highest quarter of past widths): narrow → trending, wide → range. Virgin: last period's CPR never "
                   "traded through, a magnet. Rules-based, not advice.")


PRED_TAB = "PREDICTIONS"
USD_INR = 88  # for showing the cost in rupees, roughly


@st.cache_data(ttl=600, show_spinner=False)
def saved_predictions(folder: str = predictions.FOLDER) -> list[str]:
    """The days with a saved prediction (predictions.py), newest first."""
    try:
        reply = requests.get(fs.DATA_URL.format(folder), headers=fs.github_headers(raw=False), timeout=15)
        if reply.status_code == 404:
            return []
        reply.raise_for_status()
        return sorted((f["name"].removesuffix(".json") for f in reply.json() if f["name"].endswith(".json")),
                      reverse=True)
    except (requests.RequestException, ValueError, TypeError):
        return []


@st.cache_data(ttl=600, show_spinner=False)
def last_failure(folder: str = predictions.FOLDER) -> dict:
    """The newest failed prediction run (predictions.py saves errors/<day>.json), or {}."""
    try:
        reply = requests.get(fs.DATA_URL.format(folder + "/errors"), headers=fs.github_headers(raw=False), timeout=15)
        if reply.status_code == 404:
            return {}
        reply.raise_for_status()
        names = sorted(f["name"] for f in reply.json() if f["name"].endswith(".json"))
        return fs.data_file(f"{folder}/errors/{names[-1]}").json() if names else {}
    except (requests.RequestException, ValueError, TypeError, KeyError):
        return {}


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def saved_prediction(day: str, folder: str = predictions.FOLDER) -> dict:
    try:
        reply = fs.data_file(f"{folder}/{day}.json")
        reply.raise_for_status()
        return reply.json()
    except (requests.RequestException, ValueError):
        return {}


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def follow_bars(sid: int, since: str, stamp: str) -> list:
    """A stock's 15-minute bars from `since` up to now (again when a 15m candle finishes: `stamp`)."""
    return cs.recent_one(sid, since)


def day_close(stock: str, sid: int, day: str) -> float | None:
    """The stock's close on `day` from the saved daily candles (days before today)."""
    for b in past_of(stock, sid)[1].get("D", []):
        if cs.ist_date(b[0]) == day:
            return b[4]
    return None


def show_predictions(key: str) -> None:
    """PREDICTIONS tab: the predictions saved each trading day at 10:20 (predictions.py), each setup checked on the
    candles that came after, a scorecard over all of them, and what they cost."""
    which = st.radio("Prediction", ["10:20 · all rules", "9:20 · opening rules only"], horizontal=True,
                     key=f"pre-open-pred-which-{key}",
                     help="9:20: from where each stock opened (vs value and CPR) before any 30-minute candle closed. "
                          "10:20: with acceptance / rejection and the 80% rule. Both are scored the same way, so you "
                          "can see whether waiting for confirmation pays.")
    folder = predictions.EARLY_FOLDER if which.startswith("9:20") else predictions.FOLDER
    days = saved_predictions(folder)
    failed = last_failure(folder)
    if failed and (not days or failed.get("date", "") > days[0]):
        st.warning(f"The {failed.get('at', '')} prediction of {failed.get('date')} failed: {failed.get('error')}")
    if not days:
        st.info("No saved predictions yet. From the next trading day the morning run predicts at 10:20 by the volume "
                "profile and CPR rules and saves it here (it needs the ANTHROPIC_API_KEY secret on GitHub).")
        return
    ids = po.stock_ids()
    preds = {d: saved_prediction(d, folder) for d in days}
    # Every setup's stock: its 15-minute bars from its first prediction day, fetched once.
    first: dict[str, str] = {}
    for d, pr in preds.items():
        for setup in pr.get("setups", []):
            first[setup["stock"]] = min(first.get(setup["stock"], d), d)
    with st.spinner("Checking the setups on the candles since..."):
        bars = {s: follow_bars(ids[s], d, cs.bucket(15)) for s, d in first.items() if s in ids}
    scored = []
    for d, pr in preds.items():
        for setup in pr.get("setups", []):
            got = predictions.score(setup, d, pr.get("at", "10:20"), bars.get(setup["stock"], []))
            scored.append({"Day": d, **setup, **got})
    table = pd.DataFrame(scored)
    cost = sum(pr.get("cost_usd") or 0 for pr in preds.values())
    hits = int(table["Result"].str.startswith(("✅",)).sum()) if not table.empty else 0
    misses = int(table["Result"].str.startswith(("❌",)).sum()) if not table.empty else 0
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Predictions", len(days), help="Trading days with a saved prediction")
    m2.metric("Setups right", f"{hits} of {hits + misses}" if hits + misses else "–",
              f"{hits / (hits + misses):.0%}" if hits + misses else None, delta_color="off",
              help=f"Target reached before the invalidation level (Range: held the range all day), within "
                   f"{predictions.FOLLOW_DAYS} trading days; still open ones not counted")
    # The rules alone (no AI): stocks with Agree +3 or more (−3 or less) at 10:20: did the day close above (below)?
    rule_ok = rule_n = 0
    for d, pr in preds.items():
        for r in pr.get("rules", []):
            if abs(r.get("Agree") or 0) >= 3 and r.get("Now") and r["Stock"] in ids and d < po.today():
                close = day_close(r["Stock"], ids[r["Stock"]], d)
                if close is not None:
                    rule_n += 1
                    rule_ok += (close - r["Now"]) * r["Agree"] > 0
    m3.metric("Rules alone", f"{rule_ok} of {rule_n}" if rule_n else "–",
              f"{rule_ok / rule_n:.0%}" if rule_n else None, delta_color="off",
              help="Without the AI: stocks whose VP rules agreed +3 or more (−3 or less) at 10:20, and the day "
                   "closed above (below) that price")
    m4.metric("Cost so far", f"₹{cost * USD_INR:.2f}", f"${cost:.4f}", delta_color="off",
              help=f"Anthropic API, from the tokens each prediction used (≈ ₹{USD_INR} a dollar)")
    day = st.selectbox("Prediction of", days, format_func=lambda d: datetime.fromisoformat(d).strftime("%a %d %b %Y"),
                       key=f"pre-open-pred-day-{key}-{folder}")
    pr = preds[day]
    used = pr.get("usage") or {}
    st.caption(f"Made at {pr.get('at')} IST by {pr.get('model')} · {used.get('input', 0):,} tokens in, "
               f"{used.get('output', 0):,} out · ₹{(pr.get('cost_usd') or 0) * USD_INR:.2f}")
    part = table[table["Day"] == day] if not table.empty else table
    if not part.empty:
        shown = part[["stock", "direction", "Result", "When", "Best %", "price", "target", "invalidation", "periods",
                      "rule"]].rename(columns={"stock": "Stock", "direction": "Direction", "price": "Price at "
                      + str(pr.get("at")), "target": "Target", "invalidation": "Invalidation", "periods": "Periods",
                      "rule": "Rule"})
        st.dataframe(chart_links(shown).style.format(precision=2, na_rep="").format({"Best %": "{:+.2f}"}, na_rep=""),
                     hide_index=True, width="stretch", key=f"pre-open-pred-{key}-{folder}-{day}", column_config=STOCK_LINK)
    if pr.get("avoid"):
        st.caption("Avoid: " + ", ".join(pr["avoid"]))
    with st.expander("The prediction as written"):
        st.markdown(pr.get("summary", ""))
    with st.expander(f"The VP RULES table at {pr.get('at')}"):
        st.dataframe(pd.DataFrame(pr.get("rules", [])), hide_index=True, width="stretch")
    with st.expander("📖 The rules"):
        st.caption(f"Each setup followed {predictions.FOLLOW_DAYS} trading days from the prediction time on 15-minute "
                   "candles: ✅ Target: reached before the invalidation level; ❌ Invalidated: the other way; ❔ both "
                   "within one candle; ⏳ still open; ➖ neither. Range: ✅ when price held the range all day. Best %: "
                   "the furthest it went in the predicted direction. Rules alone: the same rules with no AI, for "
                   "comparison. Rules-based, not advice.")


CROSSES_TAB = "VP CROSSES"
CROSS_LEVELS = {"POC": "POC", "VAH": "VAH", "VAL": "VAL", "High": "LV top", "Low": "LV bottom"}
CROSS_MOVES = {"At the open": ("Prev close", "Open"), "Open → now": ("Open", "_now"),
               "Prev close → now": ("Prev close", "_now")}


def level_crosses(row: dict, start: float, end: float, periods: list[str], levels: list[str]) -> dict[str, list[str]]:
    """{period: ["▲POC", "▼VAL", ...]}: the volume profile levels crossed going from `start` to `end`
    (▲ start below the level and end at or above it, ▼ the other way)."""
    out = {}
    for period in periods:
        marks = []
        for name in levels:
            lv = row.get(f"{period} {CROSS_LEVELS[name]}")
            if lv is None or pd.isna(lv):
                continue
            if start < lv <= end:
                marks.append(f"▲{name}")
            elif start > lv >= end:
                marks.append(f"▼{name}")
        if marks:
            out[period] = marks
    return out


def show_crosses(df: pd.DataFrame, profile: dict, key: str) -> None:
    """VP CROSSES tab: the stocks that crossed a Weekly / Monthly / Quarterly / Yearly POC, VAH, VAL, High or Low,
    at the open (prev close to open) or since (to the last price); tap a row for its chart."""
    has_now = "_now" in df and df["_now"].notna().any()
    c1, c2 = st.columns([3, 2])
    move = c1.segmented_control("Crossed", list(CROSS_MOVES) if has_now else ["At the open"], default="At the open",
                                key=f"pre-open-crosses-move-{key}") or "At the open"
    side = c2.segmented_control("Direction", ["All", "▲ Up", "▼ Down"], default="All",
                                key=f"pre-open-crosses-side-{key}") or "All"
    c3, c4 = st.columns(2)
    periods = c3.multiselect("Periods", list(TARGET_PERIODS), default=list(TARGET_PERIODS),
                             format_func=TARGET_PERIODS.get, key=f"pre-open-crosses-periods-{key}")
    levels = c4.multiselect("Levels", list(CROSS_LEVELS), default=list(CROSS_LEVELS),
                            key=f"pre-open-crosses-levels-{key}")
    start_col, end_col = CROSS_MOVES[move]
    rows = []
    for _, r in df.iterrows():
        start, end = r.get(start_col), r.get(end_col)
        if start is None or end is None or pd.isna(start) or pd.isna(end):
            continue
        got = level_crosses(profile.get(r["Stock"]) or {}, start, end, periods, levels)
        if side != "All":
            got = {p: m for p, m in ((p, [x for x in m if x[0] == side[0]]) for p, m in got.items()) if m}
        if not got:
            continue
        row = {"Stock": r["Stock"], "Crossed": sum(len(m) for m in got.values()), "Prev close": r["Prev close"],
               "Open": r["Open"]}
        if has_now:
            row["Now"] = r.get("_now")
        row["Gap %"] = r["Gap %"]
        row |= {TARGET_PERIODS[p]: " ".join(got.get(p, [])) for p in periods}
        rows.append(row)
    if not rows:
        st.info("No stock crossed a chosen level" + (" at the open." if move == "At the open" else " since."))
        return
    table = pd.DataFrame(rows).sort_values(["Crossed", "Gap %"], ascending=[False, False], key=lambda c: c if c.name == "Crossed" else c.abs()).reset_index(drop=True)
    ups = table[[TARGET_PERIODS[p] for p in periods]].apply(lambda c: c.str.count("▲")).sum().sum()
    downs = table[[TARGET_PERIODS[p] for p in periods]].apply(lambda c: c.str.count("▼")).sum().sum()
    st.caption(f"{len(table)} stock(s) · {ups} level(s) crossed up ▲, {downs} down ▼ · the most crosses first")
    marked = [TARGET_PERIODS[p] for p in periods]
    phone = on_phone()
    if phone:
        table = table[["Stock", *marked, "Gap %", *[c for c in ("Open", "Now", "Prev close", "Crossed") if c in table]]]
    picked = st.dataframe(chart_links(table, "2H").style.map(colour, subset=marked)
                          .format({"Prev close": "{:.2f}", "Open": "{:.2f}", "Now": "{:.2f}", "Gap %": "{:+.2f}"},
                                  na_rep=""),
                          hide_index=True, width="stretch", height=min(600, 40 + 35 * len(table)),
                          key=f"pre-open-crosses-{key}", on_select="rerun",
                          column_config=STOCK_LINK | ({"Stock": st.column_config.LinkColumn(
                              "Stock", display_text=r"[?&]symbol=([^&]+)$", pinned=True)} if phone else {}),
                          selection_mode="single-row")
    if picked.selection.rows:
        stock = table.loc[picked.selection.rows[0], "Stock"]
        show_chart(list(table["Stock"]), profile, dict(zip(df["Stock"], df["Open"])), f"crosses-{key}",
                   stock=stock, start_tf="2H")
    else:
        st.caption("Tap a row (the box at its left) to see the stock's chart here.")
    render_ai_brief(table, f"Pre open VP CROSSES {move} (volume profile levels crossed; ▲ up, ▼ down)",
                    key=f"pre-open-crosses-{key}", link=lambda s: chart_url(s, "2H"))
    with st.expander("📖 How to read it"):
        st.caption("▲POC = crossed above the period's POC, ▼ = below; High / Low: the period's high and low (the ends of "
                   "its low volume zones). At the open: from the previous close to the open; Open → now and Prev close "
                   "→ now: to the last price (today only, refresh to update). Weekly and Monthly: the last finished week "
                   "and month; Quarterly (3M) and Yearly (1Y): rolling, up to the last close. The levels as on the VOLUME "
                   "PROFILE tab.")


def show_targets(df: pd.DataFrame, profile: dict, key: str = "saved") -> None:
    """TARGETS tab: per stock, the upper and lower target (UT / LT) of each period: its nearest volume profile
    level above and below the open (nearest_level)."""
    rows = []
    for stock, op in zip(df["Stock"], df["Open"]):
        row = {"Stock": stock, "Open": op}
        for period, label in TARGET_PERIODS.items():
            for side, up in (("UT", True), ("LT", False)):
                got = nearest_level(profile.get(stock) or {}, period, op, up)
                row[f"{label} {side}"] = got[1] if got else float("nan")
        rows.append(row)
    table = pd.DataFrame(rows).sort_values("Stock")
    show_chart(list(table["Stock"]), profile, dict(zip(df["Stock"], df["Open"])), key)
    st.dataframe(chart_links(table).style.format(precision=2, na_rep=""), hide_index=True, width="stretch",
                 height=min(700, 40 + 35 * len(table)), key=f"pre-open-targets-{key}",
                 column_config=STOCK_LINK | {c: st.column_config.NumberColumn(
                     c, help=f"{'Upper' if c.endswith('UT') else 'Lower'} target: the nearest {c.split()[0]} POC, "
                             f"VAH or VAL {'above' if c.endswith('UT') else 'below'} the open (past them the "
                             f"{c.split()[0].lower()} {'high' if c.endswith('UT') else 'low'})")
                     for c in table.columns[2:]})
    with st.expander("📖 How to read it"):
        st.caption("UT / LT: the nearest volume profile POC, VAH or VAL above / below the open; past all three the "
                   "period's high / low (the end of its low volume zone); blank when the open is past that too, or "
                   "the period has too little history. Weekly and Monthly: the last finished week and month; Quarterly "
                   "(3M) and Yearly (1Y): rolling, up to the last close. The levels as on the VOLUME PROFILE tab.")


def with_vp(frame: pd.DataFrame, tf: str, profile: dict) -> pd.DataFrame:
    """The frame with, for each of the tab's VP_PERIODS periods, the nearest POC / VAH / VAL above the open
    ("▲ Monthly": "VAH 1250.00", "▲ Monthly %": how far up) and below it ("▼ Monthly", "▼ Monthly %"); past
    the VAH (VAL) the period's high (low), the end of its low volume zone; past that "above high" ("below
    low"). `profile`: symbol -> its levels."""
    names = {"POC": "POC", "VAH": "VAH", "VAL": "VAL", "LV top": "High", "LV bottom": "Low"}

    def near(stock, op, up, period):
        got = nearest_level(profile.get(stock) or {}, period, op, up)
        if got is None:
            return "", float("nan")  # no levels for the period (too little history)
        name, value = got
        if pd.isna(value):
            return name, float("nan")
        return f"{name} {value:.2f}", round(abs(value / op - 1) * 100, 2)

    if not profile:
        return frame
    frame = frame.copy()
    for period in VP_PERIODS[tf]:
        for mark, up in (("▲", True), ("▼", False)):
            found = [near(s, o, up, period) for s, o in zip(frame["Stock"], frame["Open"])]
            frame[f"{mark} {period}"] = [f for f, _ in found]
            frame[f"{mark} {period} %"] = [d for _, d in found]
    return frame


TRENDS = (("Bullish", "🟢 Bullish", "SMA 20 above SMA 50"), ("Bearish", "🔴 Bearish", "SMA 20 below SMA 50"))
# Each tab checks its own timeframe's first candle of the day: Bullish stocks that opened at the candle's low,
# Bearish ones at its high, and whether the candle closed past the levels crossed. Built from Dhan's 15-minute
# bars: (the candle's close time, its number of 15-minute bars from 9:15).
FRAMES = {"15m": ("9:30", 1), "2H": ("11:15", 8), "4H": ("13:15", 16), "D": ("15:30", 25)}
CHECKS = {"Bullish": "Open = Low", "Bearish": "Open = High"}
MATCH_PCT = 0.1  # open = low / high: the low (high) within this % of the open


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def day_bars(stocks: tuple[tuple[str, int], ...], day: str, done: int) -> tuple[dict[str, list], list[str]]:
    """{symbol: its 15-minute bars of `day` from 9:15} (Dhan), and the stocks Dhan gave none for. `done`: the
    bars finished so far, so today's are fetched again as each one finishes."""
    out, missing = {}, []
    for symbol, sid in stocks:
        try:
            data = dhan_data.post("/charts/intraday", {
                "securityId": str(sid), "exchangeSegment": "NSE_EQ", "instrument": "EQUITY",
                "interval": "15", "oi": False, "fromDate": f"{day} 09:15:00", "toDate": f"{day} 15:30:00"})
            bars = [b for b in dhan_data._bars(data)
                    if datetime.fromtimestamp(b[0], dhan_data.IST).date().isoformat() == day]
        except dhan_data.DhanError:
            bars = []
        if bars:
            out[symbol] = bars
        else:
            missing.append(symbol)
        time.sleep(0.25)  # Dhan's data API: a few requests a second
    return out, missing


@st.cache_data(ttl=60, show_spinner=False)
def last_prices(stocks: tuple[tuple[str, int], ...]) -> dict[str, float]:
    """{symbol: last price} from one Dhan quote request ({} if Dhan fails)."""
    try:
        data = dhan_data.post("/marketfeed/quote", {"NSE_EQ": [sid for _, sid in stocks]})
    except dhan_data.DhanError:
        return {}
    quotes = (data.get("data") or {}).get("NSE_EQ") or {}
    return {symbol: float(quotes[str(sid)]["last_price"]) for symbol, sid in stocks
            if (quotes.get(str(sid)) or {}).get("last_price")}


def add_checks(df: pd.DataFrame, day: str) -> str:
    """Adds the prices the checks use: each stock's 15-minute bars of `day` ("_bars") and, on today's results,
    the last price ("_now"). Returns a note for the page."""
    now = datetime.now(dhan_data.IST)
    today = day == now.date().isoformat()
    ids = po.stock_ids()
    stocks = tuple(sorted((s, ids[s]) for s in df["Stock"] if s in ids))
    if today and (now.hour, now.minute) >= (9, 15):
        df["_now"] = df["Stock"].map(last_prices(stocks))
    if today and (now.hour, now.minute) < (9, 30):
        df["_bars"] = None
        return "Open = Low / High and Held: the first candle (9:15 to 9:30 on 15m) isn't finished; refresh after 9:30."
    done = (now.hour * 60 + now.minute - 9 * 60 - 15) // 15 if today else 99
    with st.spinner("Checking the day's candles..."):
        bars, missing = day_bars(stocks, day, done)
    df["_bars"] = df["Stock"].map(bars)
    df["_day_done"] = not today or (now.hour, now.minute) >= (15, 30)
    return f"No candles for {len(missing)}: {', '.join(missing)} (?)." if missing else ""


def first_candle(bars, tf: str, day_done: bool) -> tuple | None:
    """(open, high, low, close, finished) of the first `tf` candle of the day from its 15-minute bars."""
    if not isinstance(bars, list) or not bars:
        return None
    n = FRAMES[tf][1]
    part = bars[:n]
    finished = len(bars) >= n or (tf == "D" and day_done)
    return part[0][1], max(b[2] for b in part), min(b[3] for b in part), part[-1][4], finished


def holding(price, levels: list, op: float) -> str:
    """✅ if `price` is still past every level the open crossed (above a ▲ one, below a ▼ one) and, when all
    the crosses are one way, on that side of the open; ❌ if not; "?" without a price."""
    if price is None or pd.isna(price):
        return "?"
    ok = all(price > level if mark == "▲" else price < level for mark, level in levels)
    marks = {mark for mark, _ in levels}
    if marks == {"▲"}:
        ok = ok and price >= op
    elif marks == {"▼"}:
        ok = ok and price <= op
    return "✅" if ok else "❌"


def with_checks(frame: pd.DataFrame, tf: str, level_tfs: list[str]) -> pd.DataFrame:
    """The frame with, on the first `tf` candle of the day: "Open = Low" / "Open = High" (✅, "✅ so far" while
    the candle runs, "" or "?"), "Held <close time>" (the candle closed past the levels crossed on
    `level_tfs`; ⏳ till then), and "Holding now" (the last price still is). The levels are in results since
    1 Dec 2026."""
    frame = frame.copy()
    if "_bars" not in frame:
        return frame
    close_at = FRAMES[tf][0]
    day_done = bool(frame["_day_done"].iloc[0]) if "_day_done" in frame and len(frame) else True
    candles = [first_candle(b, tf, day_done) for b in frame["_bars"]]
    same = lambda a, b: abs(a - b) <= a * MATCH_PCT / 100 + 0.005  # within MATCH_PCT % of the open

    def check(c, i):  # i: 2 the low, 1 the high
        if c is None:
            return "⏳" if frame["_bars"].isna().all() else "?"
        return ("✅" if c[4] else "✅ so far") if same(c[0], c[i]) else ""
    frame["Open = Low"] = [check(c, 2) for c in candles]
    frame["Open = High"] = [check(c, 1) for c in candles]
    columns = [f"Levels {t}" for t in level_tfs if f"Levels {t}" in frame]
    if columns:
        levels = frame[columns].apply(lambda r: [x for c in columns if isinstance(r[c], list) for x in r[c]], axis=1)
        frame[f"Held {close_at}"] = [("⏳" if c is None or not c[4] else holding(c[3], l, o))
                                     for c, l, o in zip(candles, levels, frame["Open"])]
        if "_now" in frame:
            frame["Holding now"] = [holding(p, l, o) for p, l, o in zip(frame["_now"], levels, frame["Open"])]
    return frame


def direction(*crossed: str) -> str:
    """"up" if the open's crosses ("SMA ▲5 ▲14 · RSI ▲60") are mostly up, "down" if mostly down, else "mixed"."""
    text = " ".join(crossed)
    up, down = text.count("▲"), text.count("▼")
    return "up" if up > down else "down" if down > up else "mixed"


WANTED = {"Bullish": "up", "Bearish": "down"}  # the trend and the cross that agree with it


def split_by_trend(frame: pd.DataFrame, tf: str, name: str, draw, only_checked: bool = False,
                   candle: str = "") -> None:
    """The stocks under a Bullish and a Bearish heading by the `tf` SMA 20 vs SMA 50 (at the open), each
    drawn with draw(part, suffix), Bullish with its "Open = Low" check, Bearish "Open = High" (only the ✅
    ones with `only_checked`); `candle` names the checked candle. With a "_dir" column (direction()) only the
    stocks whose open crossed the trend's way: the others (a cross down in an uptrend, as TITAN on 1 Dec 2026)
    go under "Against the trend". Results saved before the trend was kept show in one table."""
    column = f"Trend {tf}"
    if column not in frame or not frame[column].isin([t for t, _, _ in TRENDS]).any():
        draw(frame.drop(columns=list(CHECKS.values()), errors="ignore"), "all")
        return
    agrees = (frame["_dir"] == frame[column].map(WANTED)) if "_dir" in frame else frame[column].isin(WANTED)
    for value, label, note in TRENDS:
        part = frame[(frame[column] == value) & agrees]
        if "_dir" in frame:
            note += f", open crossed {WANTED[value]}"
        check = CHECKS[value]
        if check in part:
            # Bullish: open = low first (Bearish: open = high), the rest after in their order; only those
            # with the toggle on. The other trend's check is left out.
            part = part.drop(columns=[c for c in CHECKS.values() if c != check])
            ticked = part[check].astype(str).str.startswith("✅")
            part = part.loc[ticked.sort_values(ascending=False, kind="stable").index]
            if only_checked:
                part = part[part[check].astype(str).str.startswith("✅")]
            note += f" · {int(ticked.sum())} with {check.lower()} on {candle}"
        if tf == "15m":
            note = note.replace("SMA 20 above SMA 50", "SMA 20 ≥ SMA 50 ≥ SMA 200").replace(
                "SMA 20 below SMA 50", "SMA 20 ≤ SMA 50 ≤ SMA 200")
        st.markdown(f"**{label}** · {len(part)} stock(s) · {name} {note}")
        if part.empty:
            st.info("None.")
        else:
            draw(part, value.lower())
    against = frame[frame[column].isin(WANTED) & ~agrees]
    if not against.empty:
        st.markdown(f"**↔️ Against the trend** · {len(against)} stock(s) · the open crossed against the {name} trend "
                    "(a pullback, or the start of a turn) or both ways")
        against = against.assign(Trend=[f"{'Up' if t == 'Bullish' else 'Down'} trend, crossed {d}"
                                        for t, d in zip(against[column], against["_dir"])])
        draw(against.drop(columns=list(CHECKS.values()), errors="ignore"), "against")
    rest = frame[~frame[column].isin([t for t, _, _ in TRENDS])]
    if not rest.empty:
        st.markdown(f"**No trend** · {len(rest)} stock(s) · " + ("SMAs 20 / 50 / 200 not in order, or not enough "
                    "15m history" if tf == "15m" else f"not enough {name} history for the SMA 50"))
        draw(rest.drop(columns=list(CHECKS.values()), errors="ignore"), "none")


def show(rows: list[dict], heading: str, key: str = "saved", stamp: str = "", day: str | None = None) -> None:
    """The results of `day` (today if None); `stamp` (when the stocks were fetched) goes again at the top of
    each tab, above its tables."""
    df = pd.DataFrame(rows)
    st.write(heading)
    if df.empty:
        st.info("No stock had an open price.")
        return
    try:  # the volume profile levels (the VOLUME PROFILE tab's file), for the nearest levels in each tab
        profile = profile_rows()
    except (OSError, ValueError, KeyError):
        profile = {}
    if SHOW_SMA_TABS:
        check_note = add_checks(df, day or po.today())
        if check_note:
            st.caption(check_note)
    else:  # only the last price (VP CROSSES' "now"), on today's results
        now = datetime.now(dhan_data.IST)
        if (day or po.today()) == now.date().isoformat() and (now.hour, now.minute) >= (9, 15):
            ids = po.stock_ids()
            df["_now"] = df["Stock"].map(last_prices(tuple(sorted((s, ids[s]) for s in df["Stock"] if s in ids))))
    for tf in TABS:
        df[f"On {tf}"] = df.apply(lambda r: crosses(r, tf), axis=1)
    df["On"] = sum((df[f"On {tf}"] != "").astype(int) for tf in TABS)
    rsi_only = no_sma5 = only_checked = False
    if SHOW_SMA_TABS:
        f1, f2 = st.columns(2)
        rsi_only = f1.toggle("Only stocks with an RSI cross", key=f"pre-open-rsi-only-{key}")
        no_sma5 = f2.toggle("Hide SMA 5-only crosses", key=f"pre-open-no-sma5-{key}")
        only_checked = st.toggle(f"Only Bullish with open = low and Bearish with open = high (each tab's first candle, "
                             f"within {MATCH_PCT:g}%)",
                             key=f"pre-open-checked-{key}")

    def keep(frame: pd.DataFrame, tf: str) -> pd.Series:
        on = frame[f"On {tf}"]
        mask = on != ""
        if rsi_only:
            mask &= on.str.contains("RSI")
        if no_sma5:
            mask &= on.str.strip() != "SMA ▲5"
            mask &= on.str.strip() != "SMA ▼5"
        return mask

    common = df[sum(keep(df, tf).astype(int) for tf in TABS) >= 2].sort_values(["On", "Gap %"], ascending=False)
    extra = [RULES_TAB, RSI_ZONE_TAB, CPR_TAB, SETUP_TAB, HA_TAB, VOLUME_PROFILE_TAB, TARGETS_TAB, *(POC_TABS if SHOW_POC_TABS else [])]
    sma_tabs = ([f"{name} ({int(keep(df, tf).sum())})" for tf, name in TABS.items()] + [f"Common ({len(common)})"]
                if SHOW_SMA_TABS else [])
    tabs = lazy_tabs.tabs(sma_tabs + extra, key="sub" if key == "saved" else f"sub-{key}")  # only the open one runs
    named = dict(zip(extra, tabs[len(sma_tabs):]))
    with named[RSI_ZONE_TAB]:
        if named[RSI_ZONE_TAB].open:
            if stamp:
                st.caption(stamp)
            show_rsi_zone(df, key)
    with named[RULES_TAB]:  # VP RULES, with VP CROSSES and PREDICTIONS inside it
        if named[RULES_TAB].open:
            rules_tab, at_tab, crosses_tab, pred_tab = lazy_tabs.tabs(["Rules", "Close at VPs", "Crosses", "Predictions"], key="vp" if key == "saved" else f"vp-{key}")
            with rules_tab:
                if rules_tab.open:
                    if stamp:
                        st.caption(stamp)
                    if profile:
                        show_vp_rules(df, profile, key, day or po.today())
                    else:
                        st.info("Could not load the volume profile levels.")
            with at_tab:
                if at_tab.open:
                    if stamp:
                        st.caption(stamp)
                    if profile:
                        show_close_at_vps(df, profile, key, day or po.today())
                    else:
                        st.info("Could not load the volume profile levels.")
            with crosses_tab:
                if crosses_tab.open:
                    if stamp:
                        st.caption(stamp)
                    if profile:
                        show_crosses(df, profile, key)
                    else:
                        st.info("Could not load the volume profile levels.")
            with pred_tab:
                if pred_tab.open:
                    show_predictions(key)
    with named[CPR_TAB]:
        if named[CPR_TAB].open:
            if stamp:
                st.caption(stamp)
            show_cpr(df, key, day or po.today())
    with named[SETUP_TAB]:
        if named[SETUP_TAB].open:
            if stamp:
                st.caption(stamp)
            if profile:
                show_poc_setups(df, profile, key)
            else:
                st.info("Could not load the volume profile levels.")
    with named[HA_TAB]:
        if named[HA_TAB].open:
            if stamp:
                st.caption(stamp)
            show_ha_levels(df, profile, key)
    for tab, (tf, name) in zip(tabs[:len(sma_tabs)], TABS.items()):
        with tab:
            if tab.open:
                if stamp:
                    st.caption(stamp)
                hits = df[keep(df, tf)].copy()
                if hits.empty:
                    st.info(f"No stock's open crossed a {name} SMA or the {name} RSI 60/40.")
                    continue
                # Most confirmation first: an RSI cross, then the most SMA crosses, then the gap.
                hits["r"] = hits[f"On {tf}"].str.contains("RSI").astype(int)
                hits["n"] = hits[f"SMA cross {tf}"].str.count(r"[▲▼]")
                hits = with_vp(with_checks(hits, tf, [tf]), tf, profile)
                hits["_dir"] = hits[f"On {tf}"].map(direction)
                hits = hits.sort_values(["r", "n", "Gap %"], ascending=False).rename(
                    columns={f"SMA cross {tf}": "SMA cross", f"RSI {tf}": "RSI"} |
                            {f"{tf} SMA{n}": f"SMA{n}" for n in po.smas(tf)})
                sma_cols = [f"SMA{n}" for n in po.smas(tf)]
                split_by_trend(hits, tf, name, lambda part, s: table(
                    part, ["Stock", "SMA cross", "RSI", "Prev close", "Open", "Gap %"] + sma_cols,
                    ["SMA cross", "RSI"] + sma_cols, f"pre-open-{key}-{tf}-{s}"), only_checked,
                    f"the first {name} candle (9:15 to {FRAMES[tf][0]})")
                with st.expander("📖 How to read it"):
                    st.caption(f"{name} candles: ▲20 = the open crossed above the {name} SMA 20 (the last {name} close was "
                               f"below it), ▼ = below. RSI: the last {name} candle's RSI (14) → the RSI at the open; ▲60 = "
                               f"crossed above 60, ▼40 = below 40. Open = Low / High and Held {FRAMES[tf][0]}: the day's first {name} "
                               f"candle (9:15 to {FRAMES[tf][0]}) opened at its low / high, and closed past every level the "
                               "open crossed (above a ▲ SMA / the RSI-60 price, below a ▼ one) and on that side of the open; "
                               "Holding now: the last price still is (refresh to update). "
                               f"▲ / ▼ {' and '.join(VP_PERIODS[tf])}: the nearest {' / '.join(VP_PERIODS[tf])} volume profile POC, VAH or VAL above / "
                               "below the open, and how far in %." + (" Daily SMAs use the daily closes, 2H / 4H "
                               "their own candles." if tf == "D" else ""))
    for tab, above in zip([named[t] for t in POC_TABS if t in named], POC_TABS.values()):
        with tab:
            if tab.open:
                if profile:
                    show_poc_side(df, profile, above, key)
                else:
                    st.info("Could not load the volume profile levels.")
    with named[TARGETS_TAB]:
        if named[TARGETS_TAB].open:
            if profile:
                show_targets(df, profile, key)
            else:
                st.info("Could not load the volume profile levels.")
    with named[VOLUME_PROFILE_TAB]:
        if named[VOLUME_PROFILE_TAB].open:
            # The Technical Triggers page's VOLUME PROFILE table, for the Options stocks (the Option chain's: daily ATR > 100).
            show_volume_profile([], symbols=list(po.stock_ids()), key=f"pre-open-vp-{key}",
                                link=lambda s: f"{OPTIONS_SNAPSHOT}&symbol={quote(s, safe='')}", nearest=True)
    if SHOW_SMA_TABS:
        with tabs[len(TABS)]:  # Common
            if tabs[len(TABS)].open:
                if stamp:
                    st.caption(stamp)
                if common.empty:
                    st.info("No stock's open crossed on two or more timeframes.")
                else:
                    common = with_checks(common, "15m", list(TABS))
                    common["_dir"] = [direction(*row) for row in common[[f"On {tf}" for tf in TABS]].itertuples(index=False)]
                    common = common.assign(On=common["On"].map(lambda n: f"{n} of {len(TABS)}")).rename(
                        columns={f"On {tf}": name for tf, name in TABS.items()})
                    split_by_trend(common, "D", "Daily", lambda part, s: table(
                        part, ["Stock", "On", *TABS.values(), "Open", "Gap %"], list(TABS.values()),
                        f"pre-open-{key}-common-{s}"), only_checked, "the first 15m candle (9:15 to 9:30)")
                    st.caption("Stocks whose open crossed an SMA or the RSI 60/40 on two or more timeframes, the most first; "
                               "Bullish / Bearish by the Daily SMA 20 vs SMA 50. "
                               "Big gaps crossing many levels at once can be news-driven: check before trading.")
    with st.expander(f"All {len(df)} stocks"):
        st.dataframe(chart_links(df.drop(columns=[c for c in df.columns if c.startswith(("On", "Levels", "_"))])
                                 .sort_values("Gap %", ascending=False))
                     .style.map(colour).format(precision=2), hide_index=True, width="stretch", column_config=STOCK_LINK)


def run_here() -> None:
    """The old manual way: load the history (about 3 minutes), then get the open prices."""
    ids = po.stock_ids()
    cache = load_cache()
    # History loaded for a longer list: its part; loaded before the 15m tab had 1500 candles (1 Dec 2026): again.
    closes = {s: c for s, c in cache.get("closes", {}).items() if s in ids and len((c.get("rsi") or {}).get("15m") or []) > 1000}
    c1, c2, c3 = st.columns([1, 1, 2])
    if c1.button("1. Load daily history", disabled=bool(closes), width="stretch"):
        bar = st.progress(0.0, text="Loading 2H / 4H / Daily candles, then the daily history...")
        try:
            closes, failed = po.load_history(ids, progress=lambda i, s: bar.progress(
                (i + 1) / len(ids), text=f"Loading daily history... {s} ({i + 1}/{len(ids)})"), warn=st.warning)
            with open(CACHE, "w", encoding="utf-8") as f:
                json.dump({"date": po.today(), "at": datetime.now(dhan_data.IST).strftime("%H:%M:%S"), "closes": closes}, f)
            cache = load_cache()
            if failed:
                st.warning(f"No history for {len(failed)}: {', '.join(failed)}")
        except dhan_data.DhanError as e:
            st.error(str(e))
        bar.empty()
    get_open = c2.button("2. Get open prices", type="primary", disabled=not closes, width="stretch")
    loaded_at = f" at **{cache['at']}**" if cache.get("at") else ""
    c3.write(f"History: **{len(closes)} / {len(ids)}** stocks loaded{loaded_at} for {po.today()}" if closes
             else "History: not loaded yet (about 3 minutes).")
    if get_open:
        try:
            st.session_state["pre_open"] = {"at": datetime.now(dhan_data.IST).strftime("%H:%M:%S"),
                                            "opens": po.open_prices(ids)}
        except dhan_data.DhanError as e:
            st.error(str(e))
    snap = st.session_state.get("pre_open")
    if snap and closes:
        if not snap["opens"]:
            st.warning("No open price from today yet: before 9:08 (or on a holiday) that's expected.")
        else:
            show(po.rows_of(closes, snap["opens"]), f"Stocks fetched here: open prices at **{snap['at']}**"
                 f"{' · daily history at **' + cache['at'] + '**' if cache.get('at') else ''}.", key="here",
                 stamp=f"🕒 Fetched at {snap['at']} IST")


# ---------------------------------------------------------------------------
# NIFTY predictor tab (nifty_predictor.py: saved every morning by about 9:10)
# ---------------------------------------------------------------------------

@st.cache_data(ttl=300, show_spinner=False)
def predictor_days(folder: str) -> list[str]:
    """The days with a saved index prediction, newest first."""
    try:
        reply = requests.get(fs.DATA_URL.format(folder), headers=fs.github_headers(raw=False), timeout=15)
        if reply.status_code == 404:
            return []
        reply.raise_for_status()
        return sorted((f["name"].removesuffix(".json") for f in reply.json() if f["name"].endswith(".json")),
                      reverse=True)
    except (requests.RequestException, ValueError, TypeError):
        return []


@st.cache_data(ttl=120, show_spinner=False)
def predictor_file(folder: str, day: str) -> dict:
    try:
        reply = fs.data_file(f"{folder}/{day}.json")
        reply.raise_for_status()
        return reply.json()
    except (requests.RequestException, ValueError):
        return {}


@st.cache_data(ttl=300, show_spinner=False)
def index_days(index: str, stamp: str) -> dict[str, tuple]:
    """{day: (open, high, low, close)} of the index over the last 60 days, today's from its 15-minute bars so far
    (again every 5 minutes: `stamp`)."""
    import nifty_predictor as npd
    u = dhan_data.INDICES[index]
    out = {}
    try:
        for b in dhan_data.daily_candles(u["id"], days=60, instrument="INDEX", segment="IDX_I"):
            out[npd.ist_date(b[0]).isoformat()] = tuple(b[1:5])
        bars = dhan_data.underlying_candles(u, 15, days=1)
    except dhan_data.DhanError:
        return out
    today = datetime.now(dhan_data.IST).date().isoformat()
    bars = [b for b in bars if npd.ist_date(b[0]).isoformat() == today]
    if bars:
        out[today] = (bars[0][1], max(b[2] for b in bars), min(b[3] for b in bars), bars[-1][4])
    return out


def predictor_check(p: dict, ohlc: tuple | None) -> dict:
    """How the prediction did against the day's (open, high, low, close)."""
    if not ohlc:
        return {}
    o, h, l, c = ohlc
    lo, hi = p["range"]
    moved = c - o
    trend = abs(moved) >= 0.5 * (h - l)  # as in the backtest: the open-to-close move is half the day's range or more
    actual_bias = "Bullish" if c > o * 1.001 else "Bearish" if c < o * 0.999 else "Flat"  # from the open, as predicted
    return {"o": o, "h": h, "l": l, "c": c, "inside": l >= lo and h <= hi, "high in": h <= hi, "low in": l >= lo,
            "type": "Trending" if trend else "Range", "bias": actual_bias,
            "up hit": [t["level"] for t in p["up"] if h >= t["level"]],
            "down hit": [t["level"] for t in p["down"] if l <= t["level"]]}


def predictor_backtest() -> dict:
    """{index: its backtest scores} (index_predictor_backtest.json, from backtest_index_predictor.py)."""
    try:
        with open(os.path.join(po.HERE, "index_predictor_backtest.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def show_prediction(p: dict, ohlc: tuple | None) -> None:
    index = p.get("index", "NIFTY")
    bt = predictor_backtest().get(index, {})
    arrow = {"Bullish": "🟢", "Bearish": "🔴"}.get(p["bias"], "⚪")
    kind = {"Trending": "📈 Trending", "Range": "↔️ Range", "Either": "❔ Either way"}[p["day type"]]
    st.caption(f"{datetime.fromisoformat(p['date']):%a %d %b} · worked out at {p['at']} IST · weights {p['weights']} · "
               f"heavyweights read: {p['covered %']:.0f}% of the index")
    a, b, c, d = st.columns(4)
    a.metric("Open (from the heavyweights at 9:08)", f"{p['open']:,.0f}", f"{p['gap %']:+.2f}%")
    b.metric("Bias (no proven edge)", f"{arrow} {p['bias']}", f"score {p['score']:+.2f}"
             + (f" · backtest right {bt['bias right']}%" if bt else ""), delta_color="off")
    c.metric("Day type (no proven edge)", kind + (f" {p['direction'].lower()}" if p["direction"] else ""),
             f"{p['trend points']:+.0f} trend points (3+ trending, 1 or less range)", delta_color="off")
    d.metric("Likely range (whole day inside)", f"{p['range'][0]:,.0f} – {p['range'][1]:,.0f}",
             f"{p['range'][1] - p['range'][0]:,.0f} pts" + (f" · held on {bt['range held']}% of days" if bt else ""),
             delta_color="off")
    if p.get("typical"):
        st.markdown(f"**Typical day:** high ≈ **{p['typical'][1]:,.0f}**, low ≈ **{p['typical'][0]:,.0f}** (the middle "
                    "of the last 60 sessions' moves from the open: each is reached on about half the days)")
    check = predictor_check(p, ohlc)
    if check:
        today = p["date"] == datetime.now(dhan_data.IST).date().isoformat()
        st.markdown(f"**{'So far today' if today else 'What happened'}:** open {check['o']:,.0f}, high {check['h']:,.0f}, "
                    f"low {check['l']:,.0f}, {'now' if today else 'close'} {check['c']:,.0f} "
                    f"({(check['c'] / p['prev_close'] - 1) * 100:+.2f}%) · range "
                    f"{'✅ held' if check['inside'] else '❌ broken ' + ('up' if not check['high in'] else 'down') if check['high in'] != check['low in'] else '❌ broken both ways'}"
                    f" · {'looks ' if today else ''}{check['type'].lower()} day"
                    f" ({'✅' if check['type'] == p['day type'] else '➖' if p['day type'] == 'Either' else '❌'})")
    up, down = st.columns(2)
    for col, name, rows, hit in ((up, "⬆️ Upper targets", p["up"], (check or {}).get("up hit", [])),
                                 (down, "⬇️ Lower targets", p["down"], (check or {}).get("down hit", []))):
        with col:
            st.markdown(f"**{name}**")
            if rows:
                st.dataframe(pd.DataFrame([{"Target": f"T{i + 1}", "Level": f"{t['level']:,.0f}",
                                            "Points": f"{t['level'] - p['open']:+,.0f}", "From": t["why"],
                                            **({"Backtest hit %": (bt.get("targets hit") or {}).get(
                                                f"{'up' if rows is p['up'] else 'down'} T{i + 1}")} if bt else {}),
                                            **({"Hit": "✅" if t["level"] in hit else ""} if check else {})}
                                           for i, t in enumerate(rows)]), hide_index=True, width="stretch")
            else:
                st.caption("No level within reach: the range edge is the target.")
    st.markdown("**Why**")
    st.markdown("\n".join(f"- **{part}:** {text}" for part, text in p["reasons"])
                + f"\n- **Day type:** {'; '.join(p['day type why']) or 'no strong signs either way'}.")
    if bt:
        with st.expander(f"Backtest: {bt['days']} sessions, {datetime.fromisoformat(bt['from']):%d %b} – "
                         f"{datetime.fromisoformat(bt['to']):%d %b %Y}"):
            st.markdown(
                f"- **Open estimate:** off by {bt['open error']:,} pts on a typical day ✅\n"
                f"- **Likely range:** the whole day stayed inside on {bt['range held']}% of days ✅ (self-adjusting, aims at 70%)\n"
                f"- **Typical high / low:** reached on {bt['typical high reached']}% / {bt['typical low reached']}% of days\n"
                f"- **Targets:** T1 hit on about {bt['targets hit']['up T1']}% of days, T2 {bt['targets hit']['up T2']}%, "
                f"T3 {bt['targets hit']['up T3']}% (up side; the down side is about the same)\n"
                f"- **Bias:** right on {bt['bias right']}% of the {bt['bias called']} days it called ❌ a coin toss\n"
                f"- **Day type:** predicted trending days trended {bt['trending right']}%, predicted range days stayed a "
                f"range {bt['range right']}% (all days: {bt['trending days']}% trended) ❌ no better than chance\n\n"
                "Options OI couldn't be tested (no history of the option chain). Use the range and targets for levels; "
                "the bias and day type are context, not signals.")
    with st.expander("The score's parts (−1 bearish … +1 bullish)"):
        st.dataframe(pd.DataFrame([{"Part": k, "Score": v} for k, v in p["parts"].items()]), hide_index=True)
        import nifty_predictor as npd
        st.caption("Weights: " + ", ".join(f"{k} {v:+.0%}" for k, v in npd.PART_WEIGHTS.items() if v)
                   + f". Above +{npd.BIAS_CUT} bullish, below −{npd.BIAS_CUT} bearish. Bias is for the move from the open.")
    with st.expander(f"Heavyweights ({len(p['heavyweights'])} stocks)"):
        hw = pd.DataFrame(p["heavyweights"])
        st.dataframe(hw, hide_index=True, width="stretch", column_config={
            "Weight %": st.column_config.NumberColumn(format="%.1f"), "Open": st.column_config.NumberColumn(format="%.2f")})
        st.caption("VP position: the open against the stock's Weekly and Monthly value areas. Room up / down: % to its "
                   "next Weekly or Monthly volume profile level; their weighted average gives the heavyweights' levels.")
    with st.expander("Levels used"):
        import nifty_predictor as npd
        y, oi = p.get("yesterday") or {}, p.get("oi") or {}
        st.markdown(
            f"- **Yesterday's session:** high {y.get('High', 0):,.0f}, low {y.get('Low', 0):,.0f}, VAH {y.get('VAH', 0):,.0f}, "
            f"POC {y.get('POC', 0):,.0f}, VAL {y.get('VAL', 0):,.0f}\n"
            f"- **CPR:** {p['cpr']['Bottom']:,.0f} – {p['cpr']['Top']:,.0f} (width {p['cpr']['Width %']:.2f}%)\n"
            f"- **Daily SMA:** " + ", ".join(f"{n}: {v:,.0f}" for n, v in p["daily sma"].items()) + "\n"
            f"- **15m SMA:** " + ", ".join(f"{n}: {v:,.0f}" for n, v in p["m15 sma"].items()) + "\n"
            + (f"- **Options ({oi['expiry']}):** PCR {oi['pcr']:.2f}, call wall {oi['call_wall']:,.0f} "
               f"({oi['call_wall_oi']:,.0f} OI), put wall {oi['put_wall']:,.0f} ({oi['put_wall_oi']:,.0f} OI)\n" if oi.get("pcr") else "")
            + f"- **Expected move:** India VIX ±{(p.get('expected move') or 0):,.0f} pts, 14-day ATR {p['atr']:,.0f} pts"
            + (f" → {p['base']:,.0f} pts; the range is {p['k']:.2f} × that (self-adjusting: on about 70% of the last "
               f"{p['k days']} sessions the furthest move from the open stayed within it), × "
               f"{npd.DAY_FACTOR['Trending']} on a trending day, × {npd.DAY_FACTOR['Range']} on a range day" if p.get("k") else ""))


def oi_check(p: dict, ch: dict) -> dict:
    """The day against the 9:08 OI read: PCR, did the call wall cap the high and the put wall hold the low."""
    oi = p.get("oi") or {}
    if not oi.get("pcr"):
        return {"PCR": None}
    return {"PCR": round(oi["pcr"], 2),
            "Call wall": f"{oi['call_wall']:,.0f}", "Call wall held": "✅" if ch["h"] < oi["call_wall"] else "❌",
            "Put wall": f"{oi['put_wall']:,.0f}", "Put wall held": "✅" if ch["l"] > oi["put_wall"] else "❌",
            "_pcr_right": (ch["c"] > ch["o"]) == (oi["pcr"] > 1) if abs(oi["pcr"] - 1) >= 0.1 else None}


def oi_pcr_note(rows: list[dict]) -> str:
    called = [r["_pcr_right"] for r in rows if r.get("_pcr_right") is not None]
    for r in rows:
        r.pop("_pcr_right", None)
    return (f"on the {len(called)} days with PCR above 1.1 or below 0.9, the day went its way (up / down from the open) "
            f"{sum(called) / len(called):.0%} of the time." if called else "no day with PCR above 1.1 or below 0.9 yet.")


def show_index_predictor() -> None:
    import nifty_predictor as npd
    st.caption("Worked out every trading morning between 9:08 and 9:15, after the pre-open prices: India VIX, the "
               "volume profile of the index and of its heavyweights (the stocks making up 80% of it), options OI, "
               "the daily SMA 5/20/200 and the 15m SMA 5/25/50/200, CPR and yesterday's session. Also sent on Telegram.")
    st.caption("⚠️ Backtested (backtest_index_predictor.py): the **range** and the **open** are useful; the **bias** and "
               "**day type** came out no better than a coin toss, so don't trade on them alone.")
    stamp = datetime.now(dhan_data.IST).strftime("%Y-%m-%d %H:") + str(datetime.now(dhan_data.IST).minute // 5)
    for tab, (index, folder) in zip(st.tabs(list(npd.FOLDERS)), npd.FOLDERS.items()):
        with tab:
            days = predictor_days(folder)
            live = st.session_state.get(f"predict-{index}")
            if not days and not live:
                st.info("No prediction saved yet: the morning run saves one from about 9:10 on trading days.")
            actual = index_days(index, stamp)
            if live:
                st.warning("Worked out here just now (not saved).")
                show_prediction(live, actual.get(live["date"]))
            elif days:
                day = st.selectbox("Day", days, key=f"pred-day-{index}", format_func=lambda d: datetime.fromisoformat(d).strftime("%a %d %b %Y"))
                p = predictor_file(folder, day)
                if p:
                    show_prediction(p, actual.get(day))
            if len(days) > 1:
                with st.expander("How the past predictions did"):
                    rows = []
                    for d in days[:20]:
                        p = predictor_file(folder, d)
                        ch = predictor_check(p, actual.get(d)) if p else {}
                        if ch:
                            rows.append({"Day": d, "Bias": p["bias"], "Actual": ch["bias"], "Day type": p["day type"],
                                         "Actual type": ch["type"], "Range": f"{p['range'][0]:,.0f}–{p['range'][1]:,.0f}",
                                         "High / low": f"{ch['h']:,.0f} / {ch['l']:,.0f}", "Range held": "✅" if ch["inside"] else "❌",
                                         "Up hits": len(ch["up hit"]), "Down hits": len(ch["down hit"]),
                                         **oi_check(p, ch)})
                    if rows:
                        st.dataframe(pd.DataFrame(rows).drop(columns=["_pcr_right"], errors="ignore"),
                                     hide_index=True, width="stretch")
                        oi_rows = [r for r in rows if r.get("PCR") is not None]
                        if oi_rows:
                            held = lambda col: sum(r[col] == "✅" for r in oi_rows) / len(oi_rows)
                            st.caption(f"Options OI so far ({len(oi_rows)} days): the call wall held as resistance on "
                                       f"{held('Call wall held'):.0%} of days, the put wall as support on "
                                       f"{held('Put wall held'):.0%}. PCR side: "
                                       + oi_pcr_note(oi_rows) + " Enough to judge after about 40 days.")
            if st.button("Work it out now", key=f"predict-now-{index}",
                         help="If the morning run was missed: the same prediction with prices now (about 20 seconds)."):
                with st.spinner(f"Working out {index}..."):
                    try:
                        st.session_state[f"predict-{index}"] = npd.gather(
                            datetime.now(dhan_data.IST).date(), fetch_volume_profile(), None, index)
                        st.rerun()
                    except Exception as e:  # noqa: BLE001
                        st.error(f"Couldn't work it out: {e}")



# The page itself; not when stock_chart_page.py imports this file for its chart.
if __name__ == "__main__":
    st.title("Pre open")
    st.caption("The Option chain page's F&O stocks (daily ATR above ₹100) whose opening price jumps across a daily SMA (5, 14, 20, 50, 200), and whether the "
               "RSI (14) crosses 60 (or 40) on 15m, 2H, 4H and Daily. Worked out by itself every trading morning "
               "from 9:01 (open prices from 9:08); refresh the page to see it.")
    import fii_oi
    import global_cues
    import observation
    import sector_trend
    import sector_watch

    # Only the open tab runs (lazy_tabs): the page does the work of the tab shown, not of all eight.
    lazy_tabs.persist_widgets()  # report_app.py does it too; here for this page run on its own
    # 23 Dec 2026: the two sector tabs made one, the 🔥 Delivery and 💼 Big investors tabs the only ones (Technical
    # Triggers had them too: all stocks there, F&O here; now a switch here), the stock and index tabs renamed.
    global_tab, gift_tab, fii_tab, price_tab, predictor_tab, watch_tab, fire_tab, deals_tab = lazy_tabs.tabs(
        ["🏭 Sectors", "📡 GIFT NIFTY", "🏦 FII / DII activity", "📊 Pre-open stocks", "🎯 NIFTY / BANKNIFTY day",
         "👀 Observation", "🔥 Delivery", "💼 Big investors"], key="tab")
    # Global news (global_cues.show_global) is off the page from 17 Dec 2026 (code kept): the sector trends instead.
    with global_tab:
        if global_tab.open:
            trend, world, india = lazy_tabs.tabs(["Sector trends", "🌍 Global news", "🇮🇳 Local news"], key="sector")
            with trend:
                if trend.open:
                    sector_trend.show()
            with world:
                if world.open:
                    sector_watch.show_global()
            with india:
                if india.open:
                    sector_watch.show_local()
    with gift_tab:
        if gift_tab.open:
            global_cues.show_gift()
    with fii_tab:
        if fii_tab.open:
            fii_oi.show(datetime.now(dhan_data.IST).date().isoformat())
    with price_tab:
        if price_tab.open:
            result = latest()
            today = po.today()
            if result:
                when = datetime.fromisoformat(result["date"]).strftime("%a %d %b")
                note = "" if result["date"] == today else " · today's isn't saved yet (from about 9:10 on trading days)"
                show(result["rows"], f"**{when}**, open prices at {result['at']}: {len(result['rows'])} of "
                                     f"{result['stocks']} stocks{note}.", stamp=f"🕒 Fetched {when} at {result['at']} IST",
                     day=result["date"])
            else:
                st.info(f"No saved result in the last {DAYS_BACK} days. The workflow saves one from about 9:10 on "
                        "trading days.")

            with st.expander("Run it here instead (if the morning run was missed)"):
                run_here()
    with predictor_tab:
        if predictor_tab.open:
            global_cues.show_vix()
            global_cues.show_breadth()
            show_index_predictor()
    with watch_tab:
        if watch_tab.open:
            observation.show()
    with fire_tab:  # the 🔥 DELIVERY table (chartink_dashboard.show_on_fire): the F&O stocks, or all of them
        if fire_tab.open:
            try:
                with open(po.IDS_FILE, encoding="utf-8") as f:
                    fno = set(json.load(f)["ids"])
            except (OSError, ValueError, KeyError):
                fno = set()
            only = st.toggle("F&O stocks only", value=True, key="pre-open-fire-fno",
                             help="Off: every stock, as the Technical Triggers page showed it")
            if only and fno:
                shown = chartink_dashboard.show_on_fire(fno, key="pre-open-fire", what="F&O ", oi=True)
                chartink_dashboard.show_oi_spurts(shown)
            elif only:
                st.info("The F&O stock list (strike_steps.json) couldn't be read.")
            else:
                chartink_dashboard.show_on_fire()
    with deals_tab:  # big investors on the F&O stocks: NSE's deals (bulk_deals.py) and filings (filings.py)
        if deals_tab.open:
            import bulk_deals
            import filings

            try:
                with open(po.IDS_FILE, encoding="utf-8") as f:
                    fno = set(json.load(f)["ids"])
            except (OSError, ValueError, KeyError):
                fno = None
            if not st.toggle("F&O stocks only", value=True, key="pre-open-deals-fno",
                             help="Off: every stock, as the Technical Triggers page showed it"):
                fno = None
            what = "F&O " if fno else ""
            deals, inst, stakes, meets = lazy_tabs.tabs(
                ["Bulk / block deals", "Institutional buying", "5% stakes", "Analyst meetings"], key="investors")
            with deals:
                if deals.open:
                    bulk_deals.show(fno, key="pre-open-deals", what=what)
            with inst:
                if inst.open:
                    import inst_study

                    inst_study.show(fno, key="pre-open-inst", what=what)
            with stakes:
                if stakes.open:
                    filings.show_stakes(fno, key="pre-open-stakes", what=what)
            with meets:
                if meets.open:
                    filings.show_meets(fno, key="pre-open-meets", what=what)
