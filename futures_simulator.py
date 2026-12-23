"""
Futures Trade Simulator
=======================

Paper trading for NSE futures. Shown as the "Futures simulator" page of report_app.py.

  * Signals     the widgets of the Chartink dashboard (chartink_dashboard.py) of a
                2H timeframe (SIM_TIMEFRAMES), agreeing when on a list of the Fundamentals
                dashboard; executed at the latest price or at the open of the
                candle the signal is on
  * Order form  buy or sell, lots from futures stocks.csv, SL, target, trailing SL
  * Positions   entry price, latest price and unrealized P&L
  * EOD         intraday positions are squared off at 3:15 PM IST
  * Ledger      statutory charges, net P&L, win rate and the trade log

Prices are not streamed. An order is entered at the latest price, or at a price
typed in. Latest prices come from the price-list widgets of the Chartink dashboard
("Futures stocks below 325"...), else from Yahoo Finance. The 5-minute bars that
settlement replays come from the 5-minute Open, High, Low and Close columns of the
same widgets (about the last 4 sessions), else from Yahoo Finance. Open positions are checked whenever the page opens, on
"Refresh prices" and on "Run EOD settlement": the 5-minute bars since each entry
are replayed, so a trade that touched its SL, trailing SL or target closes at that
level, and one still open at 3:15 PM closes at the 3:15 PM price. "Run EOD
settlement" also closes, at the latest price, positions whose session is not over.

Positions, capital and trade history are kept in the browser (localStorage): they
survive a refresh, but each browser has its own account. Closed trades are also saved
to GitHub and added to the trade log of every browser, so the ledger is the same on each.
"""

from __future__ import annotations

import base64
import calendar
import importlib
import json
import time as clock
import math
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import requests
import streamlit as st

import chartink_dashboard

# Streamlit Cloud keeps imported modules in memory when it pulls new code, so a
# chartink_dashboard.py changed since the server started is reloaded here.
if Path(chartink_dashboard.__file__).stat().st_mtime > getattr(chartink_dashboard, "_loaded_at", 0):
    chartink_dashboard = importlib.reload(chartink_dashboard)
    chartink_dashboard._loaded_at = Path(chartink_dashboard.__file__).stat().st_mtime

from chartink_dashboard import (CHART_SITES, CHARTINK_HEADERS, DEFAULT_DASHBOARD, DEFAULT_SNAPSHOT, FUNDAMENTALS_DASHBOARD,
                                FUNDAMENTALS_ROWS, HA_DASHBOARD, IST, MY_LAYOUT, TIMEFRAMES, ChartinkError,
                                fetch_dashboard, fetch_ha_candles, fetch_ha_signals, fetch_ha_tf_candles, fetch_rsi30, fetch_price_bars,
                                fetch_volume_profile, fetch_vp_candles, fetch_watchlists)

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
FUTURES_CSV = Path(__file__).with_name("futures stocks.csv")
# Futures symbol of the index rows of the CSV, which hold Yahoo symbols.
INDEX_SYMBOLS = {
    "^NSEI": "NIFTY", "^NSEBANK": "BANKNIFTY",
    "NIFTY_FIN_SERVICE.NS": "FINNIFTY", "NIFTY_MID_SELECT.NS": "MIDCPNIFTY",
}
START_CAPITAL = 1_000_000
MARGIN_RATE = 0.20          # required margin, as a share of turnover
AUTO_SL_PCT = 1.5           # stop loss and target of auto-executed signals
AUTO_TP_PCT = 3.0
# A position kept going past its target with no trailing SL amounts of its own trails
# this far behind the price, in jump steps of AUTO_STEP_PCT (of the entry price).
AUTO_TRAIL_PCT = 1.5
AUTO_STEP_PCT = 0.5
DEFAULT_TIMEFRAME = "2 HOUR"  # tab name in chartink_dashboard.TIMEFRAMES
# The timeframes the simulator shows and trades signals of (as the Auto trader, TRADED_TIMEFRAMES).
SIM_TIMEFRAMES = ("2 HOUR",)
# Candle length in minutes of the intraday timeframes; candles start at 9:15 AM.
CANDLE_MINUTES = {"2 HOUR": 120, "4 HOUR": 240}
# How a position exits (its "style"):
#   eod    SL and target (or kept going past it with a trailing SL), squared off at 3:15 PM
#   trail  held overnight: SL until the target, then a trailing SL from there
#   rsi    held overnight: exits when the RSI of its timeframe crosses back (below 60 for
#          a long, above 40 for a short: the "RSI crossed" widgets), or at its SL
# Held positions close at 3:15 PM on the futures expiry day.
STYLES = {"eod": "EOD 3:15 PM", "trail": "Hold · trail", "rsi": "Hold · RSI exit"}
HELD = ("trail", "rsi", "ha", "ha_green", "sma8", "sma20")
# Profit lock (a position's "protect": {"atr", "cost", "since"}; the Auto trader's RSI positions, see replay):
# once the price has moved in favour by PROTECT_TRIGGER_R x the first risk (entry to SL), or by
# PROTECT_TRIGGER_ATR x the daily ATR if that is less, the SL goes to the entry plus the charges ("cost",
# per unit), then trails PROTECT_TRAIL_ATR x the daily ATR behind the best price since; never back.
# Tried on the RSI trades of Oct-Nov 2026 (24 Nov): at 1R, 104 losers saved but Rs 2L of winners cut
# short; at 1.5R, 38 saved and the total up Rs 0.7L; at 2R, 16 saved, up Rs 0.9L.
PROTECT_TRIGGER_R = 1.5
PROTECT_TRIGGER_ATR = math.inf  # no ATR trigger
PROTECT_TRAIL_ATR = 2.5
# The Auto trader's SMA exits: held until a finished 2H candle closes past the SMA of this many
# 2H closes (below for a long, above for a short), at that close (auto_trader.sma_exit), for RSI 4H,
# RSI Daily and RSI Weekly too.
SMA_EXITS = {"sma8": 8, "sma20": 20}
# The Auto trader's strategies and their exit styles. Only it trades Heikin Ashi, with one
# more style: held until the running candle of its timeframe goes past the previous HA
# candle's low (long) or high (short), or at its SL (auto_trader.ha_exit). Not in STYLES,
# which is what the simulator offers.
# ha_green is the same with the last green HA candle's low (long) or last red one's high (short): no
# longer traded (it nearly always exited with "ha"), kept so the positions open in it still close.
BOT_STYLES = {**STYLES, "ha": "Hold · HA exit", "ha_green": "Hold · HA green/red exit",
              "atr": "Intraday · 1.1 ATR trail, doji", "vp": "Intraday · ATR trail, VP target, doji, EMA 8",
              "vp_trail": "Intraday · ATR trail, 1.5% trail past VP target, doji, EMA 8",
              "ha_pure": "Hold · 30m candle trail, doji exit", "ha_brk": "Hold · HA candle trail",
              "ha_brk_idx": "Intraday · HA candle trail",
              "opt_ha": "Intraday · option, previous candle low trail",  # OPT ATM HA (opt_atm.py)
              "ha_wk": "Hold · 30m SMA 8 pullback, 30m trail", "sma8": "Hold · 2H SMA 8 exit", "sma20": "Hold · 2H SMA 20 exit"}
