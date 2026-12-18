"""
NSE's bulk and block deals, kept day by day: who (by name) bought or sold how much of which stock.

Saved on the auto-trader-data branch by the Pre open workflow every trading morning (`python bulk_deals.py data`),
from NSE's public deals report (its CSV download: every row, where the JSON stops at 70):
  deals/YYYY-MM.json   {ISO day: [[kind, symbol, client, side, quantity, price], ...]}, every deal as NSE lists it
  deals/marks.json     {symbol: {ISO day: [[client, net ₹ crore, fund 0/1], ...]}}, the charts' ◆ deal marks
The first run goes back to FIRST; later runs fetch from a few days before the last saved one (NSE corrects late).

The app (OPTIONS: Pre open page, F&O stocks; CASH: Technical Triggers) shows them for a date range, one row per
day, stock and client: a trade NSE lists as both bulk and block counts once, and a client's several trades that
day are netted. A client who bought and sold about the same (a trading desk) is left out. Not a direction call:
who bought or sold, not what the price will do.
"""

from __future__ import annotations

import csv
import io
import json
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import requests
import streamlit as st

FOLDER = "deals"
MARKS = f"{FOLDER}/marks.json"
FIRST = date(2024, 12, 1)  # how far back the first run fetches (and the date range goes)
REFETCH_DAYS = 5  # the days before the last saved one fetched again
URL = "https://www.nseindia.com/api/historicalOR/bulk-block-short-deals"
KINDS = {"bulk_deals": "Bulk", "block_deals": "Block"}
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/131.0 Safari/537.36",
           "Accept": "text/csv,*/*", "Referer": "https://www.nseindia.com/report-detail/display-bulk-and-block-deals"}
DESK = 0.2  # a client whose net is under this share of what it traded (both ways) is a trading desk: left out
# A client counted as an institution by its name (a guess: NSE doesn't say who is what): these phrases anywhere,
# or these short words as whole words (so a person named ...AMC... isn't one).
FUND_PHRASES = ("MUTUAL FUND", "FUND", "INSURANCE", "ASSURANCE", "PENSION", "PROVIDENT", "AUTHORITY", "SOVEREIGN",
                "GOVERNMENT OF", "ASSET MANAGEMENT", "UNIT TRUST", "INVESTMENT TRUST", "MONETARY")
FUND_WORDS = {"MF", "AMC", "ETF", "ICAV", "VCC", "SICAV", "PTE", "PLC", "BANK"}


# --- Collecting (the Pre open workflow) --------------------------------------------------------------------------

def fetch(kind: str, start: date, end: date) -> dict[str, list[list]]:
    """NSE's `kind` deals (bulk_deals / block_deals) from start to end: {ISO day: [[kind, symbol, client, side,
    quantity, price], ...]}. Raises if NSE can't be read."""
    params = {"optionType": kind, "from": f"{start:%d-%m-%Y}", "to": f"{end:%d-%m-%Y}", "csv": "true"}
    for attempt in range(3):
        try:
            reply = requests.get(URL, params=params, headers=HEADERS, timeout=90)
            reply.raise_for_status()
            break
        except requests.RequestException:
            if attempt == 2:
                raise
            time.sleep(5)
    out: dict[str, list[list]] = {}
    rows = csv.reader(io.StringIO(reply.content.decode("utf-8-sig", "replace")))
    next(rows, None)  # the header
    for r in rows:
        if len(r) < 7:
            continue
        try:
            day = datetime.strptime(r[0].strip(), "%d-%b-%Y").date().isoformat()
            qty = int(float(r[5].replace(",", "")))
            price = float(r[6].replace(",", ""))
        except ValueError:
            continue
        out.setdefault(day, []).append([KINDS[kind], r[1].strip(), " ".join(r[3].split()), r[4].strip().title(),
                                        qty, price])
    return out


