"""
NSE's free end-of-day files (no login), shared by the pages:

  Delivery %   products/content/sec_bhavdata_full_DDMMYYYY.csv: each stock's traded and delivered quantity
               (DELIV_PER: the share of the day's traded shares actually delivered, not squared off the same
               day). Published late each trading evening (about 6-10 PM IST).
  Bulk deals   content/equities/bulk.csv: trades of over 0.5% of a company's shares by one client, the last
               trading day only (about 6 PM IST).
  Block deals  content/equities/block.csv: big single trades in the morning block window, the last trading day.

Each is loaded once and cached; a page adds delivery columns with add_delivery(table).
"""

from __future__ import annotations

import base64
import csv
import io
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st

BASE = "https://nsearchives.nseindia.com/"
BHAV = BASE + "products/content/sec_bhavdata_full_{:%d%m%Y}.csv"
DEALS = {"Bulk": BASE + "content/equities/bulk.csv", "Block": BASE + "content/equities/block.csv"}
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/131.0 Safari/537.36", "Accept": "text/csv,*/*"}
AVG_DAYS = 5     # delivery % averaged over the days before the last one
HOT = 1.5        # 🔥: the last day's delivery % at least this many times its average
HOT_MIN = 40.0   # ... and at least this high
BIG_VOLUME = 2.0  # a day of more than this many times the AVG_DAYS days before's volume: ◆ on the charts
IST = ZoneInfo("Asia/Kolkata")


def _get(url: str) -> str | None:
    try:
        reply = requests.get(url, headers=HEADERS, timeout=20)
    except requests.RequestException:
        return None
    return reply.text if reply.status_code == 200 else None


def bhav_full(day: date) -> dict[str, tuple[float, ...]] | None:
    """{symbol: (delivery %, close, turnover ₹ lakh, high, low, number of trades, shares delivered,
    shares traded)} of the day's EQ series, or None (no file: a holiday or not published yet). On a weekday holiday NSE serves the trading day before's file under
    the holiday's name: each row's own date (DATE1) is checked, so that day isn't counted twice.
    A day before today is kept a week (its file doesn't change; the market breadth alone reads about 115 of them),
    today's 3 hours (it comes out in the evening)."""
    if day < datetime.now(IST).date():
        try:
            return _bhav_past(day)
        except LookupError:  # couldn't be read just now: not kept, tried again next time
            return None
    return _bhav_recent(day)


@st.cache_data(ttl=7 * 24 * 3600, max_entries=400, show_spinner=False)
def _bhav_past(day: date) -> dict[str, tuple[float, ...]] | None:
    try:
        reply = requests.get(BHAV.format(day), headers=HEADERS, timeout=20)
    except requests.RequestException as e:
        raise LookupError(str(e)) from e
    if reply.status_code == 404:  # no file: a holiday (kept as None)
        return None
    if reply.status_code != 200:
        raise LookupError(f"HTTP {reply.status_code}")
    return _bhav_rows(reply.text, day)


@st.cache_data(ttl=3 * 3600, show_spinner=False)
def _bhav_recent(day: date) -> dict[str, tuple[float, ...]] | None:
    return _bhav_rows(_get(BHAV.format(day)), day)


def _bhav_rows(text: str | None, day: date) -> dict[str, tuple[float, ...]] | None:
    if not text or "DELIV_PER" not in text:
        return None
    out = {}
    for row in csv.DictReader(io.StringIO(text), skipinitialspace=True):
        row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
        if row.get("SERIES") == "EQ":
            try:
                if datetime.strptime(row["DATE1"], "%d-%b-%Y").date() != day:
                    return None  # another day's file: a holiday
                out[row["SYMBOL"]] = (float(row["DELIV_PER"]), float(row["CLOSE_PRICE"]),
                                      float(row["TURNOVER_LACS"]), float(row["HIGH_PRICE"]), float(row["LOW_PRICE"]),
                                      float(row["NO_OF_TRADES"]), float(row["DELIV_QTY"]),
                                      float(row["TTL_TRD_QNTY"]))
            except (KeyError, ValueError):  # "-": nothing delivered reported
                continue
    return out or None


def bhav_day(day: date) -> dict[str, float] | None:
    """{symbol: delivery %} of the day's EQ series, or None (no file: a holiday or not published yet)."""
    full = bhav_full(day)
    return {s: v[0] for s, v in full.items()} if full else None


# Tradeable (the 🔥 DELIVERY tab's default): ₹ crore traded a day on average over the AVG_DAYS days before, at
# least half that on the 🔥 day itself, and a price of at least MIN_PRICE (no penny stocks).
MIN_TURNOVER_CR = 25.0
MIN_PRICE = 50.0
# turnovers(): the day's, the average day's of the AVG_DAYS before, the week's so far
TURNOVERS = ["Turnover ₹ lakh", "5D avg turnover ₹ lakh", "Week turnover ₹ lakh"]
DELIVERED_TIMES, BIG_DELIVERED = "Delivered vs usual", 2.0  # delivered_times(); green over it
DELIVERED_PREV = "Delivered vs prev day"  # delivered_before()


# Weekly 🔥: the week's delivery % (its days together, weighted by turnover) at least WEEK_HOT times the average
# of the WEEK_AVG weeks before, and HOT_MIN+. 1.4x is about as rare as the daily 🔥 (3.2% of stock-weeks vs 2.2%
# of stock-days, Jan-Dec 2026).
WEEK_HOT, WEEK_AVG = 1.4, 4


@st.cache_data(ttl=3 * 3600, show_spinner=False)
def weekly(today: str) -> tuple[str | None, pd.DataFrame]:
    """(the week, e.g. "07-09 Dec", a table by Symbol: "Week %" so far this week, "4W avg" of the WEEK_AVG weeks
    before, "Week 🔥" True / False)."""
    end = date.fromisoformat(today)
    wanted = [d for d in (end - timedelta(days=k) for k in range(7 * (WEEK_AVG + 1) + 7)) if d.weekday() < 5]
    with ThreadPoolExecutor(4) as pool:
        got = [(d, g) for d, g in zip(wanted, pool.map(bhav_full, wanted)) if g]
    if not got:
        return None, pd.DataFrame(columns=["Symbol", "Week %", "4W avg", "Week 🔥"])
    weeks: dict[tuple, list] = {}
    for d, g in sorted(got, key=lambda x: x[0]):
        weeks.setdefault(d.isocalendar()[:2], []).append((d, g))
    keys = sorted(weeks)[-(WEEK_AVG + 1):]

    def pct(days):
        acc = {}
        for _, g in days:
            for sym, v in g.items():
                a = acc.setdefault(sym, [0.0, 0.0])
                a[0] += v[0] * v[2]
                a[1] += v[2]
        return {sym: a[0] / a[1] for sym, a in acc.items() if a[1] > 0}
    now, past = pct(weeks[keys[-1]]), [pct(weeks[k]) for k in keys[:-1]]
    rows = []
    for sym, p in now.items():
        seen = [w[sym] for w in past if sym in w]
        avg = sum(seen) / len(seen) if len(seen) == WEEK_AVG else None
        rows.append({"Symbol": sym, "Week %": round(p, 1), "4W avg": round(avg, 1) if avg else None,
                     "Week 🔥": bool(avg and p >= WEEK_HOT * avg and p >= HOT_MIN)})
    first, last = weeks[keys[-1]][0][0], weeks[keys[-1]][-1][0]
    label = f"{first:%d}-{last:%d %b}" if first != last else f"{last:%d %b}"
    return label, pd.DataFrame(rows)


# NSE's daily reports zip: its mcap file has every company's number of shares (Issue Size).
REPORTS = BASE + "archives/equities/bhavcopy/pr/PR{:%d%m%y}.zip"


def total_shares(day: date) -> dict[str, float]:
    """{symbol: all the company's shares, the promoters' included} of the day, or of the latest trading day in the
    week before; empty if NSE couldn't be read."""
    for d in (day - timedelta(days=k) for k in range(8)):
        if d.weekday() < 5:
            try:
                return _total_shares(d)
            except (LookupError, ValueError, zipfile.BadZipFile):
                continue
    return {}


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def _total_shares(day: date) -> dict[str, float]:
    content = _get_bytes(REPORTS.format(day))
    if not content:
        raise LookupError(f"no reports file for {day}")  # not cached
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        name = next((n for n in z.namelist() if n.lower().startswith("mcap")), None)
        if not name:
            raise LookupError(f"no market cap file for {day}")
        text = z.read(name).decode("utf-8", "replace")
    out = {}
    for row in csv.DictReader(io.StringIO(text), skipinitialspace=True):
        row = {k.strip(): (v or "").strip() for k, v in row.items() if isinstance(k, str) and isinstance(v, str)}
        if row.get("Series") == "EQ" and float(row.get("Issue Size") or 0) > 0:
            out[row["Symbol"]] = float(row["Issue Size"])
    if not out:
        raise LookupError(f"no shares in the market cap file for {day}")
    return out


def on_fire() -> tuple[str | None, pd.DataFrame]:
    """(the last trading day, every stock 🔥 that day or this week: Stock, Date (the 🔥 day, blank for a weekly
    one alone), 🔥 on (Daily / Weekly / Both), Price (its close), Deliv % and Deliv 5D avg (the day), Delivered and
    Delivered 5D avg (lakh shares that day / a day before), Company % (the day's delivered shares as a % of all the
    company's), Week % and 4W avg, Trade size (the day's average trade, turnover / trades, as a multiple of the AVG_DAYS days before's),
    Volume (the day's turnover as a multiple of theirs), Traded (lakh shares that day), Turnover (₹ crore that day), Avg turnover (₹ crore a
    day, the AVG_DAYS days before)): the day's highest delivery % first."""
    today = datetime.now(IST).date().isoformat()
    day, frame = delivery(today)
    if not day:
        return None, pd.DataFrame(columns=["Stock", "Date", "🔥 on", "Price", "Deliv %", "Company %",
                                           "Deliv 5D avg", "Delivered", "Delivered 5D avg", "Week %",
                                           "4W avg", "Trade size", "Volume", "Traded", "Turnover",
                                           "Avg turnover"])
    label, week = weekly(day)
    both = frame.merge(week, on="Symbol", how="left")
    both["Week 🔥"] = both["Week 🔥"].fillna(False).astype(bool)
    daily = both["Deliv"] == "🔥"
    hot = both[daily | both["Week 🔥"]].copy()
    closes = bhav_full(date.fromisoformat(day)) or {}
    before = [g for g in (bhav_full(d) for d in (date.fromisoformat(day) - timedelta(days=k)
                                                 for k in range(1, AVG_DAYS * 2 + 6)) if d.weekday() < 5)
              if g][:AVG_DAYS]

    def avg_turnover(s):
        seen = [g[s][2] for g in before if s in g]
        return round(sum(seen) / len(seen) / 100, 1) if seen else None

    def trade_size(s):
        seen = [g[s] for g in before if s in g]
        trades = sum(v[5] for v in seen)
        if s not in closes or not closes[s][5] or not trades:
            return None
        usual = sum(v[2] for v in seen) / trades
        return round(closes[s][2] / closes[s][5] / usual, 2) if usual else None

    def volume(s):
        seen = [g[s][2] for g in before if s in g]
        return round(closes[s][2] * len(seen) / sum(seen), 2) if s in closes and sum(seen) else None

    def usual_delivered(s):
        seen = [g[s][6] for g in before if s in g]
        return sum(seen) / len(seen) / 1e5 if seen else None

    shares = total_shares(date.fromisoformat(day))
    is_daily = hot["Deliv"] == "🔥"
    out = pd.DataFrame({"Stock": hot["Symbol"],
                        "Date": is_daily.map({True: f"{date.fromisoformat(day):%a %d %b}", False: f"Wk {label}" if label else ""}),
                        "🔥 on": [("Both" if d and w else "Daily" if d else "Weekly")
                                 for d, w in zip(is_daily, hot["Week 🔥"])],
                        "Price": hot["Symbol"].map(lambda s: closes.get(s, (None, None))[1]),
                        "Deliv %": hot["Deliv %"],
                        "Company %": hot["Symbol"].map(lambda s: 100 * closes[s][6] / shares[s]
                                                       if s in closes and s in shares else None),
                        "Deliv 5D avg": hot["Deliv 5D avg"],
                        "Delivered": hot["Symbol"].map(lambda s: closes[s][6] / 1e5 if s in closes else None),
                        "Delivered 5D avg": hot["Symbol"].map(usual_delivered),
                        "Week %": hot["Week %"], "4W avg": hot["4W avg"],
                        "Trade size": hot["Symbol"].map(trade_size),
                        "Volume": hot["Symbol"].map(volume),
                        "Traded": hot["Symbol"].map(lambda s: closes[s][7] / 1e5 if s in closes else None),
                        "Turnover": hot["Symbol"].map(lambda s: round(closes[s][2] / 100, 1) if s in closes else None),
                        "Avg turnover": hot["Symbol"].map(avg_turnover)})
    return day, out.sort_values("Deliv %", ascending=False).reset_index(drop=True)


# Futures open interest (NSE's F&O bhavcopy): a stock's futures OI is all its months together (near, next, far),
# so a rollover doesn't show as OI falling. With the price (its cash close) it reads as a build-up.
FO_BHAV = BASE + "content/fo/BhavCopy_NSE_FO_0_0_0_{:%Y%m%d}_F_0000.csv.zip"
TREND_DAYS = 5  # the Trend column: price and OI over this many trading days
OI_SPURT = 5.0  # % OI change in a day: an OI spurt (about the top 5% of F&O stocks on a day; median ~1%)
OI_FLAT, OI_FLAT_TREND = 0.5, 1.0  # % OI change under which it's no build-up (the day / the TREND_DAYS)
BUILD_UP = {(True, True): "Long build-up", (False, True): "Short build-up",
            (True, False): "Short covering", (False, False): "Long unwinding"}
TREND = {(True, True): "Strong up", (False, True): "Strong down",
         (True, False): "Weak up (covering)", (False, False): "Weak down (unwinding)"}


def _get_bytes(url: str) -> bytes | None:
    try:
        reply = requests.get(url, headers=HEADERS, timeout=30)
    except requests.RequestException:
        return None
    return reply.content if reply.status_code == 200 else None


def fo_oi(day: date) -> dict[str, list[float]] | None:
    """{symbol: [futures OI, its change that day]} of the stock futures (all months together), or None (no file:
    a holiday or not published yet; not kept, so it's tried again)."""
    try:
        return _fo_oi(day)
    except LookupError:
        return None


@st.cache_data(ttl=12 * 3600, show_spinner=False)
def _fo_oi(day: date) -> dict[str, list[float]]:
    raw = _get_bytes(FO_BHAV.format(day))
    if not raw:
        raise LookupError("no F&O file")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            text = z.read(z.namelist()[0]).decode("utf-8", "ignore")
    except (zipfile.BadZipFile, IndexError, KeyError):
        raise LookupError("a bad F&O file")
    out: dict[str, list[float]] = {}
    for row in csv.DictReader(io.StringIO(text)):
        if row.get("FinInstrmTp") != "STF":
            continue
        try:
            oi, chg = float(row["OpnIntrst"]), float(row["ChngInOpnIntrst"] or 0)
        except (KeyError, ValueError):
            continue
        a = out.setdefault(row["TckrSymb"], [0.0, 0.0])
        a[0] += oi
        a[1] += chg
    if not out:
        raise LookupError("no stock futures in the F&O file")
    return out


def oi_trend(day: str) -> pd.DataFrame:
    """By Symbol, the F&O stocks on `day`: Price % and OI % (the day), Build-up (the day's price and OI move),
    Trend (price and OI over TREND_DAYS trading days); empty if NSE's files can't be read."""
    end = date.fromisoformat(day)
    wanted = [d for d in (end - timedelta(days=k) for k in range(TREND_DAYS * 2 + 8)) if d.weekday() < 5]
    with ThreadPoolExecutor(4) as pool:
        ois = list(pool.map(fo_oi, wanted))
    days = [(d, o, bhav_full(d)) for d, o in zip(wanted, ois) if o]
    days = [x for x in days if x[2]][:TREND_DAYS + 1]
    if len(days) < 2 or days[0][0] != end:
        return pd.DataFrame(columns=["Symbol", "Price %", "OI %", "Build-up", "Trend"])
    (_, oi, cash), (_, _, prev) = days[0], days[1]
    _, oi_then, cash_then = days[-1]
    rows = []
    for sym, (now, chg) in oi.items():
        if sym not in cash or sym not in prev or now - chg <= 0:
            continue
        price = cash[sym][1] / prev[sym][1] - 1
        oi_pct = chg / (now - chg)
        row = {"Symbol": sym, "Price %": round(price * 100, 2), "OI %": round(oi_pct * 100, 1),
               "Build-up": BUILD_UP[(price >= 0, oi_pct >= 0)] if abs(oi_pct) * 100 >= OI_FLAT else "OI flat",
               "Trend": None}
        if len(days) == TREND_DAYS + 1 and sym in oi_then and sym in cash_then and oi_then[sym][0] > 0:
            moved = now / oi_then[sym][0] - 1
            row["Trend"] = (TREND[(cash[sym][1] >= cash_then[sym][1], moved >= 0)]
                            if abs(moved) * 100 >= OI_FLAT_TREND else ("Up" if cash[sym][1] >= cash_then[sym][1] else "Down") + ", OI flat")
        rows.append(row)
    return pd.DataFrame(rows)


# Relative strength vs NIFTY: a stock's % change over RS_DAYS trading days minus NIFTY's over the same days (NSE's
# daily index closes), in percentage points: + it's leading the market, - lagging.
IDX_CLOSE = BASE + "content/indices/ind_close_all_{:%d%m%Y}.csv"
RS_DAYS = {"RS 1W": 5, "RS 1M": 20}


def index_closes(day: date) -> dict[str, float] | None:
    """{index name: close} of NSE's indices on `day` ("Nifty 50", "India VIX", ...), or None (not out / a holiday;
    not kept, so it's tried again)."""
    try:
        return _index_closes(day)
    except LookupError:
        return None


def _index_closes(day: date) -> dict[str, float]:
    """A day before today kept a week (its file doesn't change), today's 12 hours."""
    return _index_past(day) if day < datetime.now(IST).date() else _index_recent(day)


@st.cache_data(ttl=7 * 24 * 3600, max_entries=400, show_spinner=False)
def _index_past(day: date) -> dict[str, float]:
    return _index_rows(day)


@st.cache_data(ttl=12 * 3600, show_spinner=False)
def _index_recent(day: date) -> dict[str, float]:
    return _index_rows(day)


def _index_rows(day: date) -> dict[str, float]:
    text = _get(IDX_CLOSE.format(day))
    if not text:
        raise LookupError("no index file")
    out = {}
    for row in csv.DictReader(io.StringIO(text)):
        try:
            out[row["Index Name"].strip()] = float(row["Closing Index Value"])
        except (KeyError, ValueError, AttributeError):
            continue
    if "Nifty 50" not in out:
        raise LookupError("no NIFTY in the index file")
    return out


def rel_strength(day: str) -> pd.DataFrame:
    """By Symbol: RS 1W and RS 1M (RS_DAYS), the stock's % change minus NIFTY's, in points; empty if NSE's files
    can't be read."""
    end = date.fromisoformat(day)
    need = max(RS_DAYS.values()) + 1
    wanted = [d for d in (end - timedelta(days=k) for k in range(need * 2 + 10)) if d.weekday() < 5]
    with ThreadPoolExecutor(4) as pool:
        idx = list(pool.map(index_closes, wanted))
        cash = list(pool.map(bhav_full, wanted))
    days = [(i["Nifty 50"], c) for i, c in zip(idx, cash) if i and c][:need]
    if len(days) < 2 or not cash[0] or not idx[0]:
        return pd.DataFrame(columns=["Symbol", *RS_DAYS])
    nifty, now = days[0]
    out = {}
    for name, n in RS_DAYS.items():
        if len(days) <= n:
            continue
        n_then, then = days[n]
        market = nifty / n_then - 1
        for sym, v in now.items():
            if sym in then and then[sym][1] > 0:
                out.setdefault(sym, {})[name] = round((v[1] / then[sym][1] - 1 - market) * 100, 1)
    return pd.DataFrame([{"Symbol": s, **v} for s, v in out.items()], columns=["Symbol", *RS_DAYS])


# Market breadth: how many of the NIFTY 500 stocks take part in a move. Advances / declines (the close against the
# day before) and the % of them closing above their SMA 20 and SMA 50, each day of the last BREADTH_DAYS.
NIFTY500 = BASE + "content/indices/ind_nifty500list.csv"
BREADTH_DAYS = 15


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def nifty500() -> frozenset[str]:
    text = _get(NIFTY500)
    if not text:
        raise ValueError("NSE's NIFTY 500 list could not be read")
    return frozenset(r["Symbol"].strip() for r in csv.DictReader(io.StringIO(text)) if r.get("Symbol"))


@st.cache_data(ttl=3 * 3600, show_spinner=False)
def breadth(today: str) -> pd.DataFrame:
    """The NIFTY 500's breadth, a row a day (oldest first) for the last BREADTH_DAYS trading days: Day, Advances,
    Declines, A/D (advances / declines), Above SMA20 %, Above SMA50 %, NIFTY (its close); empty if NSE can't be
    read."""
    members = nifty500()
    end = date.fromisoformat(today)
    need = 50 + BREADTH_DAYS
    wanted = [d for d in (end - timedelta(days=k) for k in range(int(need * 1.6) + 10)) if d.weekday() < 5]
    with ThreadPoolExecutor(8) as pool:
        cash = list(pool.map(bhav_full, wanted))
        idx = list(pool.map(index_closes, wanted))
    days = sorted(((d, c, i) for d, c, i in zip(wanted, cash, idx) if c and i), key=lambda x: x[0])[-need:]
    if len(days) < 51 + 1:
        return pd.DataFrame()
    closes = {s: [c.get(s, (None, None))[1] for _, c, _ in days] for s in members}
    rows = []
    for k in range(max(51, len(days) - BREADTH_DAYS), len(days)):
        adv = dec = a20 = a50 = n20 = n50 = 0
        for series in closes.values():
            now, before = series[k], series[k - 1]
            if now is None:
                continue
            if before:
                adv += now > before
                dec += now < before
            for n, window in ((20, series[k - 19:k + 1]), (50, series[k - 49:k + 1])):
                if None not in window:
                    above = now > sum(window) / n
                    if n == 20:
                        n20, a20 = n20 + 1, a20 + above
                    else:
                        n50, a50 = n50 + 1, a50 + above
        d, _, i = days[k]
        rows.append({"Day": d, "Advances": adv, "Declines": dec, "A/D": round(adv / dec, 2) if dec else None,
                     "Above SMA20 %": round(100 * a20 / n20, 1) if n20 else None,
                     "Above SMA50 %": round(100 * a50 / n50, 1) if n50 else None,
                     "NIFTY": (i or {}).get("Nifty 50")})
    return pd.DataFrame(rows)


# NIFTY / BANKNIFTY: an index isn't delivered, so its delivery % is its stocks' (NSE's lists), weighted by the
# money traded in each (turnover). It moves far less than a stock's (NIFTY: 46 to 73%, median 55, May to Dec
# 2026), so its 🔥 is INDEX_HOT times its 5-day average (about one day a month), with no minimum.
INDEX_LISTS = {"NIFTY": BASE + "content/indices/ind_nifty50list.csv",
               "BANKNIFTY": BASE + "content/indices/ind_niftybanklist.csv"}
INDEX_HOT = 1.15


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def index_members(name: str) -> frozenset[str]:
    text = _get(INDEX_LISTS[name])
    if not text:
        raise ValueError(f"NSE's {name} stock list could not be read")
    return frozenset(r["Symbol"].strip() for r in csv.DictReader(io.StringIO(text)) if r.get("Symbol"))


def index_pct(name: str, full: dict) -> float | None:
    """The index's delivery % on a day (bhav_full): its stocks' delivered value ÷ traded value."""
    members = index_members(name)
    pairs = [(v[0], v[2]) for s, v in full.items() if s in members]
    money = sum(t for _, t in pairs)
    return round(sum(p * t for p, t in pairs) / money, 1) if money else None


@st.cache_data(ttl=3 * 3600, show_spinner=False)
def index_delivery(today: str) -> dict[str, dict]:
    """{NIFTY / BANKNIFTY: {"day", "pct", "avg" (the AVG_DAYS days before), "hot"}} on the last trading day with a
    file; an index left out when NSE's files can't be read."""
    end = date.fromisoformat(today)
    wanted = [d for d in (end - timedelta(days=k) for k in range(AVG_DAYS * 2 + 6)) if d.weekday() < 5]
    with ThreadPoolExecutor(4) as pool:
        got = list(pool.map(bhav_full, wanted))
    days = sorted(((d, g) for d, g in zip(wanted, got) if g), key=lambda x: x[0])[-(AVG_DAYS + 1):]
    out = {}
    for name in INDEX_LISTS:
        try:
            pcts = [index_pct(name, g) for _, g in days]
        except ValueError:
            continue
        if not pcts or pcts[-1] is None:
            continue
        past = [p for p in pcts[:-1] if p is not None]
        avg = round(sum(past) / len(past), 1) if past else None
        out[name] = {"day": days[-1][0].isoformat(), "pct": pcts[-1], "avg": avg,
                     "hot": bool(avg and pcts[-1] >= INDEX_HOT * avg)}
    return out


def delivery_of(symbol: str) -> dict | None:
    """{"day", "pct", "avg", "hot"} of a stock or NIFTY / BANKNIFTY on the last trading day, or None."""
    today = datetime.now(IST).date().isoformat()
    if symbol in INDEX_LISTS:
        return index_delivery(today).get(symbol)
    day, frame = delivery(today)
    mine = frame[frame["Symbol"] == symbol]
    if not day or mine.empty:
        return None
    avg = mine["Deliv 5D avg"].iloc[0]
    return {"day": day, "pct": float(mine["Deliv %"].iloc[0]), "avg": float(avg) if pd.notna(avg) else None,
            "hot": mine["Deliv"].iloc[0] == "🔥"}


@st.cache_data(ttl=3 * 3600, show_spinner=False)
def delivery(today: str) -> tuple[str | None, pd.DataFrame]:
    """(the last trading day with a file, a table by Symbol: "Deliv %" that day, "Deliv 5D avg" over the AVG_DAYS
    days before it, and "Deliv" 🔥 when it is HOT times the average and at least HOT_MIN)."""
    end = date.fromisoformat(today)
    wanted = [d for d in (end - timedelta(days=k) for k in range(AVG_DAYS * 2 + 6)) if d.weekday() < 5]
    with ThreadPoolExecutor(4) as pool:
        got = list(pool.map(bhav_day, wanted))
    days = sorted(((d, g) for d, g in zip(wanted, got) if g), key=lambda x: x[0])[-(AVG_DAYS + 1):]
    if not days:
        return None, pd.DataFrame(columns=["Symbol", "Deliv %", "Deliv 5D avg", "Deliv"])
    last_day, last = days[-1]
    before = [g for _, g in days[:-1]]
    rows = []
    for symbol, pct in last.items():
        past = [g[symbol] for g in before if symbol in g]
        avg = sum(past) / len(past) if past else None
        rows.append({"Symbol": symbol, "Deliv %": round(pct, 1), "Deliv 5D avg": round(avg, 1) if avg else None,
                     "Deliv": "🔥" if avg and pct >= HOT * avg and pct >= HOT_MIN else ""})
    return last_day.isoformat(), pd.DataFrame(rows)


@st.cache_data(ttl=15 * 60, show_spinner=False)
def company_pct(day: str) -> dict[str, float]:
    """{symbol: the day's delivered shares as a % of all the company's shares}; empty if NSE couldn't be read."""
    shares, full = total_shares(date.fromisoformat(day)), bhav_full(date.fromisoformat(day)) or {}
    return {s: round(100 * v[6] / shares[s], 3) for s, v in full.items() if s in shares}


@st.cache_data(ttl=15 * 60, show_spinner=False)
def delivered_times(day: str) -> dict[str, float]:
    """{symbol: what was delivered on `day` (shares x close, so a split doesn't show as a jump) as a multiple of the
    average day's over the AVG_DAYS trading days before}: under 1, a high delivery % is only a quiet day's."""
    end = date.fromisoformat(day)
    before = [g for g in (bhav_full(d) for d in (end - timedelta(days=k) for k in range(1, AVG_DAYS * 2 + 6))
                          if d.weekday() < 5) if g][:AVG_DAYS]
    out = {}
    for s, v in (bhav_full(end) or {}).items():
        past = [g[s][6] * g[s][1] for g in before if s in g]
        if sum(past) > 0:
            out[s] = round(v[6] * v[1] * len(past) / sum(past), 2)
    return out


@st.cache_data(ttl=15 * 60, show_spinner=False)
def delivered_before(day: str) -> dict[str, float]:
    """{symbol: the value delivered on `day` as a multiple of the trading day before's}; without those that didn't
    trade (or had nothing delivered) that day."""
    end = date.fromisoformat(day)
    prev = next((g for g in (bhav_full(d) for d in (end - timedelta(days=k) for k in range(1, 11))
                             if d.weekday() < 5) if g), {})
    return {s: round(v[6] * v[1] / (prev[s][6] * prev[s][1]), 2) for s, v in (bhav_full(end) or {}).items()
            if s in prev and prev[s][6] * prev[s][1] > 0}


def big_delivered(styler):
    """The styled table with the DELIVERED_TIMES over BIG_DELIVERED in green."""
    return styler.map(lambda v: "background-color: #bbf7d0; color: #14532d; font-weight: 600"
                      if v > BIG_DELIVERED else "", subset=[DELIVERED_TIMES])


@st.cache_data(ttl=15 * 60, show_spinner=False)
def turnovers(day: str) -> tuple[dict[str, float], dict[str, float], dict[str, float]]:
    """({symbol: ₹ lakh traded on `day`}, {symbol: ₹ lakh a day on average over the AVG_DAYS trading days before},
    {symbol: ₹ lakh traded in its week so far, Monday to `day` together})."""
    end = date.fromisoformat(day)
    daily = {s: round(v[2]) for s, v in (bhav_full(end) or {}).items()}
    before = [g for g in (bhav_full(d) for d in (end - timedelta(days=k) for k in range(1, AVG_DAYS * 2 + 6))
                          if d.weekday() < 5) if g][:AVG_DAYS]
    seen = {s: [g[s][2] for g in before if s in g] for s in daily}
    usual = {s: round(sum(v) / len(v)) for s, v in seen.items() if v}
    week: dict[str, float] = {}
    for d in (end - timedelta(days=k) for k in range(end.weekday() + 1)):
        for s, v in (bhav_full(d) or {}).items() if d.weekday() < 5 else ():
            week[s] = week.get(s, 0.0) + v[2]
    return daily, usual, {s: round(v) for s, v in week.items()}


def add_delivery(table: pd.DataFrame, key: str = "Symbol", after: str | None = None) -> pd.DataFrame:
    """`table` with the delivery columns (delivery(), company_pct(), turnovers()) after `after` (default: `key`); as it is if it has them already,
    NSE can't be read or none of its symbols is a stock NSE lists."""
    if table is None or table.empty or key not in table or "Deliv %" in table:  # already has them
        return table
    day, frame = delivery(datetime.now(IST).date().isoformat())
    if frame.empty or not table[key].isin(frame["Symbol"]).any():  # NSE can't be read, or no stocks (indices ...)
        return table
    remember(*delivery(datetime.now(IST).date().isoformat()))  # the day's 🔥 stocks, for the charts
    frame = frame.assign(**{"Company %": frame["Symbol"].map(company_pct(day)).astype(float),
                            DELIVERED_TIMES: frame["Symbol"].map(delivered_times(day)).astype(float),
                            DELIVERED_PREV: frame["Symbol"].map(delivered_before(day)).astype(float),
                            **{c: frame["Symbol"].map(t).astype(float) for c, t in zip(TURNOVERS, turnovers(day))}})
    out = table
    merged = out.merge(frame.rename(columns={"Symbol": key}), on=key, how="left")
    where = list(out.columns).index(after or key) + 1
    cols = list(out.columns)
    return merged[cols[:where] + ["Deliv", "Deliv %", DELIVERED_TIMES, DELIVERED_PREV, "Company %", "Deliv 5D avg", *TURNOVERS] + cols[where:]]


def delivery_text(symbol: str) -> str | None:
    """"72.2% 🔥 (5-day avg 43.1%) on Wed 09 Dec" for a stock or index, or None."""
    try:
        d = delivery_of(symbol)
    except Exception:
        return None
    if not d:
        return None
    return (f"{d['pct']:.1f}%{' 🔥' if d['hot'] else ''}"
            + (f" (5-day avg {d['avg']:.1f}%)" if d["avg"] else "") + f" on {date.fromisoformat(d['day']):%a %d %b}")


def delivery_note() -> str:
    day, frame = delivery(datetime.now(IST).date().isoformat())
    if not day:
        return "Delivery %: NSE's file couldn't be read just now."
    return (f"Deliv %: the share of {date.fromisoformat(day):%a %d %b}'s traded shares actually delivered (NSE); "
            f"5D avg: the {AVG_DAYS} trading days before; 🔥 at least {HOT:g}× its average and {HOT_MIN:g}%+ "
            "(heavy real buying or selling, not intraday churn).")


@st.cache_data(ttl=3 * 3600, show_spinner=False)
def deals() -> pd.DataFrame:
    """The last trading day's bulk and block deals: Date, Kind, Symbol, Client, Side, Quantity, Price, Value (₹ cr)."""
    rows = []
    for kind, url in DEALS.items():
        text = _get(url)
        if not text:
            continue
        for r in csv.DictReader(io.StringIO(text)):
            r = {k.strip(): (v or "").strip() for k, v in r.items() if k}
            try:
                qty = int(float(r["Quantity Traded"].replace(",", "")))
                price = float(r["Trade Price / Wght. Avg. Price"].replace(",", ""))
            except (KeyError, ValueError):
                continue
            rows.append({"Date": r.get("Date", ""), "Kind": kind, "Symbol": r.get("Symbol", ""),
                         "Client": r.get("Client Name", ""), "Side": r.get("Buy/Sell", "").title(),
                         "Quantity": qty, "Price": price, "Value (₹ cr)": round(qty * price / 1e7, 2)})
    frame = pd.DataFrame(rows, columns=["Date", "Kind", "Symbol", "Client", "Side", "Quantity", "Price", "Value (₹ cr)"])
    # A big block trade is in both lists (it is also over 0.5% of the company): one row, "Block + bulk".
    same = ["Symbol", "Client", "Side", "Quantity"]
    both = frame.duplicated(same, keep=False)
    frame.loc[both, "Kind"] = "Block + bulk"
    return frame.drop_duplicates(same).reset_index(drop=True)


COLUMNS = {"Deliv": st.column_config.TextColumn("Deliv", width="small",
                                                help=f"🔥: delivery % at least {HOT:g}× its {AVG_DAYS}-day average and "
                                                     f"{HOT_MIN:g}%+ (NSE, last trading day)"),
           "Deliv %": st.column_config.NumberColumn("Deliv %", format="%.1f",
                                                    help="The share of the last trading day's traded shares actually "
                                                         "delivered (NSE)"),
           "Deliv 5D avg": st.column_config.NumberColumn("Deliv 5D avg", format="%.1f",
                                                         help=f"Delivery % averaged over the {AVG_DAYS} trading days "
                                                              "before"),
           DELIVERED_TIMES: st.column_config.NumberColumn(
               DELIVERED_TIMES, format="%.1f×",
               help=f"The value delivered that day against the average day's over the {AVG_DAYS} trading days before. "
                    "Under 1×: less than usual was delivered, however high the delivery %. Green: more than "
                    f"{BIG_DELIVERED:g}×. Shows size, not whether it's buying or selling"),
           DELIVERED_PREV: st.column_config.NumberColumn(
               DELIVERED_PREV, format="%.1f×",
               help="The value delivered that day against the trading day before's. One day can itself be unusually busy "
                    f"or quiet: read it with {DELIVERED_TIMES}"),
           "Turnover ₹ lakh": st.column_config.NumberColumn(
               "Turnover ₹ lakh", format="localized",
               help="The last trading day's shares traded × price, in ₹ lakh (100 lakh = 1 crore)"),
           "5D avg turnover ₹ lakh": st.column_config.NumberColumn(
               "5D avg turnover ₹ lakh", format="localized",
               help=f"The average day's over the {AVG_DAYS} trading days before, to compare the day's with"),
           "Week turnover ₹ lakh": st.column_config.NumberColumn(
               "Week turnover ₹ lakh", format="localized",
               help="This week's so far: Monday to the last trading day added together, in ₹ lakh"),
           "Company %": st.column_config.NumberColumn("% of company delivered", format="%.3f",
                                                      help="The last trading day's delivered shares out of all the "
                                                           "company's shares, the promoters' included (NSE)")}


# --- The 🔥 days remembered: delivery/hot.json on the auto-trader-data branch, {symbol: {day: [delivery %, its
# 5-day average]}}, for the charts' marks. Added once a day (the first page that reads delivery()); backfilled for
# the months before by backfill_hot.py.
HOT_FILE = "delivery/hot.json"
# The OI spurts (OI_SPURT %+ futures OI in a day), for the charts' ⚡ marks: {symbol: {day: [OI %, price %]}}.
# Added once a day (with the 🔥 days); backfilled from June 2026 once.
SPURTS_FILE = "delivery/oi_spurts.json"
# The Weekly 🔥 weeks (weekly()), for the Weekly chart's marks: {symbol: {the week's Monday: [week %, 4-week
# average, the last day it was worked out on]}}. A week in progress is worked out again each day: a stock 🔥 on
# Tuesday but not by Friday is taken out. Backfilled from June 2026 once.
WEEKS_FILE = "delivery/hot_weeks.json"
# The days a stock's delivered value was more than BIG_DELIVERED times its usual (delivered_times), for the charts'
# ■ marks: {symbol: {day: [times, delivery %]}}. Added once a day; backfilled from June 2026 once.
BIG_FILE = "delivery/big_delivered.json"
BIG_MIN_TURNOVER = 500.0  # ₹ lakh traded that day at least (₹5 crore): the thinly traded stocks' "2×" is noise


def _hot_url(file: str = HOT_FILE) -> str:
    import dhan_data as dd

    return f"https://api.github.com/repos/{dd.SHARED_REPO}/contents/{file}"


def _hot_read(file: str = HOT_FILE) -> tuple[dict, str | None]:
    import dhan_data as dd

    reply = requests.get(_hot_url(file), params={"ref": dd.SHARED_BRANCH}, headers=dd._github_headers(), timeout=20)
    if reply.status_code == 404:
        return {}, None
    reply.raise_for_status()
    meta = reply.json()
    if meta.get("content"):
        return json.loads(base64.b64decode(meta["content"]) or b"{}"), meta.get("sha")
    raw = requests.get(_hot_url(file), params={"ref": dd.SHARED_BRANCH},
                       headers={**dd._github_headers(), "Accept": "application/vnd.github.raw+json"}, timeout=30)
    raw.raise_for_status()
    return raw.json(), meta.get("sha")


@st.cache_data(ttl=15 * 60, show_spinner=False)
def hot_days() -> dict[str, dict[str, list[float]]]:
    """{symbol: {ISO day: [delivery %, 5-day average]}} of the 🔥 days remembered ({} if it can't be read); read
    again every 15 minutes, so days added from outside this app (a backfill) show soon."""
    try:
        return _hot_read()[0]
    except (requests.RequestException, ValueError):
        return {}


@st.cache_data(ttl=15 * 60, show_spinner=False)
def hot_weeks() -> dict[str, dict[str, list]]:
    """{symbol: {the week's Monday: [week %, 4-week average, worked out on]}} of the Weekly 🔥 weeks ({} if it
    can't be read)."""
    try:
        return _hot_read(WEEKS_FILE)[0]
    except (requests.RequestException, ValueError):
        return {}


@st.cache_data(ttl=15 * 60, show_spinner=False)
def big_days() -> dict[str, dict[str, list[float]]]:
    """{symbol: {day: [delivered vs usual ×, delivery %]}} of the big delivery days saved ({} if it can't be read)."""
    try:
        return _hot_read(BIG_FILE)[0]
    except (requests.RequestException, ValueError):
        return {}


def day_big(day: str) -> dict[str, list[float]] | None:
    """{symbol: [delivered vs usual ×, delivery %]} of `day`'s stocks over BIG_DELIVERED (and BIG_MIN_TURNOVER
    traded), or None (no file yet)."""
    full = bhav_full(date.fromisoformat(day))
    if not full:
        return None
    return {s: [t, full[s][0]] for s, t in delivered_times(day).items()
            if t > BIG_DELIVERED and s in full and full[s][2] >= BIG_MIN_TURNOVER}


@st.cache_resource
def _big_saved() -> set[str]:
    return set()  # the days this app process has saved (or found saved) already


def remember_big(day: str) -> None:
    """Save `day`'s big delivery days to BIG_FILE once (quietly: the page goes on if GitHub fails)."""
    if day in _big_saved():
        return
    _big_saved().add(day)
    if any(day in days for days in big_days().values()):
        return
    try:
        rows = day_big(day)
    except Exception:
        return
    if rows:
        save_hot({s: {day: v} for s, v in rows.items()}, f"Delivered {BIG_DELIVERED:g}x+: {day}", BIG_FILE)


@st.cache_data(ttl=15 * 60, show_spinner=False)
def oi_spurts() -> dict[str, dict[str, list[float]]]:
    """{symbol: {day: [OI %, price %]}} of the OI spurts saved ({} if it can't be read)."""
    try:
        return _hot_read(SPURTS_FILE)[0]
    except (requests.RequestException, ValueError):
        return {}


def day_spurts(day: str) -> dict[str, list[float]] | None:
    """{symbol: [OI %, price %]} of `day`'s OI spurts, or None (NSE's F&O or cash file not out yet)."""
    end = date.fromisoformat(day)
    oi, cash = fo_oi(end), bhav_full(end)
    prev = next((g for g in (bhav_full(end - timedelta(days=k)) for k in range(1, 8)
                             if (end - timedelta(days=k)).weekday() < 5) if g), None)
    if not oi or not cash or not prev:
        return None
    out = {}
    for sym, (now, chg) in oi.items():
        if sym in cash and sym in prev and now - chg > 0 and abs(chg / (now - chg)) * 100 >= OI_SPURT:
            out[sym] = [round(chg / (now - chg) * 100, 1), round((cash[sym][1] / prev[sym][1] - 1) * 100, 2)]
    return out


@st.cache_resource
def _spurts_saved() -> set[str]:
    return set()  # the days this app process has saved the OI spurts of


@st.cache_resource
def _spurts_tried() -> dict[str, float]:
    return {}  # day: when its F&O file was last looked for


def remember_spurts(day: str) -> None:
    """Save `day`'s OI spurts to SPURTS_FILE once (quietly; tried again later if NSE's F&O file isn't out)."""
    if day in _spurts_saved():
        return
    if any(day in days for days in oi_spurts().values()):
        _spurts_saved().add(day)
        return
    import time

    if time.time() - _spurts_tried().get(day, 0) < 30 * 60:
        return  # looked for its F&O file in the last half hour
    _spurts_tried()[day] = time.time()
    try:
        rows = day_spurts(day)
    except Exception:
        return
    if rows is None:
        return
    _spurts_saved().add(day)
    if rows:
        save_hot({s: {day: v} for s, v in rows.items()}, f"OI spurts: {day}", SPURTS_FILE)


def hot_rows(frame: pd.DataFrame) -> dict[str, list[float]]:
    """{symbol: [delivery %, average]} of a delivery() table's 🔥 rows."""
    hot = frame[frame["Deliv"] == "🔥"]
    return {s: [float(p), float(a)] for s, p, a in zip(hot["Symbol"], hot["Deliv %"], hot["Deliv 5D avg"])}


def save_hot(new: dict[str, dict[str, list[float]]], message: str, file: str = HOT_FILE,
             week: str | None = None) -> str | None:
    """Merge {symbol: {day: [pct, avg]}} into HOT_FILE (or file); an error message, or None. week: WEEKS_FILE's
    week being worked out again, its old entries taken out first."""
    import dhan_data as dd

    if not dd.secret("GITHUB_TOKEN"):
        return "no GITHUB_TOKEN"
    for _ in range(3):
        try:
            saved, sha = _hot_read(file)
            if week:
                for days in saved.values():
                    days.pop(week, None)
                saved = {symbol: days for symbol, days in saved.items() if days}
            for symbol, days in new.items():
                saved.setdefault(symbol, {}).update(days)
            body = {"message": message, "branch": dd.SHARED_BRANCH,
                    "content": base64.b64encode(json.dumps(saved, separators=(",", ":"), sort_keys=True)
                                                .encode()).decode()}
            if sha:
                body["sha"] = sha
            reply = requests.put(_hot_url(file), json=body, headers=dd._github_headers(), timeout=30)
        except (requests.RequestException, ValueError) as e:
            return str(e)
        if reply.status_code in (200, 201):
            {WEEKS_FILE: hot_weeks, SPURTS_FILE: oi_spurts, BIG_FILE: big_days}.get(file, hot_days).clear()
            return None
        if reply.status_code not in (409, 422):
            return f"HTTP {reply.status_code}"
    return "the file kept changing"


@st.cache_resource
def _remembered() -> set[str]:
    return set()  # the days this app process has added already


def remember(day: str | None, frame: pd.DataFrame) -> None:
    """Add `day`'s 🔥 stocks to HOT_FILE, once a day (quietly: the page goes on if GitHub fails)."""
    if day:
        remember_spurts(day)  # its own once-a-day check: NSE's F&O file can come out after the cash one
        remember_big(day)
    if not day or day in _remembered() or frame.empty:
        return
    _remembered().add(day)
    remember_week(day)
    if any(day in days for days in hot_days().values()):
        return  # saved already (another app process, or the backfill)
    rows = hot_rows(frame)
    try:
        rows |= {name: [v["pct"], v["avg"]] for name, v in index_delivery(day).items()
                 if v["hot"] and v["day"] == day}
    except Exception:  # the stocks are saved without the indices
        pass
    if rows:
        save_hot({s: {day: v} for s, v in rows.items()}, f"Delivery 🔥 days: {day}")


def remember_week(day: str) -> None:
    """Save `day`'s week's Weekly 🔥 stocks to WEEKS_FILE (worked out again each day of the week; quietly)."""
    monday = (date.fromisoformat(day) - timedelta(days=date.fromisoformat(day).weekday())).isoformat()
    saved = hot_weeks()
    if any(weeks.get(monday, [None] * 3)[2] == day for weeks in saved.values()):
        return  # worked out on this day already
    try:
        _, table = weekly(day)
    except Exception:
        return
    if table.empty:
        return
    hot = table[table["Week 🔥"]]
    new = {s: {monday: [float(p), float(a), day]} for s, p, a in zip(hot["Symbol"], hot["Week %"], hot["4W avg"])}
    before = {s for s, weeks in saved.items() if monday in weeks}
    if new or before:
        save_hot(new, f"Delivery 🔥 weeks: {monday} (as of {day})", WEEKS_FILE, week=monday)
