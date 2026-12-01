"""
Pre open page: the F&O stocks whose opening price jumps across a daily SMA (5, 14, 20, 50, 200), and
whether it lifts the RSI (14) above 60 (or drops it below 40) on 2H, 4H and Daily (pre_open.py).

The GitHub workflow (pre_open.yml) works it out by itself every trading morning and saves it on the
auto-trader-data branch (pre-open/<date>.json); this page shows the latest. "Run it here" does the same
from the page, for a morning the workflow missed.
"""

from __future__ import annotations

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
import pre_open as po

# Streamlit Cloud keeps imported modules in memory when it pulls new code, so a pre_open.py changed
# since the server started is reloaded here (else the 15m history is never loaded and the page stays empty).
if Path(po.__file__).stat().st_mtime > getattr(po, "_loaded_at", 0):
    po = importlib.reload(po)
    po._loaded_at = Path(po.__file__).stat().st_mtime
from chartink_dashboard import OPTIONS_SNAPSHOT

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


def chart_links(frame: pd.DataFrame) -> pd.DataFrame:
    """The frame with each Stock as a link to its Chartink chart, with the OPTIONS pages' snapshot
    (chartink_dashboard.OPTIONS_SNAPSHOT)."""
    return frame.assign(Stock=frame["Stock"].map(lambda s: f"{OPTIONS_SNAPSHOT}&symbol={quote(s, safe='')}"))


# The Stock column shows the symbol out of its chart link (chart_links).
STOCK_LINK = {"Stock": st.column_config.LinkColumn("Stock", display_text=r"[?&]symbol=([^&]+)$",
                                                   help="Opens the chart on Chartink")}


def table(frame: pd.DataFrame, cols: list[str], marked: list[str], key: str) -> None:
    # The 9:15 check and the "still holding" ones after the Stock.
    cols = cols[:1] + [c for c in (*CHECKS.values(), *HOLDS) if c in frame] + cols[1:]
    st.dataframe(chart_links(frame[cols]).style.map(colour, subset=marked)
                 .format({"Prev close": "{:.2f}", "Open": "{:.2f}", "Gap %": "{:+.2f}"}),
                 hide_index=True, width="stretch", height=min(600, 40 + 35 * len(frame)), key=key,
                 column_config=STOCK_LINK)


TRENDS = (("Bullish", "🟢 Bullish", "SMA 20 above SMA 50"), ("Bearish", "🔴 Bearish", "SMA 20 below SMA 50"))
# The check on the first 15-minute candle (9:15 to 9:30): Bullish stocks that opened at the candle's low,
# Bearish ones at its high.
FIRST_CANDLE = 15
CHECKS = {"Bullish": "Open = Low", "Bearish": "Open = High"}
CANDLE_DONE = (9, 15 + FIRST_CANDLE)
MATCH_PCT = 0.1  # open = low / high: the low (high) within this % of the open


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def first_candles(stocks: tuple[tuple[str, int], ...], day: str) -> tuple[dict[str, tuple], list[str]]:
    """{symbol: (open, high, low, close)} of each stock's 9:15 candle of FIRST_CANDLE minutes on `day`
    (Dhan), and the stocks Dhan gave none for."""
    out, missing = {}, []
    for symbol, sid in stocks:
        try:
            data = dhan_data.post("/charts/intraday", {
                "securityId": str(sid), "exchangeSegment": "NSE_EQ", "instrument": "EQUITY",
                "interval": str(FIRST_CANDLE), "oi": False,
                "fromDate": f"{day} 09:15:00", "toDate": f"{day} 09:{15 + FIRST_CANDLE}:00"})
            bars = [b for b in dhan_data._bars(data)
                    if datetime.fromtimestamp(b[0], dhan_data.IST).strftime("%H:%M") == "09:15"]
        except dhan_data.DhanError:
            bars = []
        if bars:
            out[symbol] = bars[0][1:5]
        else:
            missing.append(symbol)
        time.sleep(0.25)  # Dhan's data API: a few requests a second
    return out, missing