# HA MTF: the HA signals of 2H, 4H and Daily, held until the HA exit of the highest
# timeframe that matched (auto_trader.py, enter_signals).
# HA IDX: Heikin Ashi on NIFTY and BANKNIFTY 15-minute candles with an ATR trailing SL (ha_index.py);
# HA IDX PURE the same without the SMA trend filter. HA BRK 2H / 4H / Daily and HA IDX BRK: the HA
# breakout, SL trailed to the previous HA candle's low / high (ha_break.py).
# HA VP: Heikin Ashi on the stocks' 2H candles, ATR trailing SL, volume profile target, HA doji and EMA 8 exits
# (ha_vp.py). HA and HA MTF take no new trades: kept so their trades still show and their
# open positions still close.
# RSI 4H, RSI Daily and RSI Weekly: entered on the RSI signals of those timeframes, then traded as RSI (2H SL and exits).
SYSTEMS = {"RSI": ("trail",), "RSI 4H": ("trail",),
           "RSI Daily": ("trail",), "RSI Weekly": ("trail", "sma8", "sma20"), "HA": ("eod", "trail", "ha"), "HA MTF": ("ha",), "HA IDX": ("atr",), "HA IDX PURE": ("atr",),
           "HA PURE 2H": ("ha_pure",), "HA PURE 4H": ("ha_pure",), "HA PURE Daily": ("ha_pure",),
           "HA BRK 2H": ("ha_brk",), "HA BRK 4H": ("ha_brk",), "HA BRK Daily": ("ha_brk",), "HA IDX BRK": ("ha_brk_idx",),
           "HA WK BRK": ("ha_wk",),
           "HA VP": ("vp",), "HA VP TRAIL": ("vp_trail",)}
HA_EXITS = ("ha", "ha_green")
# Styles a strategy no longer trades: their open positions still close by their rules and
# their past trades still show. RSI's EOD and RSI exit gave way to the SMA exits; on 24 Nov 2026
# RSI 2H, 4H and Daily kept only Hold · trail (the SMA 8 / 20 exits lost money).
RETIRED_STYLES = {"RSI": ("eod", "rsi", "sma8", "sma20"), "RSI 4H": ("sma8", "sma20"), "RSI Daily": ("sma8", "sma20")}
# The "RSI crossed" widgets list a stock when its RSI on any timeframe crossed the level;
# their column of each timeframe's RSI tells if the trade's own one is past it.
RSI_EXITS = {"BUY": (r"rsi crossed below", 60), "SELL": (r"rsi crossed above", 40)}
RSI_COLUMNS = {"2 HOUR": r"^2 ?h", "4 HOUR": r"^4 ?h", "DAILY": r"^da", "WEEKLY": r"^we"}
SESSION_OPEN = time(9, 15)
SQUARE_OFF = time(15, 15)
# Estimated statutory charges on NSE futures, as a share of turnover.
CHARGES = {
    "brokerage_per_order": 20.0,  # ₹20 or 0.03% per executed order, whichever is lower
    "brokerage_rate": 0.0003,
    "stt_sell": 0.0005,           # STT on the sell side, 0.05% from 1 April 2026
    "exchange": 0.0000173,        # NSE transaction charges, both sides
    "sebi": 0.000001,             # ₹10 per crore, both sides
    "stamp_buy": 0.00002,         # stamp duty on the buy side
    "gst": 0.18,                  # on brokerage, exchange and SEBI charges
}

# Files the Auto trader (auto_trader.py) keeps on its branch, read through the GitHub API:
# raw.githubusercontent.com serves them up to 5 minutes old.
DATA_URL = "https://api.github.com/repos/SHANKARNBHAT/Report_Messenger_Claude/contents/{}?ref=auto-trader-data"
# The simulator's closed trades are saved there too, by the month they closed in (needs
# the GITHUB_TOKEN secret with Contents: read and write); retried at most this often.
SAVE_RETRY = 300  # seconds
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}"
BAR_SECONDS = 300  # 5-minute bars
KEY = "futures_simulator"
RESULT = "_futures_simulator_result"


# ---------------------------------------------------------------------------
# Instruments and prices
# ---------------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def _load_instruments(modified: float) -> list[dict]:
    """NSE futures from futures stocks.csv: symbol, name, lot size and Yahoo symbol.

    `modified` is the file's timestamp, so an updated CSV is read again."""
    table = pd.read_csv(FUTURES_CSV).drop_duplicates("Symbol")
    rows = []
    for _, row in table.iterrows():
        yahoo = str(row["Symbol"]).strip()
        if "=" in yahoo:  # MCX commodities, priced in US dollars on Yahoo
            continue
        symbol = INDEX_SYMBOLS.get(yahoo, yahoo)
        if yahoo not in INDEX_SYMBOLS and not yahoo.startswith("^"):
            yahoo += ".NS"
        rows.append({"symbol": symbol, "name": str(row["Stock Name"]).strip(),
                     "lot": int(row["Lot size"]), "yahoo": yahoo})
    return sorted(rows, key=lambda r: r["symbol"])