def months(start: date, end: date) -> list[tuple[date, date]]:
    """[start, end] cut at month ends."""
    out, d = [], start
    while d <= end:
        last = (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        out.append((d, min(last, end)))
        d = last + timedelta(days=1)
    return out


def is_fund(client: str) -> bool:
    """Whether the client looks like an institution (fund, insurer, pension or sovereign fund, foreign investor)."""
    name = client.upper()
    return any(p in name for p in FUND_PHRASES) or bool(FUND_WORDS & set(re.findall(r"[A-Z]+", name)))


def netted(day_rows: list[list]) -> dict[tuple[str, str], dict]:
    """One day's deals, a trade listed as both bulk and block once, then per (symbol, client): bought and sold
    shares and value, net value (₹ crore, + bought), the deal kinds and the average price of its bigger side."""
    seen: dict[tuple, str] = {}
    for kind, symbol, client, side, qty, price in day_rows:
        key = (symbol, client, side, qty, round(price, 2))
        seen[key] = "Block + bulk" if key in seen and seen[key] != kind else kind
    out: dict[tuple[str, str], dict] = {}
    for (symbol, client, side, qty, price), kind in seen.items():
        n = out.setdefault((symbol, client), {"bq": 0, "bv": 0.0, "sq": 0, "sv": 0.0, "kinds": set()})
        k = "b" if side == "Buy" else "s"
        n[k + "q"] += qty
        n[k + "v"] += qty * price
        n["kinds"].add(kind)
    for n in out.values():
        n["net"] = (n["bv"] - n["sv"]) / 1e7
        n["gross"] = (n["bv"] + n["sv"]) / 1e7
        n["desk"] = abs(n["net"]) <= DESK * n["gross"]
        q, v = (n["bq"], n["bv"]) if n["bv"] >= n["sv"] else (n["sq"], n["sv"])
        n["price"] = v / q if q else 0.0
        n["qty"] = n["bq"] - n["sq"]
    return out


def collect(folder: str) -> None:
    """Fetch the deals not saved yet (and the last REFETCH_DAYS again) into folder/deals, and rebuild the marks."""
    root = Path(folder) / FOLDER
    root.mkdir(parents=True, exist_ok=True)
    saved = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(root.glob("20??-??.json"))}
    last = max((d for days in saved.values() for d in days), default=None)
    start = date.fromisoformat(last) - timedelta(days=REFETCH_DAYS) if last else FIRST
    end = datetime.now(timezone.utc).date() + timedelta(days=1)  # IST may already be tomorrow: NSE just has nothing yet
    for a, b in months(start, end):
        got: dict[str, list[list]] = {}
        for kind in KINDS:
            for day, rows in fetch(kind, a, b).items():
                got.setdefault(day, []).extend(rows)
            time.sleep(1)
        if not got:
            continue
        month = saved.setdefault(f"{a:%Y-%m}", {})
        month.update(got)  # a day fetched again replaces what was saved for it
        (root / f"{a:%Y-%m}.json").write_text(json.dumps(dict(sorted(month.items())), separators=(",", ":")),
                                              encoding="utf-8")
        print(f"{a:%Y-%m}: {len(got)} days, {sum(map(len, got.values()))} deals")
    marks: dict[str, dict[str, list]] = {}
    for month in saved.values():
        for day, rows in month.items():
            for (symbol, client), n in netted(rows).items():
                if not n["desk"]:
                    marks.setdefault(symbol, {}).setdefault(day, []).append(
                        [client, round(n["net"], 2), int(is_fund(client))])
    (root / "marks.json").write_text(json.dumps(marks, separators=(",", ":")), encoding="utf-8")
    print(f"marks: {len(marks)} stocks, {sum(len(d) for d in marks.values())} stock days")


# --- The app ---------------------------------------------------------------------------------------------------

@st.cache_data(ttl=3600, show_spinner=False)
def month_file(month: str) -> dict[str, list[list]]:
    """A saved month (YYYY-MM), {} if there is none. Raises if GitHub can't be read (not cached)."""
    import nse_daily

    return nse_daily._hot_read(f"{FOLDER}/{month}.json")[0]


@st.cache_data(ttl=3600, show_spinner=False)
def marks() -> dict[str, dict[str, list]]:
    """{symbol: {day: [[client, net ₹ crore, fund], ...]}} for the charts ({} if it can't be read)."""
    import nse_daily

    try:
        return nse_daily._hot_read(MARKS)[0]
    except (requests.RequestException, ValueError):
        return {}


def table(start: date, end: date, only: set[str] | None = None) -> pd.DataFrame:
    """The netted deals from start to end, newest day first, then the biggest."""
    rows = []
    for a, _ in months(start, end):
        for day, day_rows in month_file(f"{a:%Y-%m}").items():
            if not start.isoformat() <= day <= end.isoformat():
                continue
            for (symbol, client), n in netted(day_rows).items():
                if only is not None and symbol not in only:
                    continue
                rows.append({"Date": day, "Stock": symbol, "Client": client, "Fund": is_fund(client),
                             "Action": "Both (desk)" if n["desk"] else "Bought" if n["net"] > 0 else "Sold",
                             "Net ₹ cr": round(n["net"], 2), "Traded ₹ cr": round(n["gross"], 2),
                             "Shares": n["qty"], "Avg price": round(n["price"], 2),
                             "Deal": next(iter(n["kinds"])) if len(n["kinds"]) == 1 else "Block + bulk",
                             "desk": n["desk"]})
    frame = pd.DataFrame(rows)
    if frame.empty:
        return frame
    frame["size"] = frame["Net ₹ cr"].abs()
    return frame.sort_values(["Date", "size"], ascending=[False, False]).drop(columns="size").reset_index(drop=True)


