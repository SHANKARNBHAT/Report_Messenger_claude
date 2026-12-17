"""
Observation (a Pre open page tab): the stocks the user is watching for trend confirmation.

Each stock is saved with the day and price it was added, an optional "confirm above" and "invalid below" price
and a note (observation/list.json on the data branch, so every device shows the same list). Without levels, the
high and low of the stock's latest 🔥 delivery day (nse_daily.hot_days) are used: a close above the high, over
the SMA 20, confirms; a close below the low breaks it. Prices: Yahoo's daily candles (cash_stocks.daily_bars).

Every trading morning the Pre open workflow (python observation.py) adds the last trading day's tradeable 🔥
stocks by themselves ("auto": the 🔥 DELIVERY tab's filter, levels = that day's high / low) and drops the auto
ones older than AUTO_DAYS trading days that haven't closed above their level; the user's own stay.
"""

from __future__ import annotations

import base64
import json
from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st

IST = ZoneInfo("Asia/Kolkata")
FILE = "observation/list.json"
HOT_LOOKBACK = 120  # days: the latest 🔥 day within this is the default level
AUTO_DAYS = 20      # trading days an auto entry stays unless it closed above its 🔥 high


def fno() -> set[str]:
    """The futures (F&O) stocks (strike_steps.json, as the Pre open page's), empty if it can't be read."""
    import pre_open as po

    try:
        with open(po.IDS_FILE, encoding="utf-8") as f:
            return set(json.load(f)["ids"])
    except (OSError, ValueError, KeyError):
        return set()


def _url() -> str:
    import dhan_data as dd

    return f"https://api.github.com/repos/{dd.SHARED_REPO}/contents/{FILE}"


def _read() -> tuple[dict, str | None]:
    import dhan_data as dd

    reply = requests.get(_url(), params={"ref": dd.SHARED_BRANCH}, headers=dd._github_headers(), timeout=20)
    if reply.status_code == 404:
        return {}, None
    reply.raise_for_status()
    meta = reply.json()
    return json.loads(base64.b64decode(meta.get("content") or "") or b"{}"), meta.get("sha")


@st.cache_data(ttl=300, show_spinner=False)
def watched() -> dict[str, dict]:
    """{symbol: {"added", "price", "above", "below", "note"}}; {} if it can't be read."""
    try:
        return _read()[0]
    except (requests.RequestException, ValueError):
        return {}


def _write(change, message: str) -> str | None:
    """Apply `change` (a function editing the saved dict) and save it; an error message, or None."""
    import dhan_data as dd

    if not dd.secret("GITHUB_TOKEN"):
        return "no GITHUB_TOKEN"
    for _ in range(3):
        try:
            saved, sha = _read()
            change(saved)
            body = {"message": message, "branch": dd.SHARED_BRANCH,
                    "content": base64.b64encode(json.dumps(saved, indent=1, sort_keys=True).encode()).decode()}
            if sha:
                body["sha"] = sha
            reply = requests.put(_url(), json=body, headers=dd._github_headers(), timeout=30)
        except (requests.RequestException, ValueError) as e:
            return str(e)
        if reply.status_code in (200, 201):
            watched.clear()
            return None
        if reply.status_code not in (409, 422):
            return f"HTTP {reply.status_code}"
    return "the file kept changing"


@st.cache_data(ttl=3 * 3600, show_spinner=False)
def bars(symbol: str, day: str) -> list[tuple]:
    import cash_stocks

    try:
        return cash_stocks.daily_bars(symbol)
    except (requests.RequestException, ValueError, KeyError):
        return []


