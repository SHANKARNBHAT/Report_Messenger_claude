"""
Chartink Dashboard Viewer
=========================

Shows the live results of every widget on a public Chartink dashboard, one tab
per widget, with the same columns the widget has on Chartink. The page
refreshes itself every 5 minutes, or as often as chosen on the page. All data
comes from Chartink, but for the VOLUME PROFILE tab, which shows a file the report
pipeline writes. The COMMON tab also compares the futures stocks with the lists of the
Fundamentals dashboard (FUNDAMENTALS_DASHBOARD).

Shown as the "Technical Triggers" page of report_app.py.
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st
from bs4 import BeautifulSoup

import chart_choice
import lazy_tabs
from page_settings import remember

try:
    # Trust the certificates installed in Windows/macOS, not only Python's own
    # list; needed behind antivirus or office proxies that inspect HTTPS.
    import truststore

    truststore.inject_into_ssl()
except ImportError:
    pass

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
DEFAULT_DASHBOARD = "https://chartink.com/dashboard/501779"
HA_DASHBOARD = "https://chartink.com/dashboard/502621"  # the Heikin Ashi strategy, on the COMMON tab
# The long-term dashboard of the Fundamentals page (fundamentals_page.py), also compared with
# the futures stocks on the COMMON tab. Its widgets list stocks institutions are buying, but
# BREAKOUT_WIDGET, a weekly breakout scan. Each widget is read in full, up to
# FUNDAMENTALS_ROWS stocks, not only the first 50 its Chartink limit allows.
FUNDAMENTALS_DASHBOARD = "https://chartink.com/dashboard/503131"
FUNDAMENTALS_ROWS = 300
BREAKOUT_WIDGET = "All cash RSI scan"
BREAKOUT_MARK = "🚀"
# The institutional lists of the Fundamentals dashboard by weight, strongest first (widget name, table
# title, short column label): "Common between Chartink Triggers and Fundamentals" puts a stock under the
# strongest it is on. The tables' headers cannot wrap, so the ✅ columns go by the short label.
FUNDAMENTALS_LEVELS = (
    ("FII DII Mutual Insurance All have new interest", "FII-DII-MF-INSURANCE Growing Investments", "FII-DII-MF-INS new"),
    ("FII DII growing interest", "FII DII Growing Investments", "FII DII grow"),
    ("Mutual Funds growing Interest", "Mutual Funds Growing Investments", "MF grow"),
    ("FII DII new interest", "FII DII New Investments", "FII DII new"),
)
REFRESH_CHOICES = {
    "1 min": 60, "3 min": 180, "5 min": 300, "10 min": 600,
    "15 min": 900, "30 min": 1800, "1 hr": 3600, "2 hr": 7200,
}
DEFAULT_REFRESH = "5 min"
# Tab name -> words that mark a widget as that timeframe (in its name, else its scan).
TIMEFRAMES = {
    "2 HOUR": (r"\b2\s*h", r"2 hour"),
    "4 HOUR": (r"\b4\s*h", r"4 hour"),
    "DAILY": (r"\bdaily\b|\bdly\b|\bday\b", r"\bdaily\b|\bday ago\b"),
    "WEEKLY": (r"\bweekly\b|\bwkly\b|\bweek\b", r"\bweekly\b|\bweek ago\b"),
}
BEARISH_WORDS = r"short|bear|sell"
# Widgets that list prices, not signals ("Futures stocks below 325"...): kept out of
# the tabs, read in full, and used by the Futures simulator for the latest prices.
PRICE_WIDGETS = r"^\s*futures stocks\b"
PRICE_WIDGET_ROWS = 500
# 5-minute bars read from the price-list widgets for the simulator: about 4 sessions
# (Chartink returns at most 300).
PRICE_WIDGET_BARS = 300
# Candles read for the Heikin Ashi exit of the Auto trader: the column of each timeframe
# and how many of its candles (about a week of 2H candles, more of the others).
HA_COLUMNS = {"2 HOUR": "[0] 2 hour", "4 HOUR": "[0] 4 hour", "DAILY": "Daily"}
HA_CANDLES = 20
HA_QUERY = ("select {0} Close as 'Close', {0} ha-low as 'HA low', {0} ha-high as 'HA high', "
            "{0} ha-open as 'HA open', {0} ha-close as 'HA close' WHERE( {{33489}} ( daily close > 0 ) ) GROUP BY symbol ORDER BY 1 desc")
# The Heikin Ashi entry scans the Auto trader runs itself (fetch_ha_signals), instead of the
# HA dashboard's widgets: per timeframe, the running candle, the one before and the one before
# that, and the column of the SMA of the RSI (recorded with the trade, not a condition).
HA_SCAN_TIMEFRAMES = {
    "2 HOUR": ("2H", "[0] 2 hour", "[-1] 2 hour", "[-2] 2 hour", "Sma 2hr rsi"),
    "4 HOUR": ("4H", "[0] 4 hour", "[-1] 4 hour", "[-2] 4 hour", "Sma 4hr rsi"),
    "DAILY": ("Daily", "daily", "1 day ago", "2 day ago", "Dly SMA RSI"),
}
# The 2H candles of the HA VP strategy (ha_vp.py): close, high, low and HA values of each
# F&O stock, about two weeks of them, to work out the signal, ATR(14) and EMA 8 from.
VP_QUERY = ("select [0] 2 hour Close as 'Close', [0] 2 hour High as 'High', [0] 2 hour Low as 'Low', "
            "[0] 2 hour ha-open as 'HA open', [0] 2 hour ha-high as 'HA high', [0] 2 hour ha-low as 'HA low', "
            "[0] 2 hour ha-close as 'HA close', [0] 2 hour Volume as 'Volume' "
            "WHERE( {33489} ( daily close > 0 ) ) GROUP BY symbol ORDER BY 1 desc")
# Slots: about 165 candles (older days have an empty 3:15 PM slot). Chartink answers an empty list past
# about 220 (since Nov 2026; it took 300 before), so fetch_vp_candles steps down from here.
VP_CANDLES = 220
VP_LIVE = 5  # the latest candles, the running one with them: a long series leaves it out
# The 4H and Daily candles of the HA PURE strategies (ha_pure.py), as VP_QUERY's rows (volume 0).
HA_TF_COLUMNS = {"4 HOUR": "[0] 4 hour", "DAILY": "daily", "WEEKLY": "weekly"}  # WEEKLY: HA WK BRK (ha_weekly.py)
HA_TF_QUERY = ("select {0} Close as 'Close', {0} High as 'High', {0} Low as 'Low', {0} ha-open as 'HA open', "
               "{0} ha-high as 'HA high', {0} ha-low as 'HA low', {0} ha-close as 'HA close' "
               "WHERE( {{33489}} ( daily close > 0 ) ) GROUP BY symbol ORDER BY 1 desc")
HA_TF_CANDLES = 60
# The RSI strategies' 30-minute exit (auto_trader.rsi30_exit): the close and the SMA(14) of the RSI(14)
# of each 30-minute candle (from 9:15 AM), about three sessions of them, the running one last.
RSI30_QUERY = ("select [0] 30 minute Close as 'Close', [0] 30 minute Sma( [0] 30 minute Rsi( 14 ) , 14 ) as 'Rsi sma' "
               "WHERE( {33489} ( daily close > 0 ) ) GROUP BY symbol ORDER BY 1 desc")
RSI30_CANDLES = 40
HA_DOJI_BODY = 0.1  # the previous HA candle's body must be more than this share of its range
HA_SCAN_ROWS = 200


def ha_scan(timeframe: str, bearish: bool) -> str:
    """The HA entry scan of a timeframe, for F&O stocks. Bullish: the running candle is green on
    above-average volume (5 candles) and its HA close breaks above the previous HA high, after a
    previous HA candle that was red, not a doji, and had not closed above the HA high before it.
    Bearish: the mirror image."""
    _, now, prev, prev2, sma = HA_SCAN_TIMEFRAMES[timeframe]
    if bearish:
        trigger = (f"{now} close < {now} open and {now} ha-close < {prev} ha-low and "
                   f"{prev} ha-close >= {prev2} ha-low and {prev} ha-close > {prev} ha-open and "
                   f"( {prev} ha-close - {prev} ha-open ) > ( {prev} ha-high - {prev} ha-low ) * {HA_DOJI_BODY}")
    else:
        trigger = (f"{now} close > {now} open and {now} ha-close > {prev} ha-high and "
                   f"{prev} ha-close <= {prev2} ha-high and {prev} ha-close < {prev} ha-open and "
                   f"( {prev} ha-open - {prev} ha-close ) > ( {prev} ha-high - {prev} ha-low ) * {HA_DOJI_BODY}")
    return (f"select Daily Close as 'Price', {now} Rsi( 14 ) as 'RSI', {now} Sma( {now} Rsi( 14 ) , 14 ) as '{sma}' "
            f"WHERE( {{33489}} ( {now} volume > {now} sma( {now} volume , 5 ) and {trigger} ) ) "
            f"GROUP BY symbol ORDER BY 1 desc")


NO_VALUE = 1e300  # Chartink fills the candles a stock has no data for with 1.7e308
IST = ZoneInfo("Asia/Kolkata")

CHARTINK_DASHBOARD_URL = "https://chartink.com/dashboard/{}"
CHARTINK_WIDGET_URL = "https://chartink.com/widget/process"
CHARTINK_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
}
# A Chartink chart snapshot (Share button on a chart). It opens any stock with the
# snapshot's indicators, for everyone, logged in or not.
DEFAULT_SNAPSHOT = (
    "https://chartink.com/stocks-new?load-snapshot=simple-moving-average-simple-moving-average-"
    "simple-moving-average-pivot-s2-pivot-copy-pivot-simple-moving-average-volume-weighted-"
    "moving-averag-chart-snapshot"
)
MY_LAYOUT = "Chartink"  # with your indicators (the snapshot), or plain when there is no snapshot
PLAIN_CHART = "Plain chart"  # retired from the choices (page_settings.RENAMED): Chartink without a snapshot
DM_CHARTS = "DM Charts"
HEATCHARTING = "HeatCharting"
# Each NSE stock's Dhan security id (nse_ids.py writes it): HeatCharting's chart links use it.
NSE_IDS_FILE = "nse_equity_ids.json"
DM_CHARTS_TF = "15"  # the timeframe DM Charts opens on: minutes (15, 60, 120, 240) or D
# The CASH pages' tables (show_table, every tab) open DM Charts on the daily chart; other pages on DM_CHARTS_TF.
CASH_DM_CHARTS_TF = "D"
# The chart snapshot every stock link on the OPTIONS pages opens (Pre open, Option chain, Autotrader
# INDEX\FUTURES, Alerts log), whatever "Open charts on" says.
OPTIONS_SNAPSHOT = DEFAULT_SNAPSHOT + "-2"
# Active Watchlist of the Market reports: segment -> the report file in that segment's GitHub
# repository. The Futures one sets whether a signal agrees with the reports (in the simulator
# and Auto trader); the Cash one is compared with the dashboard on the COMMON tab.
WATCHLISTS = {
    "Futures": "https://raw.githubusercontent.com/SHANKARNBHAT/Report_Messenger_Claude/main/"
               "rvol_active_signals_report.txt",
}
CASH_WATCHLISTS = {
    "Cash": "https://raw.githubusercontent.com/SHANKARNBHAT/Report_Messenger_cash/main/"
            "rvol_active_signals_report.txt",
}
# Volume profile levels of the futures stocks, written after each close by volume_profile.py.
VOLUME_PROFILE_FILE = "volume_profile_levels.json"
VOLUME_PROFILE_URL = ("https://raw.githubusercontent.com/SHANKARNBHAT/Report_Messenger_Claude/main/"
                      + VOLUME_PROFILE_FILE)
VOLUME_PROFILE_PERIODS = ("Weekly", "Monthly", "3M", "6M", "1Y", "2Y")
VOLUME_PROFILE_TAB = "VOLUME PROFILE"
SMA200_TAB = "200 SMA"  # sma200.py
# HA TREND tab: each F&O stock's Heikin Ashi trend on four timeframes. Bullish: a green HA candle with
# no lower wick; bearish: a red one with no upper wick. The running candle on 2H and 4H, the last
# finished one on Daily and Weekly (ha_trend_at). Daily and Weekly also read HA_TREND_HISTORY candles,
# to count how long each colour run has lasted.
HA_TREND_TAB = "HA TREND"
FIRE_TAB = "🔥 DELIVERY"
DEALS_TAB = "💼 BIG INVESTORS"  # NSE's bulk / block deals (bulk_deals.py), 5% stakes and analyst meetings (filings.py)
HA_TREND_COLUMNS = {"2 HOUR": "[0] 2 hour", "4 HOUR": "[0] 4 hour", "DAILY": "daily", "WEEKLY": "weekly"}
HA_TREND_NAMES = {"2 HOUR": "2H", "4 HOUR": "4H", "DAILY": "Daily", "WEEKLY": "Weekly"}
HA_TREND_RUNNING = ("2 HOUR", "4 HOUR")
HA_TREND_CANDLES = 3
HA_TREND_HISTORY = 40
HA_TREND_UNITS = {"DAILY": ("day", "days"), "WEEKLY": ("week", "weeks")}
DAY_CLOSE = time(15, 30)


def dm_chart(symbol: str, tf: str = DM_CHARTS_TF) -> str:
    """A stock's DM Charts link on `tf` (minutes or D / W)."""
    return f"https://dmcharts.com/chart/?tf={tf}&symbol=nse:" + quote(symbol, safe="")