def show(only: set[str] | None = None, key: str = "deals", what: str = "") -> None:
    """The deals tab: a date range, funds-only and stock filters, and one row per day, stock and client."""
    today = date.today()
    left, mid, right = st.columns([2, 1.5, 1.5], vertical_alignment="bottom")
    picked = left.date_input("Dates", (today - timedelta(days=7), today), min_value=FIRST, max_value=today,
                             format="DD/MM/YYYY", key=f"{key}-dates")
    if not isinstance(picked, (tuple, list)) or len(picked) != 2:
        st.caption("Pick the last day of the range too.")
        return
    start, end = picked
    funds = mid.toggle("Institutions only", key=f"{key}-funds",
                       help="Clients that look like an institution by their name: mutual funds, insurers, pension "
                            "and sovereign funds, foreign funds and banks. A guess from the name, not NSE's label.")
    desks = mid.toggle("Trading desks too", key=f"{key}-desks",
                       help="Clients who bought and sold about the same that day (within 20% of what they traded): "
                            "intraday trading, not a position. Hidden unless on.")
    stock = right.text_input("Stock", key=f"{key}-stock", placeholder="All stocks (or type a symbol)").upper().strip()
    try:
        frame = table(start, end, only)
    except (requests.RequestException, ValueError):
        st.warning("The saved deals couldn't be read from GitHub; try again in a minute.")
        return
    if frame.empty:
        st.info(f"No {what}bulk or block deals saved between {start:%d %b} and {end:%d %b}. They are saved every "
                "trading morning at about 9:05, up to the day before.")
        return
    if not desks:
        frame = frame[~frame["desk"]]
    if funds:
        frame = frame[frame["Fund"]]
    if stock:
        frame = frame[frame["Stock"].str.contains(stock, regex=False)]
    frame = frame.drop(columns="desk")
    days = frame["Date"].nunique()
    bought, sold = frame.loc[frame["Net ₹ cr"] > 0, "Net ₹ cr"].sum(), -frame.loc[frame["Net ₹ cr"] < 0, "Net ₹ cr"].sum()
    st.markdown(f"**{len(frame)} {what}deals** on {days} day{'s' * (days != 1)}, {frame['Stock'].nunique()} stocks · "
                f"bought ₹{bought:,.1f} cr · sold ₹{sold:,.1f} cr")
    shown = frame.assign(
        Date=pd.to_datetime(frame["Date"]).dt.strftime("%a %d %b"),
        Stock=frame["Stock"].map(lambda s: f"/chart?stock={quote(s, safe='')}&tf=D"),
        Fund=frame["Fund"].map({True: "🏦", False: ""}),
        Action=frame["Action"].map({"Bought": "🟢 Bought", "Sold": "🔴 Sold", "Both (desk)": "⚪ Both (desk)"}))
    st.dataframe(shown, hide_index=True, width="stretch", height=min(35 * (len(shown) + 1) + 3, 600),
                 column_config={
                     "Stock": st.column_config.LinkColumn("Stock", display_text=r"stock=([^&]+)",
                                                          help="Opens this app's daily chart of the stock (◆ deal marks)"),
                     "Fund": st.column_config.TextColumn("Inst.", width="small",
                                                         help="🏦: looks like an institution by its name (a guess)"),
                     "Net ₹ cr": st.column_config.NumberColumn("Net ₹ cr", format="%.2f",
                                                              help="Bought minus sold that day, ₹ crore"),
                     "Traded ₹ cr": st.column_config.NumberColumn("Traded ₹ cr", format="%.2f",
                                                                 help="Bought plus sold that day, ₹ crore"),
                     "Shares": st.column_config.NumberColumn("Shares", format="%d", help="Net shares, + bought"),
                     "Avg price": st.column_config.NumberColumn("Avg price", format="%.2f"),
                     "Deal": st.column_config.TextColumn("Deal", help="Bulk: over 0.5% of the company in a day. "
                                                                       "Block: one trade of ₹10 crore+ in the block window. "
                                                                       "Block + bulk: one trade that is both, counted once"),
                 })
    st.caption("NSE's bulk and block deals, one row per day, stock and client: a trade listed as both bulk and block "
               "counts once, and a client's trades that day are netted. Who bought or sold, not where the price goes; "
               "a seller may be taking profit, a buyer may be a trader. Saved each trading morning up to the day before.")


if __name__ == "__main__":
    collect(sys.argv[1] if len(sys.argv) > 1 else "data")