def last_hot(symbol: str, frame: pd.DataFrame) -> tuple[str, float, float] | None:
    """(ISO day, high, low) of the stock's latest 🔥 day in the last HOT_LOOKBACK days: from the daily candles,
    or NSE's file of that day when Yahoo's candles miss it."""
    import nse_daily

    try:
        hot = nse_daily.hot_days().get(symbol) or {}
    except Exception:
        return None
    since = (datetime.now(IST).date() - pd.Timedelta(days=HOT_LOOKBACK)).isoformat()
    for d in sorted(hot, reverse=True):
        if d < since:
            break
        if d in frame.index:
            return d, float(frame.at[d, "h"]), float(frame.at[d, "l"])
        try:
            v = (nse_daily.bhav_full(datetime.fromisoformat(d).date()) or {}).get(symbol)
        except Exception:
            v = None
        if v and len(v) >= 5:
            return d, v[3], v[4]
    return None


def row(symbol: str, item: dict, today: str) -> dict:
    got = bars(symbol, today)
    out = {"Stock": f"/chart?stock={quote(symbol, safe='')}&tf=D", "Status": "⚪ no prices", "Note": item.get("note", ""),
           "Added": item.get("added"), "Added at": item.get("price")}
    if not got:
        return out
    frame = pd.DataFrame(got, columns=["t", "o", "h", "l", "c", "v"])
    frame.index = [datetime.fromtimestamp(t, IST).date().isoformat() for t in frame["t"]]
    close, prev = float(frame["c"].iloc[-1]), float(frame["c"].iloc[-2]) if len(frame) > 1 else None
    sma20 = float(frame["c"].tail(20).mean()) if len(frame) >= 20 else None
    sma50 = float(frame["c"].tail(50).mean()) if len(frame) >= 50 else None
    hot = last_hot(symbol, frame)
    above = item.get("above") or (hot[1] if hot else None)
    below = item.get("below") or (hot[2] if hot else None)
    if below and close < below:
        status = "❌ broken"
    elif above and close > above and (sma20 is None or close > sma20):
        status = "✅ confirmed"
    else:
        status = "⏳ watching"
    trend = ("⬆️ above both" if sma20 and sma50 and close > sma20 and close > sma50 else
             "⬇️ below both" if sma20 and sma50 and close < sma20 and close < sma50 else "↔️ mixed")
    return out | {"Status": status, "Close": close, "Day %": round(100 * (close / prev - 1), 2) if prev else None,
                  "Since added %": round(100 * (close / item["price"] - 1), 2) if item.get("price") else None,
                  "Trend (SMA 20 / 50)": trend, "SMA 20": sma20, "SMA 50": sma50,
                  "Confirm above": above, "Invalid below": below,
                  "Levels from": (f"🔥 {datetime.fromisoformat(item['added']):%d %b} (auto)" if item.get("auto") else
                                  "yours" if item.get("above") or item.get("below") else
                                  f"🔥 {datetime.fromisoformat(hot[0]):%d %b}" if hot else "–"),
                  "As of": frame.index[-1]}