def load_instruments() -> list[dict]:
    return _load_instruments(FUTURES_CSV.stat().st_mtime)


# Only F&O stocks whose daily ATR covers more than atr_strikes_above() option strike intervals are
# traded (here and by the auto trader). The indices are always kept. The ratio is set and saved
# on the F&O ATR page, in SETTINGS on the Auto trader's branch; ATR_STRIKES_DEFAULT until then.
ATR_STRIKES_DEFAULT = 3.5
SETTINGS = "settings.json"
# The auto trader's GitHub job checks the Auto trader's branch out here; the app reads it through the API.
LOCAL_SETTINGS = Path(__file__).resolve().parent / "data" / SETTINGS


@st.cache_data(ttl=60, show_spinner=False)
def atr_strikes_above() -> float:
    """The saved ATR ÷ strike interval ratio stocks must be above to be traded."""
    try:
        if LOCAL_SETTINGS.exists():
            saved = json.loads(LOCAL_SETTINGS.read_text(encoding="utf-8"))
        else:
            response = data_file(SETTINGS)
            if not response.ok:  # 404: never saved
                return ATR_STRIKES_DEFAULT
            saved = response.json()
        return float(saved["atr_strikes_above"])
    except (OSError, ValueError, KeyError, TypeError, requests.RequestException):
        return ATR_STRIKES_DEFAULT


def save_atr_strikes_above(ratio: float) -> str | None:
    """Save the ratio to SETTINGS on the Auto trader's branch (keeping its other settings).
    Returns an error message, or None when saved."""
    error = save_setting("atr_strikes_above", float(ratio), f"F&O ATR: trade stocks with ATR above {ratio:g} strikes")
    if error is None:
        atr_strikes_above.clear()
    return error


@st.cache_data(ttl=60, show_spinner=False)
def settings() -> dict:
    """All of SETTINGS (the data branch checkout's copy in a GitHub job, else GitHub's); {} if never saved."""
    try:
        if LOCAL_SETTINGS.exists():
            return json.loads(LOCAL_SETTINGS.read_text(encoding="utf-8"))
        response = data_file(SETTINGS)
        return response.json() if response.ok else {}
    except (OSError, ValueError, requests.RequestException):
        return {}


def save_setting(key: str, value, message: str) -> str | None:
    """Save one setting to SETTINGS on the Auto trader's branch, keeping the others. An error message, or None."""
    url = DATA_URL.format(SETTINGS).split("?")[0]
    for _ in range(3):  # the file can change between reading and writing it
        try:
            found = requests.get(url, params={"ref": "auto-trader-data"}, headers=github_headers(raw=False),
                                 timeout=15)
            sha, saved = None, {}
            if found.ok:
                sha = found.json()["sha"]
                saved = data_file(SETTINGS).json()
            elif found.status_code != 404:
                return f"GitHub answered {found.status_code}: {found.json().get('message', found.text)}"
            saved[key] = value
            body = {"message": message,
                    "branch": "auto-trader-data",
                    "content": base64.b64encode(json.dumps(saved, indent=1).encode()).decode()}
            if sha:
                body["sha"] = sha
            put = requests.put(url, json=body, headers=github_headers(raw=False), timeout=15)
        except (requests.RequestException, ValueError, KeyError) as exc:
            return f"Could not reach GitHub: {exc}"
        if put.ok:
            settings.clear()
            return None
        if put.status_code not in (409, 422):  # 409/422: changed meanwhile, try again
            message = put.json().get("message", put.text) if put.text else put.reason
            if put.status_code in (401, 403, 404):
                message += " The GITHUB_TOKEN secret needs Contents: Read and write on the repository."
            return f"GitHub answered {put.status_code}: {message}"
    return "GitHub kept reporting a conflict; try again."


@st.cache_data(ttl=3600, show_spinner=False)
def _high_atr_symbols(ratio: float) -> frozenset[str] | None:
    try:
        import strike_steps

        found = strike_steps.symbols_above(ratio)
    except Exception:
        return None
    return frozenset(found) or None


def high_atr_symbols() -> frozenset[str] | None:
    """The stocks allowed by atr_strikes_above(), or None (no filter) if the ATR data or the strike
    intervals can't be read, so a missing file never stops all trading quietly."""
    return _high_atr_symbols(atr_strikes_above())


def is_index(instrument: dict) -> bool:
    return instrument["yahoo"] in INDEX_SYMBOLS or instrument["yahoo"].startswith("^")


def entry_instruments(keep: set[str] = frozenset()) -> list[dict]:
    """The instruments new trades may be opened in: the indices and the high-ATR stocks, plus
    `keep` (e.g. stocks already held, so they can still be closed)."""
    allowed = high_atr_symbols()
    if allowed is None:
        return load_instruments()
    return [i for i in load_instruments() if is_index(i) or i["symbol"] in allowed or i["symbol"] in keep]


def yahoo_chart(yahoo: str, interval: str, period: str) -> dict:
    response = requests.get(YAHOO_CHART_URL.format(quote(yahoo, safe="")),
                            params={"interval": interval, "range": period},
                            headers=CHARTINK_HEADERS, timeout=15)
    response.raise_for_status()
    result = (response.json().get("chart") or {}).get("result")
    if not result:
        raise ValueError(f"No price data for {yahoo}")
    return result[0]