@st.cache_resource(show_spinner=False)
def nse_ids() -> dict[str, int]:
    try:
        return json.loads(Path(__file__).with_name(NSE_IDS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def heat_chart(symbol: str, tf: str = DM_CHARTS_TF) -> str:
    """A stock's HeatCharting chart (heatcharting.com/chart/IN:NSE_EQ:<Dhan security id>, as its index charts are
    IN:IDX_I:<id>); the symbol after ?symbol= so the tables can show it. A stock without a known id: DM Charts."""
    sid = nse_ids().get(symbol)
    if sid is None:
        return dm_chart(symbol, tf)
    return f"https://heatcharting.com/chart/IN:NSE_EQ:{sid}?symbol=" + quote(symbol, safe="")


# Chart site -> link to a stock's chart on it, given the snapshot's name.
CHART_SITES = {
    MY_LAYOUT: lambda symbol, snapshot: (
        f"https://chartink.com/stocks-new?load-snapshot={snapshot}&symbol=" + quote(symbol, safe="") if snapshot
        else "https://chartink.com/stocks-new?symbol=" + quote(symbol, safe="")
    ),
    # DM Charts: nse:<NSE symbol> (M&M, BAJAJ-AUTO) opens the chart straight away, tf in minutes or D; the symbol
    # last, as the tables' link text is read from its end (the nse: left out of it).
    DM_CHARTS: lambda symbol, _: dm_chart(symbol),
    HEATCHARTING: lambda symbol, _: heat_chart(symbol),
}


# ---------------------------------------------------------------------------
# Chartink
# ---------------------------------------------------------------------------
class ChartinkError(Exception):
    """Raised when the dashboard cannot be read."""


def column_names(query: str, aliases: list[str]) -> list[str]:
    """Column titles as written in the widget ("Dly RSI"); Chartink returns them lower-cased."""
    select = re.split(r"\bWHERE\b", query, maxsplit=1, flags=re.IGNORECASE)[0]
    names = [" ".join(name.split()) for name in re.findall(r"\bas\s+'([^']*)'", select, re.IGNORECASE)]
    return names if len(names) == len(aliases) else [alias.title() for alias in aliases]


def timeframe_of(name: str, query: str) -> str | None:
    """Tab for a widget: from its name ("2H RSI SCAN"), else the timeframe its scan uses most."""
    for tab, (in_name, _) in TIMEFRAMES.items():
        if re.search(in_name, name, re.IGNORECASE):
            return tab
    where = re.split(r"\bWHERE\b", query, maxsplit=1, flags=re.IGNORECASE)[-1]
    counts = {tab: len(re.findall(in_scan, where, re.IGNORECASE)) for tab, (_, in_scan) in TIMEFRAMES.items()}
    best = max(counts, key=counts.get)
    return best if counts[best] else None


def widget_table(query: str, payload: dict) -> tuple[pd.DataFrame, datetime | None]:
    """One row per stock with the latest value of each widget column, and the data time."""
    if not isinstance(payload, dict):  # Chartink at times answers a bare (empty) list
        raise ChartinkError(f"The scan answered {type(payload).__name__} {str(payload)[:40]}, not a table")
    if payload.get("error"):
        raise ChartinkError(str(payload["error"]))
    meta = (payload.get("metaData") or [{}])[0]
    names = column_names(query, meta.get("columnAliases") or [])
    columns = list(dict.fromkeys(names))  # a column listed twice (e.g. 'Price') is shown once

    rows = []
    for group in payload.get("groupData") or []:
        row = {"Symbol": group.get("name")}
        # Each column holds a series over the widget's recent candles; the last one is now.
        series = [next(iter(result.values()), []) for result in group.get("results") or []]
        for name, values in zip(names, series):
            row.setdefault(name, values[-1] if values else None)
        rows.append(row)

    updated = meta.get("lastUpdateTime")
    as_of = datetime.fromtimestamp(updated / 1000, IST) if updated else None
    return hide_columns(pd.DataFrame(rows, columns=["Symbol"] + columns)), as_of


# Widget columns not shown: Chartink's delivery ones ("Delivery percentage", a custom indicator that isn't the
# delivery %, and the high-delivery flags; NSE's figures are shown instead, nse_daily.py), and any column with no
# values (Chartink's 1.7e308, e.g. its DPI-DS2).
HIDDEN_COLUMNS = {"delivery percentage", "hdpae-hdf", "hdpae-hdf2", "b dol - bpd2",
                  "dpi-ds2", "ifs-dg2", "ae&rdv-abe", "ae&rdv-abe2", "ae&rdv-cs2"}  # and the other indicator flags
NO_VALUE = 1e300


def hide_columns(table: pd.DataFrame) -> pd.DataFrame:
    def empty(column: str) -> bool:
        values = pd.to_numeric(table[column], errors="coerce").dropna()
        return not values.empty and bool((values.abs() >= NO_VALUE).all())

    drop = [c for c in table.columns[1:] if c.strip().lower() in HIDDEN_COLUMNS or empty(c)]
    return table.drop(columns=drop)


def open_dashboard(session: requests.Session, link: str) -> tuple[str, str, dict, list[dict]]:
    """Link, CSRF token, details and raw widgets of a public dashboard."""
    match = re.search(r"(\d+)\s*/?\s*$", link.strip())
    if not match:
        raise ChartinkError("Enter a dashboard link like https://chartink.com/dashboard/501779.")
    url = CHARTINK_DASHBOARD_URL.format(match.group(1))
    try:
        page = session.get(url, timeout=20)
        page.raise_for_status()
    except requests.RequestException as exc:
        raise ChartinkError(f"Could not open the dashboard: {exc}") from exc

    soup = BeautifulSoup(page.text, "html.parser")
    token = soup.find("meta", attrs={"name": "csrf-token"})
    tag = soup.find("dashboard")
    if token is None or tag is None or not tag.get(":widgets"):
        raise ChartinkError("No widgets found. The dashboard may be private, or the scan page changed.")
    try:
        details = json.loads(tag.get(":dashboard") or "{}")
        details.setdefault("name", f"Dashboard {match.group(1)}")
        return url, token["content"], details, json.loads(tag[":widgets"])
    except ValueError as exc:
        raise ChartinkError("The dashboard's widget data could not be read.") from exc


def widget_payload(session: requests.Session, url: str, token: str, widget: dict, limit: int, size: int) -> dict:
    """A widget's results: `limit` stocks, each column a series over the last `size` candles."""
    # The same request the dashboard page makes for each widget.
    response = session.post(
        CHARTINK_WIDGET_URL,
        data={"query": widget.get("query") or "", "use_live": "1", "limit": limit, "size": size,
              "widget_id": widget.get("id")},
        headers={"x-csrf-token": token, "X-Requested-With": "XMLHttpRequest", "Referer": url},
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


WIDGET_WORKERS = 4  # the dashboard's widgets fetched at once (more risks Chartink turning requests away)


# Shorter than the quickest refresh, so every refresh gets new results.
@st.cache_data(ttl=50, show_spinner=False)
def fetch_dashboard(link: str, min_rows: int = 0) -> dict:
    """Name of a public dashboard and the current results of each of its widgets.

    Each widget lists as many stocks as its limit on Chartink, or `min_rows` if more.
    """
    with requests.Session() as session:
        session.headers.update(CHARTINK_HEADERS)
        url, token, details, raw_widgets = open_dashboard(session, link)

        def one(widget: dict) -> dict:
            groups = (widget.get("jsondetails") or {}).get("groups") or {}
            name = (widget.get("name") or f"Widget {widget.get('id')}").strip()
            prices = bool(re.search(PRICE_WIDGETS, name, re.IGNORECASE))
            result = {"name": name, "query": widget.get("query") or "", "table": None, "as_of": None,
                      "error": None, "prices": prices,
                      "timeframe": None if prices else timeframe_of(name, widget.get("query") or ""),
                      "bearish": bool(re.search(BEARISH_WORDS, name, re.IGNORECASE))}
            limit = max(int(groups.get("limit") or 50), min_rows)
            try:
                payload = widget_payload(session, url, token, widget,
                                         max(limit, PRICE_WIDGET_ROWS) if prices else limit,
                                         groups.get("size") or 10)
                result["table"], result["as_of"] = widget_table(widget.get("query") or "", payload)
            except (requests.RequestException, ValueError, ChartinkError) as exc:
                result["error"] = str(exc) or type(exc).__name__
            return result

        # A few at a time (each takes about a quarter second; one after another, 40 took over 10 seconds).
        with ThreadPoolExecutor(WIDGET_WORKERS) as pool:
            widgets = list(pool.map(one, raw_widgets))

    return {
        "name": details["name"],
        "link": url,
        "widgets": widgets,
        "fetched_at": datetime.now(IST),
    }


@st.cache_data(ttl=120, show_spinner=False)
def fetch_price_bars(link: str, size: int = PRICE_WIDGET_BARS) -> dict[str, list[tuple]]:
    """symbol -> its last `size` 5-minute bars (start in seconds, open, high, low, close),
    from the price-list widgets that have 5-minute Open, High, Low and Close columns."""
    bars: dict[str, list[tuple]] = {}
    with requests.Session() as session:
        session.headers.update(CHARTINK_HEADERS)
        url, token, _, raw_widgets = open_dashboard(session, link)
        for widget in raw_widgets:
            if not re.search(PRICE_WIDGETS, widget.get("name") or "", re.IGNORECASE):
                continue
            # Chartink sometimes answers a long series with an empty list: then ask for fewer bars.
            payload = None
            for bars_wanted in dict.fromkeys((size, min(size, 150), min(size, 75))):
                try:
                    payload = widget_payload(session, url, token, widget, PRICE_WIDGET_ROWS, bars_wanted)
                except (requests.RequestException, ValueError):
                    payload = None
                if isinstance(payload, dict) and payload.get("groupData"):
                    break
            if not isinstance(payload, dict):
                continue
            meta = (payload.get("metaData") or [{}])[0]
            starts = [t // 1000 for t in meta.get("tradeTimes") or []]
            for group in payload.get("groupData") or []:
                columns = {alias: values for result in group.get("results") or [] for alias, values in result.items()}
                ohlc = [next((v for a, v in columns.items() if re.fullmatch(rf"5\s*min\w*\s+{part}", a, re.I)), None)
                        for part in ("open", "high", "low", "close")]
                if any(series is None or len(series) != len(starts) for series in ohlc):
                    continue
                bars[group.get("name")] = [row for row in zip(starts, *ohlc)
                                           if all(v is not None and v < NO_VALUE for v in row)]
    return bars


@st.cache_data(ttl=120, show_spinner=False)
def fetch_ha_candles(link: str = HA_DASHBOARD) -> dict[str, dict[str, list[tuple]]]:
    """timeframe -> symbol -> its last HA_CANDLES candles (start in seconds, close, HA low,
    HA high, HA open, HA close), oldest first, for the F&O stocks. The dashboard only lends a
    widget to ask with."""
    candles: dict[str, dict[str, list[tuple]]] = {}
    with requests.Session() as session:
        session.headers.update(CHARTINK_HEADERS)
        url, token, _, raw_widgets = open_dashboard(session, link)
        for timeframe, column in HA_COLUMNS.items():
            widget = {"query": HA_QUERY.format(column), "id": raw_widgets[0].get("id")}
            try:
                payload = widget_payload(session, url, token, widget, PRICE_WIDGET_ROWS, HA_CANDLES)
            except (requests.RequestException, ValueError) as exc:
                raise ChartinkError(f"Could not read the {timeframe} candles: {exc}") from exc
            if payload.get("error"):
                raise ChartinkError(str(payload["error"]))
            starts = [t // 1000 for t in (payload.get("metaData") or [{}])[0].get("tradeTimes") or []]
            candles[timeframe] = {}
            for group in payload.get("groupData") or []:
                columns = {alias: values for result in group.get("results") or [] for alias, values in result.items()}
                rows = zip(starts, *(columns.get(c) or [] for c in ("close", "ha low", "ha high", "ha open", "ha close")))
                candles[timeframe][group.get("name")] = [
                    row for row in rows if all(v is not None and v < NO_VALUE for v in row)]
    return candles


def vp_rows(payload: dict) -> dict[str, list[tuple]]:
    """symbol -> its 2H candle rows (fetch_vp_candles) in a VP_QUERY answer."""
    starts = [t // 1000 for t in (payload.get("metaData") or [{}])[0].get("tradeTimes") or []]
    candles = {}
    for group in payload["groupData"]:
        columns = {alias: values for result in group.get("results") or [] for alias, values in result.items()}
        volume = columns.get("volume") or []
        rows = zip(starts, *(columns.get(c) or [] for c in
                             ("close", "high", "low", "ha open", "ha high", "ha low", "ha close")))
        candles[group.get("name")] = [
            (*row, volume[i] if i < len(volume) and volume[i] is not None and volume[i] < NO_VALUE else 0)
            for i, row in enumerate(rows) if all(v is not None and v < NO_VALUE for v in row)]
    return candles


@st.cache_data(ttl=50, show_spinner=False)
def fetch_vp_candles(link: str = HA_DASHBOARD) -> dict[str, list[tuple]]:
    """symbol -> its last 2H candles (start in seconds, close, high, low, HA open, HA high, HA low,
    HA close, volume: 0 when not known, as for an index), oldest first, the running one last, for
    the F&O stocks, NIFTY and BANKNIFTY (ha_vp.py).

    Two requests: Chartink answers a long series (VP_CANDLES) without the running
    candle, and sometimes with an empty list, so the last VP_LIVE candles come from a short one."""
    with requests.Session() as session:
        session.headers.update(CHARTINK_HEADERS)
        url, token, _, raw_widgets = open_dashboard(session, link)
        widget = {"query": VP_QUERY, "id": raw_widgets[0].get("id")}

        def ask(sizes):
            for wanted in sizes:
                try:
                    payload = widget_payload(session, url, token, widget, PRICE_WIDGET_ROWS, wanted)
                except (requests.RequestException, ValueError):
                    continue
                if isinstance(payload, dict) and payload.get("groupData"):
                    return vp_rows(payload)
            return None

        live = ask((VP_LIVE, VP_LIVE, VP_LIVE + 1))
        history = ask((VP_CANDLES, VP_CANDLES - 20, 150, 100, 60))
    if live is None and history is None:
        raise ChartinkError("No 2H candles")
    candles = {}
    for symbol in set(live or {}) | set(history or {}):
        rows = {row[0]: row for row in (history or {}).get(symbol, [])}
        rows.update({row[0]: row for row in (live or {}).get(symbol, [])})  # the live answer wins
        candles[symbol] = [rows[start] for start in sorted(rows)]
    return candles


@st.cache_data(ttl=50, show_spinner=False)
def fetch_ha_tf_candles(timeframe: str, link: str = HA_DASHBOARD) -> dict[str, list[tuple]]:
    """symbol -> its last HA_TF_CANDLES candles of `timeframe` (HA_TF_COLUMNS), oldest first, the
    running one last, as fetch_vp_candles' rows (volume 0), for the F&O stocks, NIFTY and BANKNIFTY."""
    with requests.Session() as session:
        session.headers.update(CHARTINK_HEADERS)
        url, token, _, raw_widgets = open_dashboard(session, link)
        widget = {"query": HA_TF_QUERY.format(HA_TF_COLUMNS[timeframe]), "id": raw_widgets[0].get("id")}
        for wanted in (HA_TF_CANDLES, HA_TF_CANDLES - 5, HA_TF_CANDLES - 15, 40):
            try:
                payload = widget_payload(session, url, token, widget, PRICE_WIDGET_ROWS, wanted)
            except (requests.RequestException, ValueError):
                continue
            if isinstance(payload, dict) and payload.get("groupData"):
                return vp_rows(payload)
    raise ChartinkError(f"No {timeframe} HA candles")


@st.cache_data(ttl=50, show_spinner=False)
def fetch_ha_trend(link: str = HA_DASHBOARD) -> dict[str, dict]:
    """timeframe -> {"rows": symbol -> its last candles (fetch_vp_candles' rows): HA_TREND_CANDLES of
    2H and 4H, HA_TREND_HISTORY of Daily and Weekly; "error": None or why there are none}."""
    found = {}
    with requests.Session() as session:
        session.headers.update(CHARTINK_HEADERS)
        url, token, _, raw_widgets = open_dashboard(session, link)
        for timeframe, column in HA_TREND_COLUMNS.items():
            widget = {"query": HA_TF_QUERY.format(column), "id": raw_widgets[0].get("id")}
            wanted = HA_TREND_CANDLES if timeframe in HA_TREND_RUNNING else HA_TREND_HISTORY
            found[timeframe] = {"rows": {}, "error": "no candles"}
            for size in dict.fromkeys((wanted, wanted // 2, HA_TREND_CANDLES)):
                try:
                    payload = widget_payload(session, url, token, widget, PRICE_WIDGET_ROWS, size)
                except (requests.RequestException, ValueError) as exc:
                    found[timeframe]["error"] = str(exc) or type(exc).__name__
                    continue
                if isinstance(payload, dict) and payload.get("groupData"):
                    found[timeframe] = {"rows": vp_rows(payload), "error": None}
                    break
    return found


def ha_trend_at(timeframe: str, rows: list[tuple], now: datetime) -> int | None:
    """Index of the candle a timeframe's trend is read from: the running (last) one on 2H and 4H; on
    Daily and Weekly the last finished one, the one before the last while today's (this week's) is
    still open, that is before 3:30 PM (before Friday 3:30 PM)."""
    if not rows:
        return None
    last = len(rows) - 1
    if timeframe in HA_TREND_RUNNING:
        return last
    start = datetime.fromtimestamp(rows[last][0], IST).date()
    today = now.date()
    if timeframe == "DAILY":
        running = start == today and now.time() < DAY_CLOSE
    else:
        monday = today - timedelta(days=today.weekday())
        running = start >= monday and (today.weekday() < 4 or (today.weekday() == 4 and now.time() < DAY_CLOSE))
    if not running:
        return last
    return last - 1 if last > 0 else None


def ha_trend_side(candle: tuple | None) -> str:
    """"Bullish" for a green HA candle with no lower wick, "Bearish" for a red one with no upper wick, else ""."""
    if candle is None:
        return ""
    ha_open, ha_high, ha_low, ha_close = candle[4:8]
    if ha_close > ha_open and ha_low >= ha_open:
        return "Bullish"
    if ha_close < ha_open and ha_high <= ha_open:
        return "Bearish"
    return ""


def ha_colour(candle: tuple) -> int:
    """1 for a green HA candle, -1 for a red one, 0 for neither."""
    return (candle[7] > candle[4]) - (candle[7] < candle[4])


def colour_run(rows: list[tuple], i: int) -> tuple[int, bool]:
    """How many candles in a row, ending at rows[i], have its HA colour; and whether the run reaches
    back past the candles read (so it is at least that long)."""
    colour = ha_colour(rows[i])
    if not colour:
        return 0, False
    n = 0
    while i - n >= 0 and ha_colour(rows[i - n]) == colour:
        n += 1
    return n, i - n < 0


def ha_trend_reads(found: dict[str, dict], now: datetime) -> tuple[dict, dict[str, str]]:
    """symbol -> timeframe -> {"side", "run", "more", "before", "more_before"} for each stock with a
    strong candle (ha_trend_side): run, the candles of its colour so far (more: at least that many);
    before, the run of the other colour before it. And timeframe -> the candle read, as text."""
    reads: dict[str, dict[str, dict]] = {}
    latest: dict[str, int] = {}
    for timeframe, got in found.items():
        for symbol, rows in got["rows"].items():
            i = ha_trend_at(timeframe, rows, now)
            if i is None:
                continue
            latest[timeframe] = max(latest.get(timeframe, 0), rows[i][0])
            side = ha_trend_side(rows[i])
            if not side:
                continue
            run, more = colour_run(rows, i)
            before, more_before = colour_run(rows, i - run) if i - run >= 0 else (0, False)
            reads.setdefault(symbol, {})[timeframe] = {"side": side, "run": run, "more": more,
                                                       "before": before, "more_before": more_before}
    formats = {"DAILY": "%a %d %b", "WEEKLY": "week of %d %b"}
    shown = {tf: datetime.fromtimestamp(t, IST).strftime(formats.get(tf, "%a %d %b %H:%M")) for tf, t in latest.items()}
    return reads, shown


def ha_trend_table(found: dict[str, dict], now: datetime) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, str]]:
    """The HA TREND tables: one row per stock with a strong candle on at least one timeframe (its mark
    on each, how long the Daily and Weekly colour has run, and how many agree), most aligned first;
    the stocks whose last Daily or Weekly candle turned the trend (the first of its colour); and
    timeframe -> the candle read."""
    reads, shown = ha_trend_reads(found, now)
    rows = []
    for symbol, by_tf in reads.items():
        bulls = sum(r["side"] == "Bullish" for r in by_tf.values())
        bears = sum(r["side"] == "Bearish" for r in by_tf.values())
        lead = "Bullish" if bulls >= bears else "Bearish"
        other = "bearish" if lead == "Bullish" else "bullish"
        row = {"Symbol": symbol}
        for tf, name in HA_TREND_NAMES.items():
            row[name] = MARKS.get(by_tf.get(tf, {}).get("side", ""), "")
            if tf in HA_TREND_UNITS:
                row[f"{name} since"] = by_tf[tf]["run"] if tf in by_tf else None
        row["Aligned"] = f"{max(bulls, bears)} {lead.lower()}" + (f" · {min(bulls, bears)} {other}" if bulls and bears else "")
        row["_n"], row["_bull"] = max(bulls, bears) - min(bulls, bears), lead == "Bullish"
        rows.append(row)
    columns = ["Symbol", "2H", "4H", "Daily", "Daily since", "Weekly", "Weekly since", "Aligned", "_n", "_bull"]
    table = pd.DataFrame(rows, columns=columns).astype({"Daily since": "Int64", "Weekly since": "Int64"})
    table = table.sort_values(["_n", "_bull", "Symbol"], ascending=[False, False, True])
    table = table.drop(columns=["_n", "_bull"]).reset_index(drop=True)

    turned = []
    for symbol, by_tf in reads.items():
        for tf in ("WEEKLY", "DAILY"):
            r = by_tf.get(tf)
            if not r or r["run"] != 1:
                continue
            singular, plural = HA_TREND_UNITS[tf]
            was = "red" if r["side"] == "Bullish" else "green"
            after = (f"{r['before']}{'+' if r['more_before'] else ''} {was} {singular if r['before'] == 1 else plural}"
                     if r["before"] else "a flat candle")
            marks = table.loc[table["Symbol"] == symbol, ["2H", "4H", "Daily", "Weekly"]].iloc[0].to_dict()
            turned.append({"Symbol": symbol, "Turned": f"{MARKS[r['side']]} on {HA_TREND_NAMES[tf]}",
                           "After": after, **marks, "_w": tf == "WEEKLY", "_bull": r["side"] == "Bullish"})
    turned = pd.DataFrame(turned, columns=["Symbol", "Turned", "After", "2H", "4H", "Daily", "Weekly", "_w", "_bull"])
    turned = turned.sort_values(["_w", "_bull", "Symbol"], ascending=[False, False, True])
    return table, turned.drop(columns=["_w", "_bull"]).reset_index(drop=True), shown


@st.cache_data(ttl=50, show_spinner=False)
def fetch_rsi30(link: str = HA_DASHBOARD) -> dict[str, list[tuple]]:
    """symbol -> its last RSI30_CANDLES 30-minute candles (start in seconds, close, SMA 14 of RSI 14),
    oldest first, the running one last, for the F&O stocks, NIFTY and BANKNIFTY."""
    with requests.Session() as session:
        session.headers.update(CHARTINK_HEADERS)
        url, token, _, raw_widgets = open_dashboard(session, link)
        widget = {"query": RSI30_QUERY, "id": raw_widgets[0].get("id")}
        for wanted in (RSI30_CANDLES, RSI30_CANDLES - 5, 20):
            try:
                payload = widget_payload(session, url, token, widget, PRICE_WIDGET_ROWS, wanted)
            except (requests.RequestException, ValueError):
                continue
            if isinstance(payload, dict) and payload.get("groupData"):
                break
        else:
            raise ChartinkError("No 30-minute RSI")
    starts = [t // 1000 for t in (payload.get("metaData") or [{}])[0].get("tradeTimes") or []]
    found = {}
    for group in payload["groupData"]:
        columns = {alias: values for result in group.get("results") or [] for alias, values in result.items()}
        rows = zip(starts, columns.get("close") or [], columns.get("rsi sma") or [])
        found[group.get("name")] = [row for row in rows if all(v is not None and v < NO_VALUE for v in row)]
    return found


@st.cache_data(ttl=50, show_spinner=False)
def fetch_ha_signals(link: str = HA_DASHBOARD) -> dict:
    """The HA entry scans (ha_scan) of each timeframe, as fetch_dashboard returns a dashboard's
    widgets. The dashboard only lends a widget to ask with."""
    with requests.Session() as session:
        session.headers.update(CHARTINK_HEADERS)
        url, token, _, raw_widgets = open_dashboard(session, link)
        widgets = []
        for timeframe, (label, *_) in HA_SCAN_TIMEFRAMES.items():
            for bearish in (False, True):
                query = ha_scan(timeframe, bearish)
                result = {"name": f"{label} HA {'Bearish' if bearish else 'Bullish'} scan", "query": query,
                          "table": None, "as_of": None, "error": None, "prices": False,
                          "timeframe": timeframe, "bearish": bearish}
                try:
                    payload = widget_payload(session, url, token, {"query": query, "id": raw_widgets[0].get("id")},
                                             HA_SCAN_ROWS, 1)
                    result["table"], result["as_of"] = widget_table(query, payload)
                except (requests.RequestException, ValueError, ChartinkError) as exc:
                    result["error"] = str(exc) or type(exc).__name__
                widgets.append(result)
    return {"name": "HA entry scans", "link": url, "widgets": widgets, "fetched_at": datetime.now(IST)}


# ---------------------------------------------------------------------------
# Market reports
# ---------------------------------------------------------------------------
def parse_watchlist(text: str) -> pd.DataFrame:
    """The table of an Active Watchlist report: symbol, strategy, bias, last_trigger, ..."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip().lower().startswith("symbol")), None)
    if start is None:
        return pd.DataFrame(columns=["symbol", "strategy", "bias", "last_trigger"])
    columns = lines[start].split()
    rows = [line.split() for line in lines[start + 1:] if line.strip()]
    return pd.DataFrame([row for row in rows if len(row) == len(columns)], columns=columns)


@st.cache_data(ttl=50, show_spinner=False)
def fetch_watchlists(cash: bool = False) -> tuple[dict[str, pd.DataFrame], list[str]]:
    """Each segment's Active Watchlist from GitHub (the Cash one if `cash`, else the Futures one),
    and messages for any that failed."""
    watchlists, errors = {}, []
    for segment, url in (CASH_WATCHLISTS if cash else WATCHLISTS).items():
        try:
            # A changing query string skips GitHub's ~5 minute raw-file cache.
            response = requests.get(url, params={"t": int(datetime.now().timestamp())}, timeout=15)
            response.raise_for_status()
            watchlists[segment] = parse_watchlist(response.text)
        except requests.RequestException as exc:
            errors.append(f"Could not load the {segment} watchlist: {exc}")
    return watchlists, errors


@st.cache_data(ttl=600, show_spinner=False)
def fetch_volume_profile() -> dict:
    """The volume profile file from GitHub, else the copy beside this page."""
    try:
        # A changing query string skips GitHub's ~5 minute raw-file cache.
        response = requests.get(VOLUME_PROFILE_URL, params={"t": int(datetime.now().timestamp())}, timeout=15)
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError):
        return json.loads(Path(__file__).with_name(VOLUME_PROFILE_FILE).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------
def show_table(table: pd.DataFrame, columns: dict | None = None, link=None, tab: str | None = None,
               delivery_last: bool = False) -> None:
    """A table with each Symbol linked to its chart; `columns`: column_config of some columns, which
    replaces the default one; `link`: symbol -> its chart link, instead of the "Open charts on" choice;
    `tab`: the tab it is on (DM Charts opens the daily chart on every tab, CASH_DM_CHARTS_TF); `delivery_last`: the
    delivery columns after the table's own, not before them."""
    import nse_daily

    own = list(table.columns)
    table = nse_daily.add_delivery(table)  # NSE's delivery % after the Symbol (stock tables only)
    if delivery_last:
        table = table[own + [c for c in table.columns if c not in own]]
    site = st.session_state.get("charts") or DM_CHARTS
    site = site if site in CHART_SITES else MY_LAYOUT  # e.g. TradingView, before DM Charts replaced it
    snapshot = re.search(r"load-snapshot=([\w-]+)", st.session_state.get("snapshot") or DEFAULT_SNAPSHOT)
    config = {
        "Symbol": st.column_config.LinkColumn(
            "Symbol", display_text=r"[?&]symbol=(?:NSE%3A|nse:)?([^&]+)$",
            help="Opens the chart" + (" on Chartink with your indicators" if site == MY_LAYOUT else f" on {site}"),
        ),
        "Chart": st.column_config.LinkColumn(
            "Chart", display_text="📈", width="small",
            help="Opens the stock's daily chart in this app (SMA 8 / 20 / 50, CPR, volume profile levels; end of "
                 "day) in a new browser tab"),
    }
    for column in table.columns[1:]:
        if column == "Chart":
            continue
        if "volume" in column.lower() and "perc" not in column.lower():
            config[column] = st.column_config.NumberColumn(column, format="localized")
        elif pd.api.types.is_float_dtype(table[column]):
            config[column] = st.column_config.NumberColumn(column, format="%.2f")
    config |= {c: v for c, v in nse_daily.COLUMNS.items() if c in table}
    config |= columns or {}
    if link is None and site in (DM_CHARTS, HEATCHARTING):
        link = lambda s: (dm_chart if site == DM_CHARTS else heat_chart)(s, CASH_DM_CHARTS_TF)
    if link is None:
        site_link = CHART_SITES[site]
        link = lambda s: site_link(s, snapshot and snapshot.group(1))
    shown = table.assign(Symbol=table["Symbol"].map(link))
    if "Chart" not in shown:  # this app's chart of the stock (stock_chart_page.py, end of day), after the Symbol
        shown.insert(shown.columns.get_loc("Symbol") + 1, "Chart",
                     table["Symbol"].map(lambda s: f"/chart?stock={quote(str(s), safe='')}&kind=cash"))
    height = min(600, 38 + 35 * len(shown))
    if nse_daily.DELIVERED_TIMES in shown:
        shown = nse_daily.big_delivered(shown.reset_index(drop=True).style)
    st.dataframe(shown, column_config=config, hide_index=True, width="stretch", height=height)


MARKS = {"Bullish": "🟢 Bullish", "Bearish": "🔴 Bearish"}


def chartink_sides(widgets: list[dict]) -> dict[str, dict[str, set[str]]]:
    """symbol -> timeframe -> {"Bullish", "Bearish"}, for every stock on the dashboard."""
    found: dict[str, dict[str, set[str]]] = {}
    for widget in widgets:
        if widget["timeframe"] is None or widget["table"] is None:
            continue
        side = "Bearish" if widget["bearish"] else "Bullish"
        for symbol in widget["table"]["Symbol"]:
            found.setdefault(symbol, {}).setdefault(widget["timeframe"], set()).add(side)
    return found


def timeframe_columns(timeframes: dict[str, set[str]]) -> dict[str, str]:
    """One column per timeframe: "🟢 Bullish", "🔴 Bearish", both, or blank."""
    return {timeframe: " / ".join(MARKS[s] for s in sorted(timeframes.get(timeframe, ()), reverse=True))
            for timeframe in TIMEFRAMES}


def watchlist_matches(widgets: list[dict], watchlists: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Stocks on both the dashboard and a Market reports Active Watchlist."""
    found = chartink_sides(widgets)
    reports: dict[str, list[tuple[str, pd.Series]]] = {}  # symbol -> [(segment, report row)]
    for segment, table in watchlists.items():
        for _, row in table.iterrows():
            if row["symbol"] in found:
                reports.setdefault(row["symbol"], []).append((segment, row))

    rows = []
    for symbol, entries in reports.items():
        biases = {str(row["bias"]).title() for _, row in entries}
        sides = set().union(*found[symbol].values())
        rows.append({
            "Symbol": symbol,
            "Watchlist": ", ".join(segment for segment, _ in entries),
            "Report bias": " / ".join(MARKS.get(b, b) for b in sorted(biases, reverse=True)),
            "Strategy": ", ".join(dict.fromkeys(str(row["strategy"]) for _, row in entries)),
            "Last trigger": max(str(row["last_trigger"]) for _, row in entries),
            "Agrees": "✅ Yes" if biases == sides and len(sides) == 1 else "⚠️ No",
            **timeframe_columns(found[symbol]),
        })
    columns = ["Symbol", "Watchlist", "Report bias", "Strategy", "Last trigger", "Agrees", *TIMEFRAMES]
    table = pd.DataFrame(rows, columns=columns)
    # Stocks where the report and Chartink agree first.
    return table.sort_values(["Agrees", "Symbol"], key=lambda c: c.ne("✅ Yes") if c.name == "Agrees" else c)


def fundamentals_matches(widgets: list[dict], fundamentals: list[dict]) -> pd.DataFrame:
    """Futures stocks (the dashboard's price widgets) with a Chartink signal now that are also on an
    institutional list of the Fundamentals dashboard (the breakout scan alone is not enough): a ✅
    under each list it is on, then its signals. Most institutional lists first."""
    futures = set().union(*(set(w["table"]["Symbol"]) for w in widgets if w["prices"] and w["table"] is not None))
    # The institutional lists, then the breakout scan.
    lists = sorted((w for w in fundamentals if w["table"] is not None), key=lambda w: w["name"] == BREAKOUT_WIDGET)
    found = chartink_sides(widgets)
    rows = []
    for symbol in sorted(futures & set(found)):
        on = {(f"{BREAKOUT_MARK} Breakout" if w["name"] == BREAKOUT_WIDGET else w["name"]):
              "✅" if symbol in set(w["table"]["Symbol"]) else "" for w in lists}
        if any(mark for w, mark in zip(lists, on.values()) if w["name"] != BREAKOUT_WIDGET):
            rows.append({"Symbol": symbol, **on, **timeframe_columns(found[symbol])})
    table = pd.DataFrame(rows)
    if table.empty:
        return table
    institutional = [w["name"] for w in lists if w["name"] != BREAKOUT_WIDGET]
    count = table[institutional].eq("✅").sum(axis=1)
    order = pd.DataFrame({"count": count, "Symbol": table["Symbol"]})
    return table.loc[order.sort_values(["count", "Symbol"], ascending=[False, True]).index]


def common_stocks(widgets: list[dict]) -> pd.DataFrame:
    """Stocks found in two or more timeframes, with bullish or bearish for each."""
    rows = []
    for symbol, timeframes in chartink_sides(widgets).items():
        if len(timeframes) < 2:
            continue
        sides = set().union(*timeframes.values())
        row = {"Symbol": symbol, "Timeframes": len(timeframes),
               "Signal": next(iter(sides)) if len(sides) == 1 else "Mixed"}
        row.update(timeframe_columns(timeframes))
        rows.append(row)
    table = pd.DataFrame(rows, columns=["Symbol", "Timeframes", "Signal", *TIMEFRAMES])
    order = {"Bullish": 0, "Bearish": 1, "Mixed": 2}
    return table.sort_values(["Timeframes", "Signal", "Symbol"], ascending=[False, True, True],
                             key=lambda c: c.map(order) if c.name == "Signal" else c)


def live_dashboard(link: str, refresh: str) -> None:
    """Runs again by itself every `refresh` (see main)."""
    try:
        with st.spinner("Loading the Technical dashboard..."):
            data = fetch_dashboard(link)
    except ChartinkError as exc:
        st.error(f"Technical: {exc}")
        return

    charts_col, refresh_col, button_col = st.columns([2.2, 1, 1], vertical_alignment="bottom")
    with charts_col:
        chart_choice.picker("triggers")
    refresh_col.selectbox("Refresh every", list(REFRESH_CHOICES), key="refresh",
                          on_change=remember, args=("refresh",))
    if st.session_state.refresh != refresh:
        st.rerun()  # the whole page, so the new refresh interval takes effect
    if button_col.button("↻ Refresh now", width="stretch"):
        fetch_dashboard.clear()
        fetch_watchlists.clear()
        st.rerun(scope="fragment")
    st.caption(
        f"Updated {data['fetched_at']:%d %b %Y, %H:%M:%S} IST · refreshes every {refresh}"
    )

    names = ["COMMON", *TIMEFRAMES]
    others = [w for w in data["widgets"] if w["timeframe"] is None and not w["prices"]]
    if others:
        names.append("OTHER")
    # 🔥 DELIVERY and 💼 BIG INVESTORS are on the Pre open page from 23 Dec 2026 (all stocks or F&O only there), not
    # twice; their code here is kept.
    names.insert(1, HA_TREND_TAB)
    names += [VOLUME_PROFILE_TAB, SMA200_TAB]
    # Only the open tab runs (lazy_tabs), and it's in the address bar: a browser refresh comes back to it.
    for tab, timeframe in zip(lazy_tabs.tabs(names, key="view"), names):
        with tab:
            if not tab.open:
                continue
            if timeframe == FIRE_TAB:
                show_on_fire()
                continue
            if timeframe == DEALS_TAB:
                import bulk_deals
                import filings

                deals, inst, stakes, meets = lazy_tabs.tabs(
                    ["Bulk / block deals", "Institutional buying", "5% stakes", "Analyst meetings"], key="investors")
                with deals:
                    if deals.open:
                        bulk_deals.show(key="triggers-deals")
                with inst:
                    if inst.open:
                        import inst_study

                        inst_study.show(key="triggers-inst")
                with stakes:
                    if stakes.open:
                        filings.show_stakes(key="triggers-stakes")
                with meets:
                    if meets.open:
                        filings.show_meets(key="triggers-meets")
                continue
            if timeframe == "COMMON":
                show_common(data["widgets"])
                continue
            if timeframe == "OTHER":
                for widget in others:
                    show_widget("⚪", widget)
                continue
            if timeframe == VOLUME_PROFILE_TAB:
                # The levels table (show_volume_profile) is off this tab from 19 Dec 2026; the Pre open page has it.
                import vp_signals

                vp_signals.show_cash(show_table)
                continue
            if timeframe == SMA200_TAB:
                import sma200

                sma200.show(show_table)
                continue
            if timeframe == HA_TREND_TAB:
                show_ha_trend()
                continue
            for bearish, label in ((False, "🟢 Bullish"), (True, "🔴 Bearish")):
                widgets = [w for w in data["widgets"]
                           if w["timeframe"] == timeframe and w["bearish"] == bearish]
                st.subheader(label)
                if not widgets:
                    hint = ' with "SHORT" in its name' if bearish else ""
                    st.info(f"No {label.split()[1].lower()} {timeframe.lower()} widget on the dashboard. "
                            f"Add one{hint} on the dashboard and it will show here.")
                for widget in widgets:
                    show_widget(None, widget, timeframe)


def spurts(moves: pd.DataFrame) -> pd.DataFrame:
    """nse_daily.oi_trend's table with ⚡ before the Build-up of an OI spurt (OI_SPURT %+ in a day)."""
    import nse_daily

    flag = moves["OI %"].abs() >= nse_daily.OI_SPURT
    return moves.assign(**{"Build-up": [("⚡ " if f else "") + b for f, b in zip(flag, moves["Build-up"])]})


def show_oi_spurts(day: str | None) -> None:
    """⚡ OI spurts: every F&O stock whose futures OI (all months) moved OI_SPURT %+ on `day`, 🔥 or not; the
    biggest first."""
    import nse_daily
    from urllib.parse import quote

    st.subheader(f"⚡ OI spurts: futures OI {nse_daily.OI_SPURT:g}%+ in a day")
    if not day:
        return
    try:
        moves = nse_daily.oi_trend(day)
    except Exception as e:
        st.caption(f"The futures OI couldn't be read from NSE: {e}")
        return
    if moves.empty:
        st.caption("The futures OI couldn't be read from NSE (its F&O file comes out in the evening).")
        return
    hot = moves[moves["OI %"].abs() >= nse_daily.OI_SPURT]
    hot = hot.reindex(hot["OI %"].abs().sort_values(ascending=False).index)
    st.caption(f"{len(hot)} of {len(moves)} F&O stocks on {datetime.fromisoformat(day):%a %d %b %Y} (a usual day's "
               "move is about 1%). New positions in a hurry: the price says which side — ▲ aggressive longs, ▼ "
               "aggressive shorts. Fresh shorts against a 5-day uptrend: the trend is being challenged, or a "
               "squeeze if it holds.")
    if hot.empty:
        return
    hot = hot.rename(columns={"Symbol": "Stock"}).assign(
        Stock=lambda t: t["Stock"].map(lambda s: f"/chart?stock={quote(s, safe='')}&tf=D"))
    st.dataframe(hot, hide_index=True, width="content",
                 column_config={"Stock": st.column_config.LinkColumn("Stock", display_text=r"stock=([^&]+)"),
                                "Price %": st.column_config.NumberColumn("Price %", format="%+.2f%%"),
                                "OI %": st.column_config.NumberColumn("OI %", format="%+.1f%%"),
                                "Trend": st.column_config.TextColumn(f"Trend {nse_daily.TREND_DAYS}D")})


@st.cache_data(ttl=3600, show_spinner=False)
def institution_lists() -> dict[str, list[str]]:
    """Stock -> the short names of the Fundamentals page's institutional lists it is on (they change once a
    quarter). Raises ChartinkError if they can't be read, so that a failure isn't cached."""
    widgets = {w["name"]: w for w in fetch_dashboard(FUNDAMENTALS_DASHBOARD, FUNDAMENTALS_ROWS)["widgets"]}
    out: dict[str, list[str]] = {}
    for name, _, short in FUNDAMENTALS_LEVELS:
        w = widgets.get(name)
        if not w or w["table"] is None:
            raise ChartinkError(f"the list {name} couldn't be read")
        for stock in w["table"]["Symbol"]:
            out.setdefault(stock, []).append(short)
    return out


def deal_names(deals: pd.DataFrame, day: str) -> dict[str, str] | None:
    """Stock -> who bought or sold it in the day's bulk / block deals (nse_daily.deals), biggest first. Each
    client's buys and sells are netted; one that did both about equally (a trading desk) is left out. None if
    the deals are not that day's: NSE lists only its last trading day's."""
    if deals.empty:
        return None
    dates = pd.to_datetime(deals["Date"], format="%d-%b-%Y", errors="coerce").dt.strftime("%Y-%m-%d")
    deals = deals[dates == day]
    if deals.empty:
        return None
    value = deals["Value (₹ cr)"]
    net = (deals.assign(net=value.where(deals["Side"].eq("Buy"), -value), gross=value)
           .groupby(["Symbol", "Client"], as_index=False)[["net", "gross"]].sum())
    net = net[net["net"].abs() > 0.2 * net["gross"]]
    net = net.loc[net["net"].abs().sort_values(ascending=False).index]
    out: dict[str, list[str]] = {}
    for stock, client, v in zip(net["Symbol"], net["Client"], net["net"]):
        out.setdefault(stock, []).append(f"{client} {'bought' if v > 0 else 'sold'} ₹{abs(v):,.1f} cr")
    return {stock: "; ".join(names) for stock, names in out.items()}


def institutions(stocks: pd.Series, day: str) -> tuple[pd.Series, str]:
    """The Institutions column of the 🔥 DELIVERY table, and what to say under it."""
    import nse_daily

    try:
        deals = deal_names(nse_daily.deals(), day)
    except Exception:
        deals = None
    try:
        lists = institution_lists()
    except Exception:
        lists = None
    said = [f"{int(stocks.isin(deals).sum())} of these stocks had a named buyer or seller in that day's bulk / block deals"
            if deals is not None else "⚠️ that day's bulk / block deals couldn't be read",
            f"{int(stocks.isin(lists).sum())} are on the Fundamentals page's FII / DII / mutual fund lists (last "
            "quarter's holdings, not that day's buying)"
            if lists is not None else "⚠️ the Fundamentals page's lists couldn't be read"]
    deals, lists = deals or {}, lists or {}
    column = stocks.map(lambda s: " · ".join(filter(None, [deals.get(s, ""), ", ".join(lists.get(s, []))])))
    return column, (f"Institutions: {'; '.join(said)}. Not every name in a deal is an institution; some are traders "
                    "or brokers.")


def show_on_fire(only: set[str] | None = None, key: str = "fire", what: str = "", oi: bool = False) -> str | None:
    """🔥 DELIVERY tab: every NSE stock whose delivery % on the last trading day was at least 1.5× its 5-day
    average and 40%+ (nse_daily), futures or cash, on a list or not. With only: just those stocks (the Pre open
    page's F&O stocks), named what in the caption. oi: with the futures OI build-up and trend (nse_daily.oi_trend),
    ⚡ on an OI spurt. The day shown (None if NSE couldn't be read)."""
    import nse_daily
    from urllib.parse import quote

    try:
        with st.spinner("Reading NSE's delivery figures..."):
            day, table = nse_daily.on_fire()
    except Exception as e:
        st.error(f"Could not read NSE's delivery figures: {e}")
        return
    if not day:
        st.info("NSE's delivery file could not be read right now.")
        return
    if only is not None:
        table = table[table["Stock"].isin(only)]
    every = len(table)
    least = st.number_input("Min average turnover (₹ crore a day)", min_value=0.0, max_value=1000.0,
                            value=nse_daily.MIN_TURNOVER_CR, step=5.0, key=f"{key}-turnover",
                            help=f"Over the {nse_daily.AVG_DAYS} trading days before; the 🔥 day itself needs at least "
                                 f"half of it, and the price ₹{nse_daily.MIN_PRICE:g}+. 0 shows every stock.")
    if least:
        table = table[(table["Avg turnover"] >= least) & (table["Turnover"] >= least / 2)
                      & (table["Price"] >= nse_daily.MIN_PRICE)]
    try:
        week = nse_daily.weekly(day)[0]
    except Exception:
        week = None
    when = f"{datetime.fromisoformat(day):%a %d %b %Y}" + (f" (week {week})" if week else "")
    st.caption(f"{len(table)} tradeable {what}stocks of the {every} on fire on {when}" if least
               else f"{every} {what}stocks on fire on {when}")
    rules = st.expander("📖 The rules")  # the rules and legends below, closed until opened
    rules.caption(f"Delivery %: the share of the day's traded shares actually delivered (taken home, not squared off "
                  f"the same day). 🔥 Daily: the day's delivery % at least {nse_daily.HOT:g}× its {nse_daily.AVG_DAYS}-day "
               f"average and {nse_daily.HOT_MIN:g}%+. 🔥 Weekly: this week's so far (its days together) at least "
               f"{nse_daily.WEEK_HOT:g}× the {nse_daily.WEEK_AVG} weeks before and {nse_daily.HOT_MIN:g}%+. The day's "
               "highest delivery % first. NSE's figures, published about 9:40 PM. Tap a stock for its chart.")
    try:
        indices = nse_daily.index_delivery(datetime.now(nse_daily.IST).date().isoformat())
    except Exception:
        indices = {}
    if indices:
        cols = st.columns(len(indices) + 2)
        for col, (name, v) in zip(cols, indices.items()):
            col.metric(f"{name} delivery" + (" 🔥" if v["hot"] else ""), f"{v['pct']:.1f}%",
                       delta=f"5D avg {v['avg']:.1f}%" if v["avg"] else None, delta_color="off",
                       help="Its stocks' delivery % weighted by turnover; 🔥 at "
                            f"{nse_daily.INDEX_HOT:g}× its 5-day average")
    if table.empty:
        return day
    try:
        rs = nse_daily.rel_strength(day)
    except Exception:
        rs = pd.DataFrame()
    if not rs.empty:
        table = table.merge(rs.rename(columns={"Symbol": "Stock"}), on="Stock", how="left")
        cols = list(table.columns)
        for c in list(nse_daily.RS_DAYS)[::-1]:
            cols.insert(cols.index("🔥 on") + 1, cols.pop(cols.index(c)))
        table = table[cols]
        rules.caption("RS: relative strength vs NIFTY — the stock's % change minus NIFTY's over 1 week / 1 month, in "
                   "points. + leading the market (buyers stepping in even when NIFTY is weak), − lagging. A 🔥 day "
                   "with RS + is more likely buying; with RS − more likely selling.")
    if oi:
        try:
            moves = nse_daily.oi_trend(day)
        except Exception:
            moves = pd.DataFrame()
        if moves.empty:
            st.caption("The futures OI couldn't be read from NSE (its F&O file comes out in the evening).")
        else:
            table = table.merge(spurts(moves).rename(columns={"Symbol": "Stock"}), on="Stock", how="left")
            cols = list(table.columns)
            for c in ("Price %", "OI %", "Build-up", "Trend")[::-1]:
                cols.insert(cols.index("🔥 on") + 1, cols.pop(cols.index(c)))
            table = table[cols]
            rules.caption(f"Build-up (the day): price and futures OI (all months together) — ▲ ▲ Long build-up, ▼ ▲ Short "
                       f"build-up, ▲ ▼ Short covering, ▼ ▼ Long unwinding (OI flat: under {nse_daily.OI_FLAT:g}%); ⚡ an OI spurt, {nse_daily.OI_SPURT:g}%+ in a day. Trend: the same over "
                       f"{nse_daily.TREND_DAYS} trading days — Strong up / down (new positions behind the move), Weak "
                       "up (covering) / Weak down (unwinding): the move without fresh money, likely to fade.")
    traded = dict(zip(nse_daily.TURNOVERS, nse_daily.turnovers(day)))
    table = table.drop(columns=["Turnover", "Avg turnover"]).assign(  # in ₹ lakh, as on the other stock tables
        **{c: table["Stock"].map(t).astype(float) for c, t in traded.items()})
    table[nse_daily.DELIVERED_TIMES] = table["Stock"].map(nse_daily.delivered_times(day)).astype(float)
    table[nse_daily.DELIVERED_PREV] = table["Stock"].map(nse_daily.delivered_before(day)).astype(float)
    table["Institutions"], note = institutions(table["Stock"], day)
    st.caption(note)
    first = ["Stock", "Price", "Deliv %", nse_daily.DELIVERED_TIMES, nse_daily.DELIVERED_PREV, "Deliv 5D avg", "Traded",
             *nse_daily.TURNOVERS, "Company %", "Institutions"]
    table = table[first + [c for c in table.columns if c not in first]].assign(
        Stock=table["Stock"].map(lambda s: f"/chart?stock={quote(s, safe='')}&tf=D"))
    # Far more volume than usual stands out: that day's high delivery % is real size, not just a quiet day.
    shown = nse_daily.big_delivered(table.style).map(lambda v: "background-color: #bbf7d0; color: #14532d; font-weight: 600"
                            if v > nse_daily.BIG_VOLUME else "", subset=["Volume"])
    st.dataframe(shown, hide_index=True, width="content", height=min(36 * (len(table) + 1) + 3, 800),
                 column_config={"Stock": st.column_config.LinkColumn("Stock", display_text=r"stock=([^&]+)",
                                                                     help="Opens the stock's chart"),
                                "Price": st.column_config.NumberColumn("Price", format="%.2f",
                                                                       help="The day's close"),
                                "Date": st.column_config.TextColumn("Date", help="The 🔥 day, or the 🔥 week for weekly-only"),
                                "🔥 on": st.column_config.TextColumn("🔥 on", help="Daily, Weekly or Both"),
                                "Deliv %": st.column_config.NumberColumn("Day deliv %", format="%.1f%%"),
                                "Deliv 5D avg": st.column_config.NumberColumn(
                                    "5D avg deliv %", format="%.1f%%",
                                    help=f"The {nse_daily.AVG_DAYS} trading days before"),
                                "Traded": st.column_config.NumberColumn(
                                    "Volume (lakh)", format="%.2f", help="All the shares traded that day, in lakh"),
                                **{c: nse_daily.COLUMNS[c] for c in (nse_daily.DELIVERED_TIMES, nse_daily.DELIVERED_PREV,
                                                                     *nse_daily.TURNOVERS)},
                                "Delivered": st.column_config.NumberColumn(
                                    "Shares delivered (lakh)", format="%.2f",
                                    help="The shares taken home that day, in lakh"),
                                "Delivered 5D avg": st.column_config.NumberColumn(
                                    "5D avg delivered (lakh)", format="%.2f",
                                    help=f"The average day's over the {nse_daily.AVG_DAYS} trading days before"),
                                "Company %": st.column_config.NumberColumn(
                                    "% of company delivered", format="%.3f%%",
                                    help="That day's delivered shares out of all the company's shares, the "
                                         "promoters' included"),
                                "Institutions": st.column_config.TextColumn(
                                    "Institutions", width="medium",
                                    help="Who bought or sold in that day's bulk / block deals (net), then the "
                                         "Fundamentals lists it is on: grow = raising their holding, new = a new "
                                         "interest. A clue, not proof of who took the delivery"),
                                "Week %": st.column_config.NumberColumn("Week deliv %", format="%.1f%%",
                                                                        help="This week so far, its days together"),
                                "4W avg": st.column_config.NumberColumn("4W avg", format="%.1f%%",
                                                                        help="The 4 weeks before"),
                                "Trade size": st.column_config.NumberColumn(
                                    "Trade size vs 5D", format="%.2f×",
                                    help="The day's average trade (turnover ÷ number of trades) against the "
                                         f"{nse_daily.AVG_DAYS} trading days before: 1.5×+ = bigger players than usual. "
                                         "Context only: in the Oct 2024 - Dec 2026 backtest it had no tradeable edge"),
                                "Volume": st.column_config.NumberColumn(
                                    "Volume vs 5D", format="%.2f×",
                                    help=f"The day's turnover against the {nse_daily.AVG_DAYS} trading days before. Under "
                                         "1× the day was quiet: delivery % can be high just because intraday traders "
                                         f"stayed away. Green: more than {nse_daily.BIG_VOLUME:g}×"),
                                **{c: st.column_config.NumberColumn(
                                    c, format="%+.1f",
                                    help=f"% change over {n} trading days minus NIFTY's, in points")
                                   for c, n in nse_daily.RS_DAYS.items()},
                                "Price %": st.column_config.NumberColumn("Price %", format="%+.2f%%",
                                                                         help="The day's change (cash close)"),
                                "OI %": st.column_config.NumberColumn("OI %", format="%+.1f%%",
                                                                      help="The day's futures OI change, all months"),
                                "Build-up": st.column_config.TextColumn("Build-up", help="The day's price and OI"),
                                "Trend": st.column_config.TextColumn(
                                    f"Trend {nse_daily.TREND_DAYS}D",
                                    help=f"Price and OI over {nse_daily.TREND_DAYS} trading days")})
    return day


def show_common(widgets: list[dict]) -> None:
    """COMMON tab: futures stocks on the Fundamentals lists, stocks on the Cash Active Watchlist,
    then stocks across timeframes per strategy."""
    st.subheader("🔗 Common between Technical Triggers and Fundamentals")
    try:
        fundamentals = fetch_dashboard(FUNDAMENTALS_DASHBOARD, FUNDAMENTALS_ROWS)["widgets"]
    except ChartinkError as exc:
        st.error(f"Technical (Fundamentals dashboard): {exc}")
    else:
        matches = fundamentals_matches(widgets, fundamentals)
        st.caption(f"{len(matches)} futures stock(s) with a Technical trigger now that are also on an institutional "
                   "list of the Fundamentals page (the breakout scan alone does not count), in one table per list, "
                   "strongest first: each stock under the strongest list it is on, with a ✅ under every list it is on.")
        placed = pd.Series(False, index=matches.index)
        # Short, narrow ✅ columns, the full list name on hover, so that the whole table fits.
        ticks = {name: st.column_config.TextColumn(short, help=name, width="small")
                 for name, _, short in FUNDAMENTALS_LEVELS}
        ticks[f"{BREAKOUT_MARK} Breakout"] = st.column_config.TextColumn(
            f"{BREAKOUT_MARK} Brk", help=f"{BREAKOUT_WIDGET} (weekly breakout scan)", width="small")
        for name, title, _ in FUNDAMENTALS_LEVELS:
            here = ~placed & (matches[name].eq("✅") if name in matches else False)
            placed |= here
            st.markdown(f"**{title}** · {int(here.sum())} stock(s)")
            if here.any():
                show_table(matches[here], ticks)
            else:
                st.info("None right now.")
        # A list renamed on Chartink (not in FUNDAMENTALS_LEVELS) still shows, last.
        if (~placed).any():
            st.markdown(f"**Other lists** · {int((~placed).sum())} stock(s)")
            show_table(matches[~placed], ticks)

    show_vp_common(widgets)
    st.subheader("🔗 Common between Technical and CASH")
    watchlists, errors = fetch_watchlists(cash=True)
    for error in errors:
        st.warning(error)
    matches = watchlist_matches(widgets, watchlists)
    st.caption(f"{len(matches)} stock(s) on the Technical dashboard that are also on the Active Watchlist of the "
               "Cash Market reports. Agrees: the report's bias matches every Technical signal.")
    if matches.empty:
        st.info("No stock is on both the Technical dashboard and the Cash Active Watchlist right now.")
    else:
        show_table(matches)

    show_common_triggers("🔁 Common RSI triggers across Technical timeframes", widgets)
    try:
        ha_widgets = fetch_dashboard(HA_DASHBOARD)["widgets"]
    except ChartinkError as exc:
        st.error(f"Technical (Heikin Ashi dashboard): {exc}")
        return
    show_common_triggers("🔁 Common Heikin Ashi triggers across Technical timeframes", ha_widgets)


# "Common between Volume Profile triggers and CASH": the Pre open VP RULES (pre_open_page.vp_break) on the Daily
# timeframe, against the Technical triggers of these tabs only.
VP_COMMON_TABS = ("DAILY", "WEEKLY")


@st.cache_data(ttl=15 * 60, show_spinner=False)
def vp_rule_triggers(back: int, hour: str) -> pd.DataFrame:
    """The F&O stocks' Daily VP RULES triggers on one of the last `back` finished daily candles: {Symbol, VP
    signal, VP rule, VP level, Close, Crossed}, a row per stock and side (`hour` only renews the cache)."""
    import dhan_data
    import pre_open as po
    import pre_open_page as pp
    profile, ids = pp.profile_rows(), po.stock_ids()
    df = pd.DataFrame({"Stock": [s for s in ids if s in profile]})
    new = pp.todays_bars(df, "D", ids) or {}
    now, rows = datetime.now(dhan_data.IST), []
    for stock in df["Stock"]:
        for bull in (True, False):
            try:
                got = pp.vp_break(stock, ids[stock], "D", profile[stock], now, new.get(stock, []), back, bull)
            except dhan_data.DhanError:
                continue
            if got:
                rows.append({"Symbol": stock, "VP signal": MARKS["Bullish" if bull else "Bearish"],
                             "VP rule": got["Rule"],
                             "VP level": got.get("Crossed above") or got.get("Crossed below") or "",
                             "Level": got["Level"], "Close": got["Close"], "Crossed": got["Crossed"]})
    return pd.DataFrame(rows, columns=["Symbol", "VP signal", "VP rule", "VP level", "Level", "Close", "Crossed"])


def show_vp_common(widgets: list[dict]) -> None:
    """Stocks with a Daily VP RULES trigger (Pre open page) that also have a Technical trigger on the DAILY or
    WEEKLY tab; Agrees: the VP side is the same as every one of those Technical signals."""
    st.subheader("🔗 Common between Volume Profile triggers and CASH")
    back = int(st.number_input("VP trigger in the last N daily candles", 1, 10, 1, key="vp-common-n"))
    try:
        with st.spinner("Reading the Daily VP RULES triggers..."):
            vp = vp_rule_triggers(back, datetime.now().strftime("%Y-%m-%d %H"))
    except Exception as exc:  # the volume profile file or Dhan
        st.error(f"Volume Profile triggers: {exc}")
        return
    found = {symbol: {tf: sides for tf, sides in tfs.items() if tf in VP_COMMON_TABS}
             for symbol, tfs in chartink_sides(widgets).items()}
    rows = []
    for _, row in vp.iterrows():
        tech = found.get(row["Symbol"]) or {}
        if not tech:
            continue
        sides = set().union(*tech.values())
        side = "Bullish" if row["VP signal"] == MARKS["Bullish"] else "Bearish"
        rows.append({**row.to_dict(), "Agrees": "✅ Yes" if sides == {side} else "⚠️ No",
                     **{tf: " / ".join(MARKS[s] for s in sorted(tech.get(tf, ()), reverse=True))
                        for tf in VP_COMMON_TABS}})
    table = pd.DataFrame(rows, columns=[*vp.columns, "Agrees", *VP_COMMON_TABS])
    st.caption(f"{len(table)} stock(s) with a Daily VP RULES trigger (Pre open page: value area break, 3M / 6M / 1Y "
               f"cross or strong HA; one of the last {back} daily candles) that are also on the Technical "
               f"{' or '.join(VP_COMMON_TABS)} tab. Agrees: the VP side matches every one of those Technical signals.")
    if table.empty:
        st.info("No stock has both a Daily VP trigger and a Daily / Weekly Technical trigger right now.")
    else:
        show_table(table.sort_values(["Agrees", "VP signal", "Symbol"], key=lambda c: c.ne("✅ Yes")
                                     if c.name == "Agrees" else c))


def show_common_triggers(title: str, widgets: list[dict]) -> None:
    """One strategy's stocks found in two or more timeframes."""
    st.subheader(title)
    common = common_stocks(widgets)
    st.caption(f"{len(common)} stock(s) found in two or more timeframes")
    if common.empty:
        st.info("No stock is in more than one timeframe right now.")
    else:
        show_table(common)


def nearest_levels(table: pd.DataFrame, periods: list[str]) -> pd.DataFrame:
    """The table with, after Close, the nearest POC / VAH / VAL of `periods` above the close ("▲ Nearest":
    "Monthly VAH 1250.00", "▲ %": how far up) and below it ("▼ Nearest", "▼ %", how far down); past every
    value area the periods' high (low), the end of the low volume zone; past that "above high"."""
    labels = {"POC": "POC", "VAH": "VAH", "VAL": "VAL", "LV top": "High", "LV bottom": "Low"}
    names = {f"{p} {lv}": f"{p} {label}" for p in periods for lv, label in labels.items() if f"{p} {lv}" in table.columns}

    def near(row, up):
        past = lambda v: pd.notna(v) and (v > row["Close"] if up else v < row["Close"])
        # The value area levels first; the highs / lows only when the close is past all of them.
        found = ([(row[n], label) for n, label in names.items() if not label.endswith(("High", "Low")) and past(row[n])]
                 or [(row[n], label) for n, label in names.items() if past(row[n])])
        if not found:
            return ("above high" if up else "below low"), float("nan")
        value, name = min(found) if up else max(found)
        return f"{name} {value:.2f}", round(abs(value / row["Close"] - 1) * 100, 2)

    table = table.copy()
    at = table.columns.get_loc("Close") + 1
    for i, (mark, up) in enumerate((("▲", True), ("▼", False))):
        found = table.apply(lambda r: near(r, up), axis=1, result_type="expand") if len(table) else None
        table.insert(at + 2 * i, f"{mark} Nearest", found[0] if found is not None else [])
        table.insert(at + 2 * i + 1, f"{mark} %", found[1] if found is not None else [])
    return table


def show_volume_profile(widgets: list[dict], symbols=None, key: str = "volume_profile", link=None,
                        nearest: bool = False) -> None:
    """VOLUME PROFILE tab: POC, VAH, VAL and the low volume zones of each futures stock, over each period.
    With `symbols` (the Pre open page's tab) only those stocks, without the "Dashboard stocks only" switch;
    `key`: the widgets' keys; `link`: symbol -> chart link (show_table); `nearest`: the nearest level above
    and below the close (nearest_levels)."""
    try:
        levels = fetch_volume_profile()
    except (OSError, ValueError) as exc:
        st.error(f"Could not load the volume profile levels: {exc}")
        return
    periods_col, stocks_col = st.columns([3, 1], vertical_alignment="bottom")
    periods = periods_col.multiselect("Periods", VOLUME_PROFILE_PERIODS, default=VOLUME_PROFILE_PERIODS[:5],
                                      key=f"{key}_periods")
    table = pd.DataFrame(levels["stocks"])
    if symbols is not None:
        table = table[table["Symbol"].isin(set(symbols))]
    elif stocks_col.toggle("Dashboard stocks only", key=f"{key}_dashboard"):
        table = table[table["Symbol"].isin(chartink_sides(widgets))]
    dates = " · ".join(f"{period}: {pd.Timestamp(first):%d %b %Y} to {pd.Timestamp(last):%d %b %Y}"
                       for period, (first, last) in levels["periods"].items())
    st.caption(f"{len(table)} stock(s) · worked out {levels['generated']} IST · {dates}")
    # A file from before the low volume zones or 2Y were added has no such columns.
    columns = ["Symbol", "Close", *(f"{period} {level}" for period in periods
                                    for level in ("POC", "VAH", "VAL", "LV top", "LV bottom")
                                    if f"{period} {level}" in table.columns)]
    if table.empty:
        st.info("None of the dashboard's stocks has levels." if symbols is None else "None of these stocks has levels.")
    elif nearest:
        shown = nearest_levels(table[columns], periods)
        show_table(shown, {c: st.column_config.NumberColumn(c, format="%.2f%%", help=f"How far {word} the close")
                           for c, word in (("▲ %", "above"), ("▼ %", "below"))}, link=link)
    else:
        show_table(table[columns], link=link)
    with st.expander("📖 How to read it"):
        st.caption("POC: the price with the most volume. VAH and VAL: the top and bottom of the 70% of volume around it. "
                   "Low volume zones, outside the value area: from the VAH up to LV top (the period's high) and from the "
                   "VAL down to LV bottom (its low). "
                   "Weekly and Monthly are the last finished week and month; 3M, 6M, 1Y and 2Y are rolling, up to the last "
                   "close. From 15-minute bars (60-minute before the last 60 days), in bins of 0.25% of the price, "
                   "with each bar's volume spread evenly over its range. Cash stock on NSE, so a futures chart sits apart "
                   "by the premium. A blank means too little history for the period, as after a listing or demerger."
                   + (" ▲ / ▼ Nearest: the closest POC, VAH or VAL of the chosen periods above / below the close, and how "
                      "far in %." if nearest else ""))


def show_ha_trend() -> None:
    """HA TREND tab: the F&O stocks whose Daily or Weekly Heikin Ashi trend just turned, then every one
    with a strong Heikin Ashi candle on 2H, 4H, Daily or Weekly."""
    try:
        with st.spinner("Loading the Heikin Ashi candles (Technical)..."):
            found = cached_ha_trend()
    except (requests.RequestException, ValueError, ChartinkError) as exc:
        st.error(f"Could not load the Heikin Ashi candles: {exc}")
        return
    for timeframe, got in found.items():
        if got["error"]:
            st.warning(f"No {HA_TREND_NAMES[timeframe]} candles: {got['error']}")
    table, turned, read = ha_trend_table(found, datetime.now(IST))

    st.subheader("🆕 Just turned on Daily / Weekly")
    st.caption(f"The first strong HA candle of a new colour: the Daily candle of {read.get('DAILY', '-')}, the "
               f"Weekly candle of the {read.get('WEEKLY', '-')}. Today's Daily candle counts from 3:30 PM, this "
               "week's Weekly candle from Friday 3:30 PM. After: the run of the other colour it ended.")
    if turned.empty:
        st.info("No stock turned on its last Daily or Weekly candle.")
    else:
        show_table(turned)

    st.subheader("All trends")
    side_col, aligned_col = st.columns([2, 1], vertical_alignment="bottom")
    side = side_col.segmented_control("Show", ["All", "Bullish", "Bearish"], default="All", key="ha_trend_side") or "All"
    least = aligned_col.selectbox("Aligned on at least", [1, 2, 3, 4], index=0, key="ha_trend_least",
                                  format_func=lambda n: f"{n} timeframe{'s' if n > 1 else ''}")
    names = list(HA_TREND_NAMES.values())
    marks = table[names]
    bulls, bears = marks.eq(MARKS["Bullish"]).sum(axis=1), marks.eq(MARKS["Bearish"]).sum(axis=1)
    if side == "Bullish":
        keep = (bulls >= least) & (bears == 0)
    elif side == "Bearish":
        keep = (bears >= least) & (bulls == 0)
    else:
        keep = (bulls >= least) | (bears >= least)
    shown = table[keep]
    candles = " · ".join(f"{HA_TREND_NAMES[tf]}: {read[tf]}" for tf in HA_TREND_COLUMNS if tf in read)
    st.caption(f"{len(shown)} stock(s) · {int((bulls[keep] > 0).sum())} with a bullish, "
               f"{int((bears[keep] > 0).sum())} with a bearish timeframe · candles read: {candles}")
    if shown.empty:
        st.info("No stock matches.")
    else:
        show_table(shown)
    with st.expander("📖 The rules"):
        st.caption("Bullish 🟢: a green Heikin Ashi candle with no lower wick (HA low = HA open). Bearish 🔴: a red one "
                   "with no upper wick (HA high = HA open). A blank: neither, as a candle with wicks on both sides. 2H and "
                   "4H read the running candle, so they can change before it closes; Daily and Weekly the last finished "
                   "candle (today's after 3:30 PM, this week's after Friday 3:30 PM). Daily since / Weekly since: the "
                   f"candles of that colour in a row so far, 1 the first (a {HA_TREND_HISTORY} may be more). Bullish or "
                   "Bearish with a side chosen: only stocks with none the other way. F&O stocks, NIFTY and BANKNIFTY, "
                   "from Technical.")


@st.cache_data(ttl=50, show_spinner=False)
def cached_ha_trend() -> dict[str, dict]:
    return fetch_ha_trend()


def show_widget(icon: str | None, widget: dict, tab: str | None = None) -> None:
    """One widget's results: its name, stock count and data time, then the table."""
    if icon:
        st.subheader(f"{icon} {widget['name']}")
    if widget["error"]:
        st.error(f"Could not load {widget['name']}: {widget['error']}")
        return
    table = widget["table"]
    as_of = f" · data as of {widget['as_of']:%d %b, %H:%M} IST" if widget["as_of"] else ""
    st.caption(f"{widget['name']} · {len(table)} stock(s){as_of}")
    if table.empty:
        st.info("No stocks match this scan right now.")
    else:
        show_table(table, tab=tab)


def main() -> None:
    st.set_page_config(page_title="Technical Triggers", page_icon="📊", layout="wide",
                       initial_sidebar_state="collapsed")
    st.session_state.setdefault("snapshot", DEFAULT_SNAPSHOT)
    st.sidebar.text_input(f'Chart snapshot link (for "{MY_LAYOUT}")', key="snapshot",
                          on_change=remember, args=("snapshot",))
    st.sidebar.caption("On a chart with your indicators, click Share and paste the link here.")
    st.session_state.setdefault("refresh", DEFAULT_REFRESH)
    refresh = st.session_state.refresh
    st.fragment(live_dashboard, run_every=REFRESH_CHOICES[refresh])(DEFAULT_DASHBOARD, refresh)


if __name__ == "__main__":
    main()
