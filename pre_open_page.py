"""
Pre open page: the F&O stocks whose opening price jumps across a daily SMA (5, 14, 20, 50, 200), and
whether it lifts the RSI (14) above 60 (or drops it below 40) on 2H, 4H and Daily (pre_open.py).

The GitHub workflow (pre_open.yml) works it out by itself every trading morning and saves it on the
auto-trader-data branch (pre-open/<date>.json); this page shows the latest. "Run it here" does the same
from the page, for a morning the workflow missed.
"""

from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta

import pandas as pd
import requests
import streamlit as st

import dhan_data
import futures_simulator as fs
import pre_open as po
from chartink_dashboard import CHART_SITES, DEFAULT_SNAPSHOT, MY_LAYOUT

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


TABS = {"2H": "2H", "4H": "4H", "D": "Daily"}
RSI_MARK = {"▲": "▲60", "▼": "▼40"}


def crosses(row: pd.Series, tf: str) -> str:
    """What the open crossed on one timeframe: "SMA ▲14 ▲20 · RSI ▲60" ("" for nothing)."""
    rsi = next((RSI_MARK[x[0]] for x in row["RSI cross"].split() if x[1:] == tf), "")
    return " · ".join(x for x in (f"SMA {row[f'SMA cross {tf}']}" if row[f"SMA cross {tf}"] else "",
                                  f"RSI {rsi}" if rsi else "") if x)


def chart_links(frame: pd.DataFrame) -> pd.DataFrame:
    """The frame with each Stock as a link to its Chartink chart, with the "My indicators" snapshot
    (chartink_dashboard.DEFAULT_SNAPSHOT unless another is set)."""
    snapshot = re.search(r"load-snapshot=([\w-]+)", st.session_state.get("snapshot") or DEFAULT_SNAPSHOT)
    link = CHART_SITES[MY_LAYOUT if snapshot else "Chartink"]
    return frame.assign(Stock=frame["Stock"].map(lambda s: link(s, snapshot and snapshot.group(1))))


# The Stock column shows the symbol out of its chart link (chart_links).
STOCK_LINK = {"Stock": st.column_config.LinkColumn("Stock", display_text=r"[?&]symbol=([^&]+)$",
                                                   help="Opens the chart on Chartink")}


def table(frame: pd.DataFrame, cols: list[str], marked: list[str], key: str) -> None:
    st.dataframe(chart_links(frame[cols]).style.map(colour, subset=marked)
                 .format({"Prev close": "{:.2f}", "Open": "{:.2f}", "Gap %": "{:+.2f}"}),
                 hide_index=True, width="stretch", height=min(600, 40 + 35 * len(frame)), key=key,
                 column_config=STOCK_LINK)


TRENDS = (("Bullish", "🟢 Bullish", "SMA 20 above SMA 50"), ("Bearish", "🔴 Bearish", "SMA 20 below SMA 50"))


def split_by_trend(frame: pd.DataFrame, tf: str, name: str, draw) -> None:
    """The stocks under a Bullish and a Bearish heading by the `tf` SMA 20 vs SMA 50 (at the open), each
    drawn with draw(part, suffix). Results saved before the trend was kept show in one table."""
    column = f"Trend {tf}"
    if column not in frame or not frame[column].isin([t for t, _, _ in TRENDS]).any():
        draw(frame, "all")
        return
    for value, label, note in TRENDS:
        part = frame[frame[column] == value]
        st.markdown(f"**{label}** · {len(part)} stock(s) · {name} {note}")
        if part.empty:
            st.info("None.")
        else:
            draw(part, value.lower())
    rest = frame[~frame[column].isin([t for t, _, _ in TRENDS])]
    if not rest.empty:
        st.markdown(f"**No trend** · {len(rest)} stock(s) · not enough {name} history for the SMA 50")
        draw(rest, "none")