@st.cache_data(ttl=60, show_spinner=False)
def fetch_quotes(symbols: tuple[tuple[str, str], ...]) -> dict[str, dict]:
    """symbol -> latest price, its time (ms) and the previous session's close ("prev"), for
    (symbol, Yahoo symbol) pairs."""
    def one(pair):
        symbol, yahoo = pair
        try:
            meta = yahoo_chart(yahoo, "1d", "1d")["meta"]
        except (requests.RequestException, ValueError, KeyError):
            return symbol, None
        price, when = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
        prev = meta.get("chartPreviousClose") or meta.get("previousClose")
        return symbol, {"price": price, "time": when * 1000 if when else None, "prev": prev} if price else None

    with ThreadPoolExecutor(8) as pool:
        return {symbol: q for symbol, q in pool.map(one, symbols) if q}


@st.cache_data(ttl=60, show_spinner=False)
def nifty_change() -> float | None:
    """NIFTY 50's change on the day, in %, or None."""
    try:
        meta = yahoo_chart("^NSEI", "1d", "1d")["meta"]
        return round((meta["regularMarketPrice"] / meta["chartPreviousClose"] - 1) * 100, 2)
    except (requests.RequestException, ValueError, KeyError, TypeError, ZeroDivisionError):
        return None


def chartink_prices(dashboard: dict | None) -> dict[str, dict]:
    """symbol -> latest price and its time (ms), from the price-list widgets of the dashboard."""
    prices = {}
    for widget in (dashboard or {}).get("widgets", []):
        table = widget["table"]
        if not widget["prices"] or table is None or "Price" not in table:
            continue
        when = int(widget["as_of"].timestamp() * 1000) if widget["as_of"] else None
        for symbol, price in zip(table["Symbol"], table["Price"]):
            if pd.notna(price):
                prices[symbol] = {"price": round(float(price), 2), "time": when, "source": "Chartink"}
    return prices


def latest_prices(symbols: set[str], instruments: dict[str, dict], dashboard: dict | None) -> dict[str, dict]:
    """symbol -> latest price, time (ms) and source: Chartink first, else Yahoo Finance."""
    found = {s: q for s, q in chartink_prices(dashboard).items() if s in symbols}
    rest = tuple(sorted((s, instruments[s]["yahoo"]) for s in symbols if s in instruments and s not in found))
    found.update({s: {**q, "source": "Yahoo"} for s, q in fetch_quotes(rest).items()})
    return found


@st.cache_data(ttl=60, show_spinner=False)
def load_seen(day: date) -> dict:
    """"SYMBOL|TIMEFRAME|Bias" -> when the Auto trader's runs first saw the signal on `day`
    (time in ms, price), or {} if not there."""
    try:
        response = data_file(f"signals/{day.isoformat()}.json")
        return response.json() if response.ok else {}
    except (requests.RequestException, ValueError):
        return {}


