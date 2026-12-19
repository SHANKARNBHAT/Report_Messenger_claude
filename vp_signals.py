"""
Volume profile signals: the Volume profile tab of the Option chain page's signals (signal_options.py; the F&O
stocks) and the VOLUME PROFILE tab of Technical Triggers (chartink_dashboard.py; every company on NSE's cash market).

2 year VP / 1 year VP: the price between the VAL and the POC of that volume profile, and above the daily SMA 50.
SMA crosses: every stock that crossed above its SMA 20 or 50, daily or weekly, and whether it crossed above or below
its 1 year and 2 year POC. All: the newest cross first, and only while the price is still above the SMA.

Data: cash_vp.py's nightly file; the F&O stocks' levels are volume_profile_levels.json's (volume_profile.py, from
finer bars). In market hours the price is live (Dhan quotes, kept a minute) and counts as today's close in the SMAs.
"""

from __future__ import annotations

import time
from datetime import date, datetime
from urllib.parse import quote

import pandas as pd
import requests
import streamlit as st

import chartink_dashboard as cd
import dhan_data as dd
import futures_simulator as fs
import lazy_tabs
import option_snapshot as snap

FILE = "cash-vp/levels.json"  # cash_vp.py's, on the auto-trader-data branch
PERIODS = {"2 year VP": "2Y", "1 year VP": "1Y"}
CROSSES = "SMA crosses"
QUOTES = 1000  # stocks in one Dhan quote request
WITHIN = {"All": None, "Last 5 days": 5, "Last 10 days": 10, "Last 20 days": 20}  # trading days since the cross
CANDLES = {"Latest candle": 1, "Last 3": 3, "Last 5": 5, "Last 10": 10}  # SMA crosses: days or weeks
SIDES = {"All": None, "Above both POCs": "▲", "Below both POCs": "▼"}
ABOVE, BELOW = "▲ Above POC", "▼ Below POC"
TRADED = {"All": 0, "₹1 cr+": 1, "₹5 cr+": 5, "₹25 cr+": 25, "₹100 cr+": 100}


@st.cache_data(ttl=600, show_spinner=False)
def saved() -> dict:
    """cash_vp.py's file, the F&O stocks ("fno": True) with volume_profile_levels.json's levels."""
    reply = fs.data_file(FILE)
    reply.raise_for_status()
    found = reply.json()
    for level in cd.fetch_volume_profile()["stocks"]:
        row = found["stocks"].get(level["Symbol"])
        if row:
            row["fno"] = True
            row |= {f"{p} {k}": level[f"{p} {k}"] for p in PERIODS.values() for k in ("VAL", "POC")
                    if level.get(f"{p} {k}")}
    return found


@st.cache_data(ttl=60, show_spinner=False)
def live_prices(ids: tuple[tuple[str, int], ...]) -> dict[str, float]:
    """{symbol: last price} from Dhan, QUOTES stocks a request; those of a failed request are left out (their last
    closes are used)."""
    found = {}
    for k in range(0, len(ids), QUOTES):
        part = ids[k:k + QUOTES]
        if k:
            time.sleep(1.1)  # Dhan takes one quote request a second
        try:
            data = dd.post("/marketfeed/quote", {"NSE_EQ": [sid for _, sid in part]})
        except dd.DhanError:
            continue
        quotes = (data.get("data") or {}).get("NSE_EQ") or {}
        found |= {s: float(quotes[str(i)]["last_price"]) for s, i in part
                  if (quotes.get(str(i)) or {}).get("last_price")}
    return found


def crossed(stocks: dict[str, dict], kind: str, live: dict[str, float], made_to: str, today: str) -> list[dict]:
    """The stocks above their SMA now, the newest cross first (then the most traded). `kind`: D or W (daily, weekly)
    and the SMA's length, e.g. "D50". With a live price, it is the close of today's candle (the running week's)."""
    length = int(kind[1:])
    same = kind[0] == "W" and date.fromisoformat(made_to).isocalendar()[:2] == date.fromisoformat(today).isocalendar()[:2]
    found = []
    for symbol, r in stocks.items():
        if kind not in r:
            continue
        sma, oldest, above, day, ago, at = r[kind]
        price = r["close"]
        if symbol in live and made_to < today:
            price, before = live[symbol], price
            sma += (price - (before if same else oldest)) / length  # a running week's close is replaced
            if price > sma:
                if not above:
                    day, ago, at = today, 0, price
                elif same and ago == 0:  # crossed in this week's candle, which now closes at the live price
                    day, at = today, price
                elif ago is not None and not same:
                    ago += 1
            above = price > sma
        if above:
            found.append({"symbol": symbol, "price": price, "sma": sma, "day": day, "ago": ago, "cr": r["cr"],
                          **{f"{p} {k}": r.get(f"{p} {k}") for p in PERIODS.values() for k in ("VAL", "POC")},
                          # where it crossed: the close of the candle that crossed against the POC
                          **{p: "" if at is None or r.get(f"{p} POC") is None else
                             ABOVE if at >= r[f"{p} POC"] else BELOW for p in PERIODS.values()}})
    return sorted(found, key=lambda r: (r["ago"] is None, r["ago"] or 0, -r["cr"], r["symbol"]))


