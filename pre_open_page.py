"""
Pre open: F&O stocks whose opening price (set at 9:08 in NSE's pre-open) jumps across a daily SMA.

  1. Before 9:08, "Load daily history" gets about a year of daily closes for every F&O stock
     (Dhan historical data, ids from strike_steps.json). Kept for the day in .pre_open_cache.json.
  2. From 9:08, "Get open prices" asks Dhan's quote API once for all stocks (one request).
     If Dhan's open is still empty, the pre-open price isn't on Dhan: try again at 9:15.
  3. For each SMA (5, 14, 20, 50, 200):
       CROSS UP    yesterday's close was below yesterday's SMA, and the open is above the
                   "live" SMA = (last N-1 closes + open) / N  (what the daily chart will show)
       CROSS DOWN  the opposite.
  4. RSI (14) on 2H, 4H and Daily: the last finished candle's RSI vs the RSI with the open as
     the new candle's price. ▲ = crossed above 60, ▼ = crossed below 40. The 2H / 4H / Daily
     candles come from Chartink (rsi_cross.fetch_candles: all F&O stocks in a few requests).
Hits (any SMA or RSI cross) are listed first; every stock is in the full table below.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime

import pandas as pd
import streamlit as st

import dhan_data
import rsi_cross
from rsi_cross import rsi  # Wilder's RSI (14), matching Chartink's

HERE = os.path.dirname(os.path.abspath(__file__))
IDS_FILE = os.path.join(HERE, "strike_steps.json")
CACHE = os.path.join(HERE, ".pre_open_cache.json")
SMAS = [5, 14, 20, 50, 200]
HISTORY_DAYS = 320  # calendar days: a little over 200 trading days


def stock_ids() -> dict[str, int]:
    with open(IDS_FILE, encoding="utf-8") as f:
        return {k: int(v) for k, v in json.load(f)["ids"].items()}


def today() -> str:
    return datetime.now(dhan_data.IST).date().isoformat()


def load_cache() -> dict:
    try:
        with open(CACHE, encoding="utf-8") as f:
            data = json.load(f)
        return data if data.get("date") == today() else {}
    except (OSError, ValueError):
        return {}


def load_history(ids: dict[str, int]) -> tuple[dict, list[str]]:
    """{symbol: {"D": Dhan daily closes (for the SMAs), "rsi": {"2H"|"4H"|"D": Chartink closes}}},
    all up to yesterday, and the symbols that failed."""
    closes, failed = {}, []
    t = today()
    before_today = lambda start: datetime.fromtimestamp(start, dhan_data.IST).date().isoformat() < t
    with st.spinner("Loading 2H / 4H / Daily candles from Chartink (for the RSI)..."):
        try:
            frames = rsi_cross.fetch_candles()  # frame -> symbol -> (start, o, h, l, c)
        except Exception as e:
            frames = {}
            st.warning(f"Chartink candles failed, so no RSI columns: {e}")
    bar = st.progress(0.0, text="Loading daily history from Dhan...")
    for i, (sym, sid) in enumerate(ids.items()):
        try:
            daily = [float(b[4]) for b in dhan_data.daily_candles(sid, days=HISTORY_DAYS) if before_today(b[0])]
            closes[sym] = {"D": daily, "rsi": {
                ("D" if frame == "Daily" else frame): [float(r[4]) for r in rows.get(sym, []) if before_today(r[0])]
                for frame, rows in frames.items()}}
        except Exception:
            failed.append(sym)
        bar.progress((i + 1) / len(ids), text=f"Loading daily history from Dhan... {sym} ({i + 1}/{len(ids)})")
        time.sleep(0.22)  # under Dhan's 5 data requests a second
    bar.empty()
    with open(CACHE, "w", encoding="utf-8") as f:
        json.dump({"date": t, "closes": closes}, f)
    return closes, failed


def open_prices(ids: dict[str, int]) -> dict[str, float]:
    """{symbol: today's open} from one quote request (0 when Dhan has no open yet)."""
    data = dhan_data.post("/marketfeed/quote", {"NSE_EQ": list(ids.values())})
    quotes = (data.get("data") or {}).get("NSE_EQ") or {}
    out = {}
    for sym, sid in ids.items():
        q = quotes.get(str(sid)) or {}
        out[sym] = float((q.get("ohlc") or {}).get("open") or 0)
    return out


def rsi_flag(closes: list[float], op: float) -> tuple[str, str]:
    """(cell text, cross mark) for the RSI (14) of a timeframe: the last finished candle's RSI vs
    the live RSI with the open as the new candle's price. ▲ = crossed above 60, ▼ = below 40."""
    if len(closes) < 30:
        return "n/a", ""
    before, live = rsi(closes)[-1], rsi(closes + [op])[-1]
    if before is None or live is None:
        return "n/a", ""
    if before <= 60 < live:
        return f"▲60  {before:.0f}→{live:.0f}", "▲"
    if before >= 40 > live:
        return f"▼40  {before:.0f}→{live:.0f}", "▼"
    return f"{live:.0f}", ""


def check(series: dict, op: float) -> dict:
    closes = series["D"]
    prev = closes[-1]
    row = {"Prev close": prev, "Open": op, "Gap %": round((op / prev - 1) * 100, 2)}
    crosses, rsi_hits = [], []
    for tf in ("2H", "4H", "D"):
        text, mark = rsi_flag((series.get("rsi") or {}).get(tf) or [], op)
        row[f"RSI {tf}"] = text
        if mark:
            rsi_hits.append(f"{mark}{tf}")
    row["RSI cross"] = " ".join(rsi_hits)
    for n in SMAS:
        if len(closes) < n:
            row[f"SMA{n}"] = "n/a"
            continue
        sma_y = sum(closes[-n:]) / n
        live = (sum(closes[-(n - 1):]) + op) / n if n > 1 else op
        if prev < sma_y and op > live:
            flag = "▲ CROSS UP"
            crosses.append(f"▲{n}")
        elif prev > sma_y and op < live:
            flag = "▼ CROSS DOWN"
            crosses.append(f"▼{n}")
        else:
            flag = "above" if op > live else "below"
        row[f"SMA{n}"] = flag
        row[f"SMA{n} live"] = round(live, 2)
    row["SMA cross"] = " ".join(crosses)
    return row


st.title("Pre open")
st.caption("F&O stocks whose 9:08 opening price jumps across a daily SMA (5, 14, 20, 50, 200), "
           "and whether the RSI (14) crosses 60 (or 40) on 2H, 4H and Daily. "
           "Load history before 9:08, then get open prices from 9:08.")

ids = stock_ids()
cache = load_cache()
closes: dict[str, list[float]] = cache.get("closes", {})

c1, c2, c3 = st.columns([1, 1, 2])
if c1.button("1. Load daily history", disabled=bool(closes), use_container_width=True):
    try:
        closes, failed = load_history(ids)
        if failed:
            st.warning(f"No history for {len(failed)}: {', '.join(failed)}")
    except dhan_data.DhanError as e:
        st.error(str(e))
get_open = c2.button("2. Get open prices", type="primary", disabled=not closes, use_container_width=True)
c3.write(f"History: **{len(closes)} / {len(ids)}** stocks loaded for {today()}" if closes
         else "History: not loaded yet (takes about 3 minutes: do it before 9:05).")

if get_open:
    try:
        st.session_state["pre_open"] = {"at": datetime.now(dhan_data.IST).strftime("%H:%M:%S"),
                                        "opens": open_prices(ids)}
    except dhan_data.DhanError as e:
        st.error(str(e))

snap = st.session_state.get("pre_open")
if snap and closes:
    opens = snap["opens"]
    have = {s: o for s, o in opens.items() if o and (closes.get(s) or {}).get("D")}
    st.write(f"Open prices fetched at **{snap['at']}**: {len(have)} of {len(opens)} stocks have an open.")
    if not have:
        st.warning("Dhan has no open price yet. Before 9:08 that's expected; if it's after 9:08, "
                   "Dhan doesn't give the pre-open price, so try again just after 9:15.")
    else:
        df = pd.DataFrame([{"Stock": s, **check(closes[s], o)} for s, o in have.items()])
        flag_cols = [f"SMA{n}" for n in SMAS] + ["RSI 2H", "RSI 4H", "RSI D"]
        any_cross = (df["SMA cross"] != "") | (df["RSI cross"] != "")
        f1, f2 = st.columns(2)
        if f1.toggle("Only stocks with an RSI cross", key="pre-open-rsi-only"):
            any_cross &= df["RSI cross"] != ""
        if f2.toggle("Hide SMA 5-only crosses", key="pre-open-no-sma5"):
            any_cross &= ~((df["SMA cross"].isin(["▲5", "▼5"])) & (df["RSI cross"] == ""))
        hits = df[any_cross].copy()
        # Most confirmation first: RSI crosses, then SMA crosses, then the gap.
        hits["r"] = hits["RSI cross"].str.count(r"[▲▼]")
        hits["n"] = hits["SMA cross"].str.count(r"[▲▼]")
        hits = hits.sort_values(["r", "n", "Gap %"], ascending=[False, False, False]).drop(columns=["r", "n"])

        def colour(v):
            if isinstance(v, str) and ("UP" in v or "▲" in v):
                return "background-color: #d9f2e3; color: #0b6b3a; font-weight: 600"
            if isinstance(v, str) and ("DOWN" in v or "▼" in v):
                return "background-color: #fbe0e0; color: #9b1c1c; font-weight: 600"
            return ""

        show = ["Stock", "SMA cross", "RSI cross", "Prev close", "Open", "Gap %"] + flag_cols
        up = (hits["SMA cross"] + hits["RSI cross"]).str.contains("▲").sum()
        down = (hits["SMA cross"] + hits["RSI cross"]).str.contains("▼").sum()
        st.subheader(f"Hits: {len(hits)}  (▲ {up} up, ▼ {down} down)")
        if hits.empty:
            st.info("No stock's open crossed a daily SMA or RSI 60/40 today.")
        else:
            st.dataframe(hits[show].style.map(colour, subset=flag_cols + ["SMA cross", "RSI cross"])
                         .format({"Prev close": "{:.2f}", "Open": "{:.2f}", "Gap %": "{:+.2f}"}),
                         hide_index=True, use_container_width=True, height=min(600, 40 + 35 * len(hits)))
            st.caption("SMA cross: ▲20 = the open crossed above the 20-day SMA, ▼50 = below the 50-day. "
                       "RSI cross: ▲2H = the 2H RSI (14) crossed above 60 at the open, ▼ = below 40; "
                       "the RSI cells show last candle's RSI → RSI at the open. Big gaps crossing many "
                       "levels at once can be news-driven: check before trading.")
        with st.expander(f"All {len(df)} stocks"):
            st.dataframe(df.sort_values("Gap %", ascending=False).style.map(colour, subset=flag_cols)
                         .format(precision=2),
                         hide_index=True, use_container_width=True)
