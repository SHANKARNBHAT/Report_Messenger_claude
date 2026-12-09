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

import csv
import io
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
IST = ZoneInfo("Asia/Kolkata")


def _get(url: str) -> str | None:
    try:
        reply = requests.get(url, headers=HEADERS, timeout=20)
    except requests.RequestException:
        return None
    return reply.text if reply.status_code == 200 else None


def bhav_day(day: date) -> dict[str, float] | None:
    """{symbol: delivery %} of the day's EQ series, or None (no file: a holiday or not published yet)."""
    text = _get(BHAV.format(day))
    if not text or "DELIV_PER" not in text:
        return None
    out = {}
    for row in csv.DictReader(io.StringIO(text), skipinitialspace=True):
        row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
        if row.get("SERIES") == "EQ":
            try:
                out[row["SYMBOL"]] = float(row["DELIV_PER"])
            except (KeyError, ValueError):  # "-": nothing delivered reported
                continue
    return out or None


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


def add_delivery(table: pd.DataFrame, key: str = "Symbol", after: str | None = None) -> pd.DataFrame:
    """`table` with the delivery columns (delivery()) after `after` (default: `key`); as it is if it has them already,
    NSE can't be read or none of its symbols is a stock NSE lists."""
    if table is None or table.empty or key not in table or "Deliv %" in table:  # already has them
        return table
    _, frame = delivery(datetime.now(IST).date().isoformat())
    if frame.empty or not table[key].isin(frame["Symbol"]).any():  # NSE can't be read, or no stocks (indices ...)
        return table
    out = table
    merged = out.merge(frame.rename(columns={"Symbol": key}), on=key, how="left")
    where = list(out.columns).index(after or key) + 1
    cols = list(out.columns)
    return merged[cols[:where] + ["Deliv", "Deliv %", "Deliv 5D avg"] + cols[where:]]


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
                                                              "before")}