def show() -> None:
    today = datetime.now(IST).date().isoformat()
    items = watched()
    with st.expander("➕ Add a stock", expanded=not items):
        with st.form("observation-add", clear_on_submit=True):
            c = st.columns([1.2, 1, 1, 2.5])
            symbol = c[0].text_input("Stock (NSE symbol)").upper().strip()
            above = c[1].number_input("Confirm above (optional)", min_value=0.0, value=0.0, step=1.0)
            below = c[2].number_input("Invalid below (optional)", min_value=0.0, value=0.0, step=1.0)
            note = c[3].text_input("Note", placeholder="Why: e.g. 🔥 near yearly VAL, waiting for a close above")
            if st.form_submit_button("Add to Observation") and symbol:
                got = bars(symbol, today)
                if not got:
                    st.error(f"No prices for {symbol}: check the NSE symbol.")
                else:
                    price = round(float(got[-1][4]), 2)

                    def add(saved):
                        saved[symbol] = {"added": today, "price": price, "above": above or None,
                                         "below": below or None, "note": note}
                    error = _write(add, f"Observation: add {symbol}")
                    if error:
                        st.error(f"Couldn't save: {error}")
                    else:
                        st.toast(f"Added {symbol} at {price:,.2f}")
                        st.rerun()
    if not items:
        st.info("Nothing under observation yet: add a stock above.")
        return
    futures = fno()
    hidden = sorted(s for s in items if futures and s not in futures)
    shown = [s for s in sorted(items) if s not in hidden]
    if hidden:
        st.caption(f"Futures stocks only: {len(hidden)} other stock(s) on the list not shown ({', '.join(hidden)}).")
    if not shown:
        st.info("No futures stock under observation: add one above.")
        return
    with st.spinner("Prices..."):
        table = pd.DataFrame([row(s, items[s], today) for s in shown])
    order = {"✅ confirmed": 0, "⏳ watching": 1, "❌ broken": 2}
    table = table.sort_values("Status", key=lambda s: s.map(order).fillna(3))
    st.dataframe(table, hide_index=True, width="stretch",
                 column_config={"Stock": st.column_config.LinkColumn("Stock", display_text=r"stock=([^&]+)",
                                                                     help="Opens the stock's chart"),
                                **{k: st.column_config.NumberColumn(format="%.2f") for k in
                                   ("Close", "SMA 20", "SMA 50", "Confirm above", "Invalid below", "Added at")},
                                "Day %": st.column_config.NumberColumn(format="%+.2f%%"),
                                "Since added %": st.column_config.NumberColumn(format="%+.2f%%")})
    st.caption("✅ confirmed: the last close is above the confirm level and the SMA 20. ❌ broken: below the invalid "
               "level. ⏳ watching: in between. Without your own levels, the high / low of the stock's latest 🔥 "
               f"delivery day (last {HOT_LOOKBACK} days) are used. Prices: Yahoo's daily candles (end of day).")
    gone = st.multiselect("Remove", shown + hidden, key="observation-remove")
    if gone and st.button(f"Remove {len(gone)}"):
        def drop(saved):
            for s in gone:
                saved.pop(s, None)
        error = _write(drop, f"Observation: remove {', '.join(gone)}")
        if error:
            st.error(f"Couldn't save: {error}")
        else:
            st.rerun()


def auto_update() -> str:
    """The morning run: add the last trading day's tradeable 🔥 stocks, drop stale auto ones; what it did."""
    import numpy as np

    import nse_daily

    day, fire = nse_daily.on_fire()
    if not day:
        return "NSE's delivery file couldn't be read: nothing added"
    futures = fno()
    if futures:  # the futures stocks only (the tab shows only those)
        fire = fire[fire["Stock"].isin(futures)]
    fire = fire[(fire["🔥 on"] != "Weekly")  # a day's 🔥: its high / low are the levels
                & (fire["Avg turnover"] >= nse_daily.MIN_TURNOVER_CR) & (fire["Turnover"] >= nse_daily.MIN_TURNOVER_CR / 2)
                & (fire["Price"] >= nse_daily.MIN_PRICE)]
    full = nse_daily.bhav_full(datetime.fromisoformat(day).date()) or {}
    new = {}
    for stock, pct, avg in zip(fire["Stock"], fire["Deliv %"], fire["Deliv 5D avg"]):
        v = full.get(stock)
        if v and len(v) >= 5:
            new[stock] = {"added": day, "price": round(v[1], 2), "above": round(v[3], 2), "below": round(v[4], 2),
                          "note": f"auto: 🔥 delivery {pct:.1f}% vs {avg:.1f}% avg", "auto": True}
    added, dropped = [], []

    def change(saved):
        for stock, item in new.items():
            if stock not in saved or saved[stock].get("auto"):  # never over the user's own
                if stock not in saved:
                    added.append(stock)
                saved[stock] = item
        for stock, item in list(saved.items()):
            if not item.get("auto") or np.busday_count(item["added"], day) < AUTO_DAYS:
                continue
            close = (full.get(stock) or (None, None))[1]
            if close is None or close <= (item.get("above") or 0):
                dropped.append(stock)
                saved.pop(stock)
    error = _write(change, f"Observation: {day}'s 🔥 stocks")
    if error:
        return f"Couldn't save: {error}"
    return f"{day}: added {', '.join(added) or 'none'}; dropped {', '.join(dropped) or 'none'}"


if __name__ == "__main__":
    print(auto_update())