def _tabs(key: str, draw, fno: bool, note: str) -> None:
    """The three tabs; draw(table, key) draws a table (a Symbol column of plain names). `fno`: the F&O stocks only,
    without the choice of how much is traded a day."""
    try:
        data = saved()
        stocks, made_to = data["stocks"], data["to"]
    except (requests.RequestException, OSError, ValueError, KeyError) as exc:
        st.error(f"Could not read the volume profile signals: {exc}")
        return
    if fno:
        stocks = {s: r for s, r in stocks.items() if r.get("fno")}
    live = {}
    if snap.market_open():
        with st.spinner("Reading the live prices..."):
            live = live_prices(tuple(sorted((s, r["id"]) for s, r in stocks.items() if "id" in r)))
    if not fno:
        least = TRADED[st.segmented_control("Traded a day (20-day average)", list(TRADED), default="All",
                                            key=f"{key}-traded", help="Leaves out the stocks that trade less: small "
                                            "ones are hard to buy or sell at the price shown") or "All"]
        stocks = {s: r for s, r in stocks.items() if r["cr"] >= least}
    today = datetime.now(dd.IST).date().isoformat()
    for tab, name in zip(lazy_tabs.tabs([*PERIODS, CROSSES], key=key), [*PERIODS, CROSSES]):
        with tab:
            if tab.open and name == CROSSES:
                _crosses(key, draw, stocks, live, made_to, today)
            elif tab.open:
                _inside(key, draw, stocks, live, made_to, today, name, PERIODS[name])
    st.caption(("Price: live, refreshed every minute, and counted as the close of today's candle, so a cross dated "
                "today can still go back before 3:30 PM. " if live else
                f"Price: the close of {date.fromisoformat(made_to):%a %d %b}. ") + note)


def _inside(key: str, draw, stocks: dict, live: dict, made_to: str, today: str, name: str, period: str) -> None:
    within = st.segmented_control("Crossed above the 50 SMA", list(WITHIN), default="All", key=f"{key}-within") or "All"
    found = [r for r in crossed(stocks, "D50", live, made_to, today)
             if r[f"{period} VAL"] is not None and r[f"{period} POC"] is not None
             and r[f"{period} VAL"] <= r["price"] < r[f"{period} POC"]
             and (WITHIN[within] is None or (r["ago"] is not None and r["ago"] < WITHIN[within]))]
    when = "" if WITHIN[within] is None else f", crossed in the {within.lower()}"
    st.markdown(f"**{len(found)} stock(s)** between the {name.removesuffix(' VP')} VAL and POC and above the daily "
                f"50 SMA{when}, newest cross first")
    if not found:
        st.caption("None right now.")
        return
    table = _frame(found, "50 SMA", "D")
    table[f"{period} VAL"] = [r[f"{period} VAL"] for r in found]
    table[f"{period} POC"] = [r[f"{period} POC"] for r in found]
    table["To POC %"] = [100 * (r[f"{period} POC"] / r["price"] - 1) for r in found]
    draw(table, f"{key}-{period}-{within}")
    st.caption("Crossed: the day the close went above the 50 SMA; it has stayed above since. Days ago: trading days, "
               "0 is the latest. To POC %: how far the POC is above the price.")