HOLDS = ("Held 9:30", "Holding now")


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
    """Adds "Open = Low" / "Open = High" (✅ or "") from the 9:15 candle, and the prices the "still holding"
    checks use: the 9:15 candle's close ("_close") and, on today's results, the last price ("_now").
    Returns a note for the page."""
    now = datetime.now(dhan_data.IST)
    ids = po.stock_ids()
    stocks = tuple(sorted((s, ids[s]) for s in df["Stock"] if s in ids))
    if day == now.date().isoformat() and (now.hour, now.minute) >= (9, 15):
        prices = last_prices(stocks)
        df["_now"] = df["Stock"].map(prices)
    if day == now.date().isoformat() and (now.hour, now.minute) < CANDLE_DONE:
        for column in CHECKS.values():
            df[column] = "⏳"
        return f"Open = Low / High and Held 9:30: the 9:15 candle finishes at 9:{15 + FIRST_CANDLE}; refresh then."
    with st.spinner("Checking the 9:15 candles on Dhan..."):
        bars, missing = first_candles(stocks, day)
    df["_close"] = df["Stock"].map(lambda s: bars[s][3] if s in bars else None)
    same = lambda a, b: abs(a - b) <= a * MATCH_PCT / 100 + 0.005  # within MATCH_PCT % of the open
    df["Open = Low"] = df["Stock"].map(lambda s: "?" if s not in bars else "✅" if same(bars[s][0], bars[s][2]) else "")
    df["Open = High"] = df["Stock"].map(lambda s: "?" if s not in bars else "✅" if same(bars[s][0], bars[s][1]) else "")
    return f"No 9:15 candle from Dhan for {len(missing)}: {', '.join(missing)} (?)." if missing else ""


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


def with_holds(frame: pd.DataFrame, tfs: list[str]) -> pd.DataFrame:
    """The frame with "Held 9:30" (the 9:15 candle closed past the levels crossed on `tfs`) and "Holding now"
    (the last price is), for results that kept the levels (since 1 Dec 2026)."""
    columns = [f"Levels {tf}" for tf in tfs if f"Levels {tf}" in frame]
    if not columns:
        return frame
    levels = frame[columns].apply(lambda r: [x for c in columns if isinstance(r[c], list) for x in r[c]], axis=1)
    frame = frame.copy()
    frame["Held 9:30"] = ([holding(p, l, o) for p, l, o in zip(frame["_close"], levels, frame["Open"])]
                          if "_close" in frame else "⏳")
    if "_now" in frame:
        frame["Holding now"] = [holding(p, l, o) for p, l, o in zip(frame["_now"], levels, frame["Open"])]
    return frame