def show(rows: list[dict], heading: str, key: str = "saved", stamp: str = "") -> None:
    """The results; `stamp` (when the stocks were fetched) goes again at the top of each tab, above its tables."""
    df = pd.DataFrame(rows)
    st.write(heading)
    if df.empty:
        st.info("No stock had an open price.")
        return
    for tf in TABS:
        df[f"On {tf}"] = df.apply(lambda r: crosses(r, tf), axis=1)
    df["On"] = sum((df[f"On {tf}"] != "").astype(int) for tf in TABS)
    f1, f2 = st.columns(2)
    rsi_only = f1.toggle("Only stocks with an RSI cross", key=f"pre-open-rsi-only-{key}")
    no_sma5 = f2.toggle("Hide SMA 5-only crosses", key=f"pre-open-no-sma5-{key}")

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
            hits = hits.sort_values(["r", "n", "Gap %"], ascending=False).rename(
                columns={f"SMA cross {tf}": "SMA cross", f"RSI {tf}": "RSI"} |
                        {f"{tf} SMA{n}": f"SMA{n}" for n in po.SMAS})
            sma_cols = [f"SMA{n}" for n in po.SMAS]
            split_by_trend(hits, tf, name, lambda part, s: table(
                part, ["Stock", "SMA cross", "RSI", "Prev close", "Open", "Gap %"] + sma_cols,
                ["SMA cross", "RSI"] + sma_cols, f"pre-open-{key}-{tf}-{s}"))
            st.caption(f"{name} candles: ▲20 = the open crossed above the {name} SMA 20 (the last {name} close was "
                       f"below it), ▼ = below. RSI: the last {name} candle's RSI (14) → the RSI at the open; ▲60 = "
                       "crossed above 60, ▼40 = below 40." + (" Daily SMAs use Dhan's daily closes, 2H / 4H "
                       "Chartink's candles." if tf == "D" else ""))
    with tabs[-1]:
        if stamp:
            st.caption(stamp)
        if common.empty:
            st.info("No stock's open crossed on two or more timeframes.")
        else:
            common = common.assign(On=common["On"].map(lambda n: f"{n} of 3")).rename(
                columns={f"On {tf}": name for tf, name in TABS.items()})
            split_by_trend(common, "D", "Daily", lambda part, s: table(
                part, ["Stock", "On", "2H", "4H", "Daily", "Open", "Gap %"], ["2H", "4H", "Daily"],
                f"pre-open-{key}-common-{s}"))
            st.caption("Stocks whose open crossed an SMA or the RSI 60/40 on two or more timeframes, all three first; "
                       "Bullish / Bearish by the Daily SMA 20 vs SMA 50. "
                       "Big gaps crossing many levels at once can be news-driven: check before trading.")
    with st.expander(f"All {len(df)} stocks"):
        st.dataframe(chart_links(df.drop(columns=[c for c in df.columns if c.startswith("On")])
                                 .sort_values("Gap %", ascending=False))
                     .style.map(colour).format(precision=2), hide_index=True, width="stretch", column_config=STOCK_LINK)


def run_here() -> None:
    """The old manual way: load the history (about 3 minutes), then get the open prices."""
    ids = po.stock_ids()
    cache = load_cache()
    closes = {s: c for s, c in cache.get("closes", {}).items() if s in ids}  # history loaded for a longer list: its part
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
           "RSI (14) crosses 60 (or 40) on 2H, 4H and Daily. Worked out by itself every trading morning "
           "from 9:01 (open prices from 9:08); refresh the page to see it.")

result = latest()
today = po.today()
if result:
    when = datetime.fromisoformat(result["date"]).strftime("%a %d %b")
    note = "" if result["date"] == today else " · today's isn't saved yet (from about 9:10 on trading days)"
    show(result["rows"], f"**{when}**, open prices at {result['at']}: {len(result['rows'])} of "
                         f"{result['stocks']} stocks{note}.", stamp=f"🕒 Fetched {when} at {result['at']} IST")
else:
    st.info(f"No saved result in the last {DAYS_BACK} days. The workflow saves one from about 9:10 on trading days.")

with st.expander("Run it here instead (if the morning run was missed)"):
    run_here()