def _crosses(key: str, draw, stocks: dict, live: dict, made_to: str, today: str) -> None:
    cols = st.columns([1, 1.2, 2, 2])
    length = cols[0].segmented_control("SMA", [20, 50], default=50, key=f"{key}-x-sma") or 50
    frame = cols[1].segmented_control("Candles", ["Daily", "Weekly"], default="Daily", key=f"{key}-x-frame") or "Daily"
    back = cols[2].segmented_control("Crossed in", list(CANDLES), default="Last 3", key=f"{key}-x-back") or "Last 3"
    side = cols[3].segmented_control("Where it crossed", list(SIDES), default="All", key=f"{key}-x-side") or "All"
    found = [r for r in crossed(stocks, f"{frame[0]}{length}", live, made_to, today)
             if r["ago"] is not None and r["ago"] < CANDLES[back] and (r["1Y"] or r["2Y"])
             and (SIDES[side] is None or (r["1Y"][:1] == r["2Y"][:1] == SIDES[side]))]
    unit = "day" if frame == "Daily" else "week"
    when = f"on the latest {unit}" if CANDLES[back] == 1 else f"in the last {CANDLES[back]} {unit}s"
    count = lambda p, mark: sum(r[p] == mark for r in found)
    st.markdown(f"**{len(found)} stock(s)** crossed above the {frame.lower()} {length} SMA {when} · "
                + " · ".join(f"{p}: {count(p, ABOVE)} above the POC, {count(p, BELOW)} below" for p in ("1Y", "2Y")))
    if not found:
        st.caption("None right now.")
        return
    table = _frame(found, f"{length} SMA", frame[0])
    for p in ("1Y", "2Y"):
        table[f"{p} POC"] = [r[f"{p} POC"] for r in found]
    draw(table, f"{key}-x-{length}-{frame}-{back}-{side}")
    st.caption(f"1Y / 2Y: whether the {unit} that crossed closed above or below the POC of the last 1 year / 2 years "
               "(today's POC). Blank: listed for less than that. Only stocks still above the SMA. Weekly: the running "
               "week counts with its latest price, so its cross is final only at Friday's close.")


def _frame(found: list[dict], sma: str, frame: str) -> pd.DataFrame:
    return pd.DataFrame({
        "Symbol": [r["symbol"] for r in found],
        "Price": [float(r["price"]) for r in found],
        "Crossed": [f"{date.fromisoformat(r['day']):{'%a %d %b' if frame == 'D' else 'Week to %d %b'}}" if r["day"]
                    else "Long ago" for r in found],
        "Days ago" if frame == "D" else "Weeks ago": pd.array([r["ago"] for r in found], dtype="Int64"),
        "1Y": [r["1Y"] for r in found],
        "2Y": [r["2Y"] for r in found],
        sma: [r["sma"] for r in found],
        "Above SMA %": [100 * (r["price"] / r["sma"] - 1) for r in found],
        "₹ cr a day": [float(r["cr"]) for r in found],
    })


def _formats(table: pd.DataFrame) -> dict:
    text, number = st.column_config.TextColumn, st.column_config.NumberColumn
    return ({c: number(c, format="%+.2f" if c.endswith("%") else "%.2f") for c in table.columns
             if pd.api.types.is_float_dtype(table[c]) or c.endswith("POC")}
            | {c: number(c, format="%d") for c in table.columns if c.endswith(" ago")}
            | {p: text(p, help=f"Where it crossed: above or below the {p} POC") for p in ("1Y", "2Y")})


def show_cash(show_table) -> None:
    """Technical Triggers: the tables with that page's show_table (its chart choice and delivery columns)."""
    _tabs("vp-signals", lambda table, key: show_table(table, _formats(table), delivery_last=True), False,
          "Every company on NSE's cash market (no ETFs or SME stocks), worked out each evening. The F&O stocks' levels "
          "come from 15 / 60-minute bars, the others' from daily ones, so theirs are a little rougher. A stock listed "
          "for less than the 1 or 2 years has no levels for that period.")


def show_picker(listed: dict[str, dict], target_key: str, picked_key: str, link, columns: dict) -> None:
    """Option chain: ticking a row shows the stock's option chain when the page lists it. `link`: symbol -> its
    Chartink chart; `columns`: the Symbol and Chart columns' config."""
    def draw(table: pd.DataFrame, key: str) -> None:
        symbols = list(table["Symbol"])
        weekly = "Weeks ago" in table
        table.insert(1, "Chart", [f"/chart?stock={quote(s, safe='')}&tf={'W' if weekly else 'D'}" for s in symbols])
        table["Symbol"] = table["Symbol"].map(link)
        table.insert(0, "Price", table.pop("Price"))  # first, as in the RSI signals' tables

        def apply():
            picked = st.session_state[key].selection.rows
            if not picked or picked[0] >= len(symbols):
                return
            symbol = symbols[picked[0]]
            if symbol in listed:
                st.session_state[target_key] = symbol
                st.session_state.pop(picked_key, None)  # the RSI signal ticked before isn't this stock's
            else:
                st.toast(f"{symbol} is not in this page's Index / stock list (its ATR is too low). Use 📈 for its chart.")

        st.dataframe(table, key=key, on_select=apply, selection_mode="single-row", hide_index=True, width="stretch",
                     height=min(35 * (len(table) + 1) + 3, 360), column_config=_formats(table) | columns)

    _tabs("oc-vp", draw, True, "All F&O stocks, not only the high-ATR ones: ticking a row shows the stock's option "
                               "chain below if it is in the Index / stock list.")