def split_by_trend(frame: pd.DataFrame, tf: str, name: str, draw, only_checked: bool = False) -> None:
    """The stocks under a Bullish and a Bearish heading by the `tf` SMA 20 vs SMA 50 (at the open), each
    drawn with draw(part, suffix), Bullish with its "Open = Low" check, Bearish "Open = High" (only the ✅
    ones with `only_checked`). Results saved before the trend was kept show in one table."""
    column = f"Trend {tf}"
    if column not in frame or not frame[column].isin([t for t, _, _ in TRENDS]).any():
        draw(frame.drop(columns=list(CHECKS.values()), errors="ignore"), "all")
        return
    for value, label, note in TRENDS:
        part = frame[frame[column] == value]
        check = CHECKS[value]
        if check in part:
            # Bullish: open = low first (Bearish: open = high), the rest after in their order; only those
            # with the toggle on. The other trend's check is left out.
            part = part.drop(columns=[c for c in CHECKS.values() if c != check])
            part = part.loc[part[check].eq("✅").sort_values(ascending=False, kind="stable").index]
            if only_checked:
                part = part[part[check] == "✅"]
            note += f" · {int(part[check].eq('✅').sum())} with {check.lower()} on the 9:15 candle"
        if tf == "15m":
            note = note.replace("SMA 20 above SMA 50", "SMA 20 ≥ SMA 50 ≥ SMA 200").replace(
                "SMA 20 below SMA 50", "SMA 20 ≤ SMA 50 ≤ SMA 200")
        st.markdown(f"**{label}** · {len(part)} stock(s) · {name} {note}")
        if part.empty:
            st.info("None.")
        else:
            draw(part, value.lower())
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
    check_note = add_checks(df, day or po.today())
    if check_note:
        st.caption(check_note)
    for tf in TABS:
        df[f"On {tf}"] = df.apply(lambda r: crosses(r, tf), axis=1)
    df["On"] = sum((df[f"On {tf}"] != "").astype(int) for tf in TABS)
    f1, f2 = st.columns(2)
    rsi_only = f1.toggle("Only stocks with an RSI cross", key=f"pre-open-rsi-only-{key}")
    no_sma5 = f2.toggle("Hide SMA 5-only crosses", key=f"pre-open-no-sma5-{key}")
    only_checked = st.toggle(f"Only Bullish with open = low and Bearish with open = high (9:15 candle, 15 min, within {MATCH_PCT:g}%)",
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
    tabs = st.tabs([f"{name} ({int(keep(df, tf).sum())})" for tf, name in TABS.items()] + [f"Common ({len(common)})"])
    for tab, (tf, name) in zip(tabs, TABS.items()):
        with tab:
            if stamp:
                st.caption(stamp)
            hits = df[keep(df, tf)].copy()
            if hits.empty:
                st.info(f"No stock's open crossed a {name} SMA or the {name} RSI 60/40.")
                continue
            # Most confirmation first: an RSI cross, then the most SMA crosses, then the gap.
            hits["r"] = hits[f"On {tf}"].str.contains("RSI").astype(int)
            hits["n"] = hits[f"SMA cross {tf}"].str.count(r"[▲▼]")
            hits = with_holds(hits, [tf])
            hits = hits.sort_values(["r", "n", "Gap %"], ascending=False).rename(
                columns={f"SMA cross {tf}": "SMA cross", f"RSI {tf}": "RSI"} |
                        {f"{tf} SMA{n}": f"SMA{n}" for n in po.smas(tf)})
            sma_cols = [f"SMA{n}" for n in po.smas(tf)]
            split_by_trend(hits, tf, name, lambda part, s: table(
                part, ["Stock", "SMA cross", "RSI", "Prev close", "Open", "Gap %"] + sma_cols,
                ["SMA cross", "RSI"] + sma_cols, f"pre-open-{key}-{tf}-{s}"), only_checked)
            st.caption(f"{name} candles: ▲20 = the open crossed above the {name} SMA 20 (the last {name} close was "
                       f"below it), ▼ = below. RSI: the last {name} candle's RSI (14) → the RSI at the open; ▲60 = "
                       "crossed above 60, ▼40 = below 40. Held 9:30: the 9:15 candle (15 min) closed past every "
                       "level the open crossed (above a ▲ SMA / the RSI-60 price, below a ▼ one) and on that side of "
                       "the open; Holding now: the last price still is (refresh to update)." + (" Daily SMAs use Dhan's daily closes, 2H / 4H "
                       "Chartink's candles." if tf == "D" else ""))
    with tabs[-1]:
        if stamp:
            st.caption(stamp)
        if common.empty:
            st.info("No stock's open crossed on two or more timeframes.")
        else:
            common = with_holds(common, list(TABS))
            common = common.assign(On=common["On"].map(lambda n: f"{n} of {len(TABS)}")).rename(
                columns={f"On {tf}": name for tf, name in TABS.items()})
            split_by_trend(common, "D", "Daily", lambda part, s: table(
                part, ["Stock", "On", *TABS.values(), "Open", "Gap %"], list(TABS.values()),
                f"pre-open-{key}-common-{s}"), only_checked)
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
        bar = st.progress(0.0, text="Loading 2H / 4H / Daily candles from Chartink, then Dhan's daily history...")
        try:
            closes, failed = po.load_history(ids, progress=lambda i, s: bar.progress(
                (i + 1) / len(ids), text=f"Loading daily history from Dhan... {s} ({i + 1}/{len(ids)})"), warn=st.warning)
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
            st.warning("Dhan has no open price from today yet: before 9:08 (or on a holiday) that's expected.")
        else:
            show(po.rows_of(closes, snap["opens"]), f"Stocks fetched here: open prices at **{snap['at']}**"
                 f"{' · daily history at **' + cache['at'] + '**' if cache.get('at') else ''}.", key="here",
                 stamp=f"🕒 Fetched at {snap['at']} IST")


st.title("Pre open")
st.caption("The Option chain page's F&O stocks (daily ATR above ₹100) whose opening price jumps across a daily SMA (5, 14, 20, 50, 200), and whether the "
           "RSI (14) crosses 60 (or 40) on 15m, 2H, 4H and Daily. Worked out by itself every trading morning "
           "from 9:01 (open prices from 9:08); refresh the page to see it.")

result = latest()
today = po.today()
if result:
    when = datetime.fromisoformat(result["date"]).strftime("%a %d %b")
    note = "" if result["date"] == today else " · today's isn't saved yet (from about 9:10 on trading days)"
    show(result["rows"], f"**{when}**, open prices at {result['at']}: {len(result['rows'])} of "
                         f"{result['stocks']} stocks{note}.", stamp=f"🕒 Fetched {when} at {result['at']} IST",
         day=result["date"])
else:
    st.info(f"No saved result in the last {DAYS_BACK} days. The workflow saves one from about 9:10 on trading days.")

with st.expander("Run it here instead (if the morning run was missed)"):
    run_here()