def github_headers(raw: bool = True) -> dict:
    """With the GITHUB_TOKEN secret if set: the API allows 60 requests an hour without one, 5000 with."""
    headers = {"Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    token = st.secrets.get("GITHUB_TOKEN", "").strip() if st.secrets.load_if_toml_exists() else ""
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def data_file(name: str) -> requests.Response:
    """A file of the Auto trader's branch, current."""
    return requests.get(DATA_URL.format(name), headers=github_headers(), timeout=15)


def save_trades(trades: list[dict], folder: str = "manual") -> tuple[list[str], str | None]:
    """Add the simulator's closed trades (or its skips) to FOLDER/YYYY-MM.json on the Auto
    trader's branch, by the month they closed (or happened) in.
    Returns the ids saved (or there already) and an error message, if any."""
    by_month: dict[str, list[dict]] = {}
    for trade in trades:
        month = datetime.fromtimestamp((trade.get("exit_time") or trade["time"]) / 1000, IST).strftime("%Y-%m")
        by_month.setdefault(month, []).append(trade)
    saved = []
    for month, new in by_month.items():
        url = DATA_URL.format(f"{folder}/{month}.json").split("?")[0]
        for _ in range(3):  # the file can change between reading and writing it
            try:
                found = requests.get(url, params={"ref": "auto-trader-data"}, headers=github_headers(raw=False),
                                     timeout=15)
                sha, current = None, []
                if found.ok:
                    sha = found.json()["sha"]
                    current = json.loads(data_file(f"{folder}/{month}.json").text)
                elif found.status_code != 404:
                    return saved, f"GitHub answered {found.status_code}: {found.json().get('message', found.text)}"
                known = {t["id"] for t in current}
                merged = current + [t for t in new if t["id"] not in known]
                body = {"message": f"Simulator: {len(merged) - len(current)} {folder} record(s), {month}",
                        "branch": "auto-trader-data",
                        "content": base64.b64encode(json.dumps(merged, indent=1).encode()).decode()}
                if sha:
                    body["sha"] = sha
                if len(merged) == len(current):
                    saved += [t["id"] for t in new]
                    break
                put = requests.put(url, json=body, headers=github_headers(raw=False), timeout=15)
            except (requests.RequestException, ValueError, KeyError) as exc:
                return saved, f"Could not reach GitHub: {exc}"
            if put.ok:
                saved += [t["id"] for t in new]
                break
            if put.status_code not in (409, 422):  # 409/422: changed meanwhile, try again
                message = put.json().get("message", put.text) if put.text else put.reason
                if put.status_code in (401, 403, 404):
                    message += (" The GITHUB_TOKEN secret needs Contents: Read and write on the repository "
                                "to back up the trades.")
                return saved, f"GitHub answered {put.status_code}: {message}"
    return saved, None


@st.cache_data(ttl=60, show_spinner=False)
def load_backup() -> list[dict]:
    """The closed trades saved by any browser (manual/ on the Auto trader's branch), or [] if unreachable."""
    try:
        found = requests.get(DATA_URL.format("manual"), headers=github_headers(raw=False), timeout=15)
        if found.status_code == 404:
            return []
        found.raise_for_status()
        trades = []
        for item in found.json():
            if item["name"].endswith(".json"):
                response = data_file(item["path"])
                response.raise_for_status()
                trades += response.json()
        return trades
    except (requests.RequestException, ValueError, KeyError):
        return []


def back_up_trades(trades: list[dict]) -> tuple[list[str], str | None]:
    """Save the closed trades and the skips (signals not taken for lack of margin, "kind":
    "skip", to manual-skips/) the simulator has not seen saved; the ids saved this session."""
    done = st.session_state.setdefault("_trades_saved", set())
    todo = [t for t in trades if isinstance(t, dict) and t.get("id") and t["id"] not in done]
    last = st.session_state.get("_trades_tried", 0)
    if todo and (not st.session_state.get("_trades_error") or clock.time() - last > SAVE_RETRY):
        st.session_state["_trades_tried"] = clock.time()
        errors = []
        for folder, records in (("manual", [t for t in todo if t.get("kind") != "skip"]),
                                ("manual-skips", [t for t in todo if t.get("kind") == "skip"])):
            if records:
                ids, error = save_trades(records, folder)
                done.update(ids)
                errors.append(error)
        st.session_state["_trades_error"] = next((e for e in errors if e), None)
    return sorted(done), st.session_state.get("_trades_error")


def load_dashboard(link: str = DEFAULT_DASHBOARD) -> tuple[dict | None, str | None]:
    """The Chartink dashboard, or None and the error."""
    try:
        return fetch_dashboard(link), None
    except ChartinkError as exc:
        return None, f"Could not load the signals: {exc}"


@st.cache_data(ttl=120, show_spinner=False)
def fetch_bars(requests_: tuple[tuple[str, str], ...]) -> dict[tuple[str, str], list | str]:
    """(Yahoo symbol, range) -> 5-minute bars (start, open, high, low, close), or an error."""
    def one(request):
        yahoo, period = request
        try:
            chart = yahoo_chart(yahoo, "5m", period)
            bars = chart["indicators"]["quote"][0]
            rows = zip(chart.get("timestamp") or [], bars["open"], bars["high"], bars["low"], bars["close"])
            return request, [row for row in rows if None not in row]
        except (requests.RequestException, ValueError, KeyError) as exc:
            return request, str(exc) or type(exc).__name__

    with ThreadPoolExecutor(8) as pool:
        return dict(pool.map(one, requests_))


def bars_range(entered: datetime, now: datetime) -> str:
    """Yahoo range that covers the bars since the entry (5-minute bars go back 60 days)."""
    days = (now - entered).days
    return "5d" if days <= 3 else "1mo" if days <= 20 else "60d"


# ---------------------------------------------------------------------------
# Settlement
# ---------------------------------------------------------------------------
# NSE holidays that fall on an expiry Tuesday (the expiry moves to the trading day before).
# Add the next ones from NSE's holiday list as they come.
EXPIRY_HOLIDAYS = {date(2026, 11, 24),  # Guru Nanak Jayanti: the November expiry was 23 Nov
                   date(2027, 1, 26)}   # Republic Day


def expiry_after(day: date) -> date:
    """The monthly futures expiry after `day`: the last Tuesday of its month, else of the
    next month; a day earlier while that is an NSE holiday (EXPIRY_HOLIDAYS) or a weekend."""
    for ahead in (0, 1):
        year, month = divmod(day.year * 12 + day.month - 1 + ahead, 12)
        last = date(year, month + 1, calendar.monthrange(year, month + 1)[1])
        expiry = last - timedelta(days=(last.weekday() - calendar.TUESDAY) % 7)
        while expiry in EXPIRY_HOLIDAYS or expiry.weekday() >= 5:
            expiry -= timedelta(days=1)
        if expiry > day:
            return expiry


def replay(position: dict, bars: list, now: datetime, latest: float | None, settle: bool) -> dict:
    """Where a position stands after the bars since its entry.

    Closed at its SL, trailing SL or target if a bar touched it (at the bar's open if
    the price gapped past it; when SL and target fall in the same bar the SL is taken),
    closed at 3:15 PM once its session is over, else still open with its current stop.
    A held position (style in HELD) runs on over the next sessions until 3:15 PM on the
    futures expiry day instead.
    A position with `run` is not closed at its target: from there its stop trails the
    price by run["trail"] in jumps of run["step"], and "passed" is set.
    A position with `protect` locks its profit (PROTECT_TRIGGER_ATR, PROTECT_TRAIL_ATR) on the
    bars from protect["since"] (ms) on.
    With `settle`, a position whose session is not over closes at the latest price
    (not a held one).
    Also the highest and lowest price since the entry ("high", "low"; up to the exit).
    """
    long = position["side"] == "BUY"
    entry = float(position["entry"])
    stop, target = position.get("sl"), position.get("tp")
    tsl = position.get("tsl") or {}
    trail, step = float(tsl.get("trail") or 0), float(tsl.get("step") or 0)
    trailing = bool(tsl.get("on")) and trail > 0 and step > 0
    run = position.get("run") or {}
    run_trail, run_step = float(run.get("trail") or 0), float(run.get("step") or 0)
    entered = datetime.fromtimestamp(position["time"] / 1000, IST)
    high = low = entry
    protect = position.get("protect") or {}
    lock_atr, lock_cost = float(protect.get("atr") or 0), float(protect.get("cost") or 0)
    lock_since = (protect.get("since") or 0) / 1000
    risk = abs(entry - float(position["sl"])) if position.get("sl") is not None else 0.0
    lock_trigger = (min(PROTECT_TRIGGER_R * risk, PROTECT_TRIGGER_ATR * lock_atr) if risk > 0
                    else PROTECT_TRIGGER_ATR * lock_atr)
    best, locked = None, False

    def closed(price, when, reason):
        return {"id": position["id"], "status": "closed", "exit": round(float(price), 2),
                "exit_time": int(when * 1000), "reason": reason, "stop": stop,
                "high": round(max(high, price), 2), "low": round(min(low, price), 2)}

    def day_of(bar):
        return datetime.fromtimestamp(bar[0], IST).date()

    # The session of the trade: the entry day if entered during market hours on a
    # trading day, else the next session. Bars count from the first one starting at
    # or after the entry (an entry at a bar's open, such as a candle open, includes it).
    first = -(-int(entered.timestamp()) // BAR_SECONDS) * BAR_SECONDS
    later = [bar for bar in bars if bar[0] >= first]
    day = None
    if SESSION_OPEN <= entered.time() < SQUARE_OFF and any(day_of(bar) == entered.date() for bar in bars):
        day = entered.date()
    elif later:
        day = day_of(later[0])
    if day is None:  # no trading since the entry
        if settle and latest:
            return closed(latest, now.timestamp(), "Settled at LTP")
        return {"id": position["id"], "status": "waiting", "stop": stop, "high": high, "low": low}

    held = position.get("style") in HELD
    if held:
        day = expiry_after(day)  # entered on an expiry day: next month's contract
    cutoff = datetime.combine(day, SQUARE_OFF, IST).timestamp()
    anchor, trailed, passed = entry, False, False
    for start, open_, bar_high, bar_low, close in (bar for bar in later if bar[0] < cutoff):
        if stop is not None:
            gap = open_ <= stop if long else open_ >= stop
            if gap or (bar_low <= stop if long else bar_high >= stop):
                reason = ("TSL after target" if passed else "Profit lock SL" if locked
                          else "Trailing SL" if trailed else "Stop loss")
                return closed(open_ if gap else stop, start, reason)
        if target is not None:
            gap = open_ >= target if long else open_ <= target
            if gap or (bar_high >= target if long else bar_low <= target):
                hit = open_ if gap else target
                if run_trail <= 0 or run_step <= 0:
                    return closed(hit, start, "Target")
                # Kept going: from the target on, the stop trails the price.
                anchor = max(anchor, hit) if long else min(anchor, hit)
                trail, step, trailing, target, passed = run_trail, run_step, True, None, True
                level = round(anchor - trail if long else anchor + trail, 2)
                if stop is None or (level > stop if long else level < stop):
                    stop, trailed = level, True
        high, low = max(high, bar_high), min(low, bar_low)
        if trailing:
            # Every full jump step the price moves in favour, the stop follows at `trail` behind.
            move = bar_high - anchor if long else anchor - bar_low
            if move >= step:
                anchor += math.floor(move / step) * step * (1 if long else -1)
                level = round(anchor - trail if long else anchor + trail, 2)
                if stop is None or (level > stop if long else level < stop):
                    stop, trailed = level, True
        if lock_atr > 0 and start >= lock_since:
            best = (max(best, bar_high) if long else min(best, bar_low)) if best is not None else (
                bar_high if long else bar_low)
            if (best - entry if long else entry - best) >= lock_trigger:
                floor = entry + lock_cost if long else entry - lock_cost
                behind = best - PROTECT_TRAIL_ATR * lock_atr if long else best + PROTECT_TRAIL_ATR * lock_atr
                level = round(max(floor, behind) if long else min(floor, behind), 2)
                if stop is None or (level > stop if long else level < stop):
                    stop, locked = level, True

    if now.timestamp() >= cutoff:
        session = [bar for bar in bars if bar[0] < cutoff and day_of(bar) == day]
        price = session[-1][4] if session else latest or entry
        return closed(price, cutoff, "Expiry 3:15 PM" if held else "EOD 3:15 PM")
    if settle and not held:
        recent = [bar for bar in later if bar[0] < cutoff]
        return closed(latest or (recent[-1][4] if recent else entry), now.timestamp(), "Settled at LTP")
    return {"id": position["id"], "status": "open", "stop": stop, "passed": passed,
            "high": round(high, 2), "low": round(low, 2)}


def run_check() -> None:
    """Answer a check sent by the simulator: replay each open position and keep the result."""
    request = component_value("check")
    if not request:
        return
    if request.get("refresh"):
        fetch_quotes.clear()
        fetch_bars.clear()
        fetch_dashboard.clear()
        fetch_price_bars.clear()
    results = check_positions(request.get("positions") or [], datetime.now(IST), request.get("mode") == "eod")
    st.session_state[RESULT] = {"id": request.get("id"), "mode": request.get("mode"), "results": results}


@st.cache_data(ttl=3600, show_spinner=False)
def daily_atrs(indices: tuple[tuple[str, str], ...] = ()) -> dict[str, float]:
    """symbol -> its latest daily ATR (14): the stocks' from the market data pipeline's database
    (as the F&O ATR page), the indices' (symbol, Yahoo symbol) worked out from Yahoo's daily candles."""
    import sqlite3

    found = {}
    try:
        import strike_steps

        rows = strike_steps.db_rows(strike_steps.LATEST_ATR.format("symbol, atr_14"))
        found = {symbol.removesuffix(".NS"): float(atr) for symbol, atr in rows}
    except sqlite3.Error:
        pass
    for symbol, yahoo in indices:
        try:
            chart = yahoo_chart(yahoo, "1d", "3mo")
            q = chart["indicators"]["quote"][0]
            bars = pd.DataFrame({"high": q["high"], "low": q["low"], "close": q["close"]}).dropna()
            true_range = pd.concat([bars["high"] - bars["low"], (bars["high"] - bars["close"].shift()).abs(),
                                    (bars["low"] - bars["close"].shift()).abs()], axis=1).max(axis=1)
            atr = true_range.rolling(14).mean().iloc[-1]
            if pd.notna(atr):
                found[symbol] = float(atr)
        except (requests.RequestException, ValueError, KeyError, IndexError):
            continue
    return found


def check_positions(positions: list[dict], now: datetime, settle: bool) -> list[dict]:
    """Replay each position on the 5-minute bars since its entry (see replay); also used by auto_trader.py."""
    instruments = {i["symbol"]: i for i in load_instruments()}
    positions = [p for p in positions if p.get("symbol") in instruments]
    # Chartink's 5-minute bars when they reach back to the entry, else Yahoo Finance's.
    try:
        chartink = fetch_price_bars(DEFAULT_DASHBOARD) if positions else {}
    except ChartinkError:
        chartink = {}
    bars = {p["id"]: chartink[p["symbol"]] for p in positions
            if chartink.get(p["symbol"]) and chartink[p["symbol"]][0][0] <= p["time"] / 1000}
    wanted = {p["id"]: (instruments[p["symbol"]]["yahoo"],
                        bars_range(datetime.fromtimestamp(p["time"] / 1000, IST), now))
              for p in positions if p["id"] not in bars}
    yahoo = fetch_bars(tuple(sorted(set(wanted.values()))))
    bars.update({id_: yahoo[request_] for id_, request_ in wanted.items()})
    quotes = latest_prices({p["symbol"] for p in positions}, instruments, load_dashboard()[0])

    dashboard = load_dashboard()[0]
    results = []
    for position in positions:
        found = bars[position["id"]]
        if isinstance(found, str):
            results.append({"id": position["id"], "status": "error", "error": found})
            continue
        latest = (quotes.get(position["symbol"]) or {}).get("price")
        result = replay(position, found, now, latest, settle)
        crossed = rsi_exit(position, dashboard) if result["status"] == "open" else None
        if crossed and latest:
            result = {"id": position["id"], "status": "closed", "exit": round(float(latest), 2),
                      "exit_time": int(now.timestamp() * 1000), "reason": crossed, "stop": result["stop"],
                      "high": max(result["high"], latest), "low": min(result["low"], latest)}
        results.append(result)
    return results


def rsi_exit(position: dict, dashboard: dict | None) -> str | None:
    """For a position of the rsi style on an "RSI crossed" widget with the RSI of its
    timeframe (the shortest if several) past the level: the exit reason, else None."""
    if position.get("style") != "rsi" or not dashboard:
        return None
    timeframes = [tf for tf in TIMEFRAMES if tf in (position.get("timeframes") or [])]
    name, level = RSI_EXITS[position["side"]]
    if not timeframes:
        return None
    for widget in dashboard["widgets"]:
        table = widget["table"]
        if not re.search(name, widget["name"], re.IGNORECASE) or table is None or table.empty:
            continue
        column = next((c for c in table.columns if re.search(RSI_COLUMNS[timeframes[0]], c.strip().lower())), None)
        row = table[table["Symbol"] == position["symbol"]]
        if column is None or row.empty or pd.isna(row[column].iloc[0]):
            continue
        rsi = float(row[column].iloc[0])
        if rsi < level if position["side"] == "BUY" else rsi > level:
            return f"RSI exit ({timeframes[0].replace(' HOUR', 'H').title()} {rsi:.1f})"
    return None


# ---------------------------------------------------------------------------
# Signals
# ---------------------------------------------------------------------------
def candle_open(timeframe: str, bars: list, now: datetime) -> dict | None:
    """Open price and time (ms) of the candle a signal on `timeframe` is on: the
    latest candle of the latest session (Chartink does not say when a stock matched)."""
    if not bars:
        return None
    # After the close, or before today's open, the candle of the session's last bar.
    now = min(now, datetime.fromtimestamp(bars[-1][0], IST))
    session = datetime.combine(now.date(), SESSION_OPEN, IST)
    minutes = CANDLE_MINUTES.get(timeframe)
    if timeframe == "WEEKLY":
        start = session - timedelta(days=now.weekday())
    elif minutes:
        length = timedelta(minutes=minutes)
        start = session + max(now - session, timedelta(0)) // length * length
    else:
        start = session
    bar = next((bar for bar in bars if bar[0] >= start.timestamp()), None)
    return {"price": round(bar[1], 2), "time": bar[0] * 1000} if bar else None


def signal_rows(dashboard: dict, instruments: dict[str, dict]) -> tuple[list[dict], str]:
    """Stocks on the Chartink widgets of each timeframe, with bias and agreement with the Market reports."""
    watchlists, _ = fetch_watchlists()
    report_bias: dict[str, set[str]] = {}
    for table in watchlists.values():
        for _, row in table.iterrows():
            report_bias.setdefault(row["symbol"], set()).add(str(row["bias"]).title())

    rows = []
    for widget in dashboard["widgets"]:
        if widget["timeframe"] is None or widget["table"] is None:
            continue
        bias = "Bearish" if widget["bearish"] else "Bullish"
        for symbol in widget["table"]["Symbol"]:
            report = report_bias.get(symbol)
            rows.append({
                "symbol": symbol, "timeframe": widget["timeframe"], "strategy": widget["name"], "bias": bias,
                "agrees": "Not on watchlist" if not report else "Yes" if report == {bias} else "No",
                "fno": symbol in instruments,
            })
    return rows, f"Updated {dashboard['fetched_at']:%d %b, %H:%M} IST"


# The volume condition of the 2H RSI scans: Chartink has no volume for NIFTY and BANKNIFTY, so
# index_signals runs the scans without it.
SCAN_VOLUME = re.compile(r"\[0\] 2 hour volume >\s+\[0\] 2 hour sma\(\s+\[0\] 2 hour volume , 5 \) and\s+", re.IGNORECASE)


@st.cache_data(ttl=60, show_spinner=False)
def index_signals(scans: tuple[tuple[str, str, bool, str], ...], index_symbols: tuple[str, ...]) -> list[dict]:
    """The indices (NIFTY, BANKNIFTY: those on Chartink) that meet the signal scans (name, timeframe,
    bearish, query) with the volume condition left out, as signal_rows' rows."""
    rows = []
    if not scans:
        return rows
    try:
        with requests.Session() as session:
            session.headers.update(CHARTINK_HEADERS)
            url, token, _, raw = chartink_dashboard.open_dashboard(session, DEFAULT_DASHBOARD)
            for name, timeframe, bearish, query in scans:
                query = SCAN_VOLUME.sub("", query)
                payload = chartink_dashboard.widget_payload(session, url, token, {"query": query, "id": raw[0].get("id")},
                                                            chartink_dashboard.PRICE_WIDGET_ROWS, 1)
                table, _ = chartink_dashboard.widget_table(query, payload)
                bias = "Bearish" if bearish else "Bullish"
                rows += [{"symbol": symbol, "timeframe": timeframe, "strategy": name, "bias": bias,
                          "agrees": "Not on watchlist", "fno": True}
                         for symbol in table["Symbol"] if symbol in index_symbols]
    except (requests.RequestException, ValueError, ChartinkError):
        return []
    return rows


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------
def chart_links() -> dict[str, str]:
    """Chart site -> link to a stock's chart on it, with SYMBOL where the stock goes.

    Uses the snapshot link set on the Chartink dashboard page, as its symbol links do.
    """
    snapshot = re.search(r"load-snapshot=([\w-]+)", st.session_state.get("snapshot") or DEFAULT_SNAPSHOT)
    return {site: link("SYMBOL", snapshot.group(1) if snapshot else None)
            for site, link in CHART_SITES.items() if site != "HeatCharting"}  # HeatCharting: by id, no template


def component_value(name: str):
    """A state or trigger value the simulator sent, or None."""
    try:
        return st.session_state[KEY][name]
    except (KeyError, TypeError):
        return None


_SIMULATOR = st.components.v2.component(
    "futures_simulator",
    html=Path(__file__).with_name("futures_simulator.html").read_text(encoding="utf-8"),
    css=Path(__file__).with_name("futures_simulator.css").read_text(encoding="utf-8"),
    js=Path(__file__).with_name("futures_simulator.js").read_text(encoding="utf-8"),
)


def main() -> None:
    st.set_page_config(page_title="Futures Simulator", page_icon="🧪", layout="wide",
                       initial_sidebar_state="collapsed")
    # Only the indices and the high-ATR stocks (atr_strikes_above) can be traded, plus any stock
    # the simulator still holds, so an open position can always be closed.
    instruments = entry_instruments(set(component_value("symbols") or []))
    by_symbol = {i["symbol"]: i for i in instruments}
    allowed = high_atr_symbols()
    with st.spinner("Loading signals..."):
        dashboard, error = load_dashboard()
        signals, signals_note = signal_rows(dashboard, by_symbol) if dashboard else ([], error)
        indices = tuple(sorted(s for s, i in by_symbol.items() if is_index(i)))
        if dashboard:
            scans = tuple((w["name"], w["timeframe"], w["bearish"], w["query"]) for w in dashboard["widgets"]
                          if w["timeframe"] in SIM_TIMEFRAMES and w.get("query"))
            signals += index_signals(scans, indices)
        # The indices always trade, whatever their ATR.
        signals = [s for s in signals if s["timeframe"] in SIM_TIMEFRAMES
                   and (allowed is None or s["symbol"] in allowed or s["symbol"] in indices)]
        if allowed is not None:
            signals_note += f" · only stocks with ATR above {atr_strikes_above():g} strikes ({len(allowed)})"
        # Agrees: the stock is on "Common between Chartink and Fundamentals" (chartink_dashboard.fundamentals_matches),
        # that is on a list of the Fundamentals dashboard. (signal_rows' Market reports check stays for the Auto trader.)
        try:
            fundamentals = fetch_dashboard(FUNDAMENTALS_DASHBOARD, FUNDAMENTALS_ROWS)["widgets"]
            listed = set().union(*(set(w["table"]["Symbol"]) for w in fundamentals if w["table"] is not None))
            for signal in signals:
                signal["agrees"] = "Yes" if signal["symbol"] in listed else "Not on list"
        except ChartinkError:
            for signal in signals:
                signal["agrees"] = "Not loaded"

    # Prices of the tradable signals, and of the stocks the simulator asked for
    # (open positions and the instrument picked in the order form).
    tradable = {s["symbol"] for s in signals if s["fno"]}
    quotes = latest_prices(tradable | set(component_value("symbols") or []), by_symbol, dashboard)
    # Open of the candle each tradable signal is on, to enter at the signal's candle.
    # NIFTY's bars give the date of the latest session, for carrying signals over.
    bars = fetch_bars(tuple(sorted({(by_symbol[s]["yahoo"], "5d") for s in tradable} | {("^NSEI", "5d")})))
    now = datetime.now(IST)
    nifty = bars.get(("^NSEI", "5d"))
    session = (datetime.fromtimestamp(nifty[-1][0], IST) if isinstance(nifty, list) and nifty else now).date()
    for signal in signals:
        found = bars.get((by_symbol[signal["symbol"]]["yahoo"], "5d")) if signal["fno"] else None
        signal["open"] = candle_open(signal["timeframe"], found, now) if isinstance(found, list) else None
    # When the Auto trader first saw each signal; the page adds when it first saw them itself.
    seen = load_seen(now.date())
    for signal in signals:
        first = seen.get(f"{signal['symbol']}|{signal['timeframe']}|{signal['bias']}")
        signal["seen"] = first and {"time": first["time"], "price": first.get("price")}

    saved, save_error = back_up_trades(component_value("unsaved") or [])
    _SIMULATOR(
        key=KEY,
        data={
            "instruments": [{k: i[k] for k in ("symbol", "name", "lot")} for i in instruments],
            "signals": signals,
            "signals_note": signals_note,
            "session_date": session.isoformat(),
            "quotes": quotes,
            "nifty": nifty_change(),
            "saved": saved, "save_error": save_error,
            "backup": load_backup(),
            "result": st.session_state.get(RESULT),
            "timeframes": [tf for tf in TIMEFRAMES if tf in SIM_TIMEFRAMES],
            "charts": chart_links(),
            "default_chart": st.session_state.get("charts") or MY_LAYOUT,
            "settings": {"start_capital": START_CAPITAL, "margin_rate": MARGIN_RATE,
                         "default_timeframe": DEFAULT_TIMEFRAME,
                         "auto_sl_pct": AUTO_SL_PCT, "auto_tp_pct": AUTO_TP_PCT,
                         "auto_trail_pct": AUTO_TRAIL_PCT, "auto_step_pct": AUTO_STEP_PCT, "charges": CHARGES,
                         "styles": STYLES},
        },
        on_check_change=run_check,
        on_symbols_change=lambda: None,
        on_unsaved_change=lambda: None,
        width="stretch",
    )


if __name__ == "__main__":
    main()
