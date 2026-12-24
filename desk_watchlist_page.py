"""Selling desk watchlist: the underlyings you follow, with the price now and the day's change, and a one-month daily
candle chart of the one picked. Kept on the data branch (desk/store.py, options-desk/watchlist.json)."""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import dhan_data as dd
from desk import instruments
from desk import store

DEFAULT = ["NIFTY", "BANKNIFTY"]
MONTH_DAYS = 31  # calendar days of daily candles in the chart


@st.cache_data(ttl=15, show_spinner=False)
def quotes(names: tuple[str, ...]) -> dict[str, dict]:
    """{name: Dhan quote} for the watchlist, one request (indices IDX_I, stocks NSE_EQ)."""
    by_segment: dict[str, dict[str, str]] = {}
    for n in names:
        u = instruments.underlying(n)
        by_segment.setdefault(u["segment"], {})[str(u["id"])] = n
    data = dd.post("/marketfeed/quote", {seg: [int(i) for i in ids] for seg, ids in by_segment.items()})
    got = data.get("data") or {}
    return {n: (got.get(seg) or {}).get(sid) or {} for seg, ids in by_segment.items() for sid, n in ids.items()}


@st.cache_data(ttl=600, show_spinner=False)
def daily(name: str) -> list[tuple]:
    """The last month's daily candles (oldest first)."""
    u = instruments.underlying(name)
    index = u["segment"] == "IDX_I"
    return dd.daily_candles(u["id"], days=MONTH_DAYS, instrument="INDEX" if index else "EQUITY",
                            segment="IDX_I" if index else "NSE_EQ")


def with_today(bars: list[tuple], quote: dict) -> list[tuple]:
    """Today's candle from the quote when Dhan's daily candles don't have it yet (while the market is open)."""
    today = datetime.now(dd.IST).date()
    ohlc, last = quote.get("ohlc") or {}, quote.get("last_price")
    if not last or not ohlc.get("open") or (bars and datetime.fromtimestamp(bars[-1][0], dd.IST).date() == today):
        return bars
    if datetime.now(dd.IST).weekday() >= 5:
        return bars
    start = int(datetime.combine(today, datetime.min.time(), dd.IST).timestamp())
    return bars + [(start, ohlc["open"], max(ohlc.get("high") or last, last), min(ohlc.get("low") or last, last), last, 0)]


def previous_close(bars: list[tuple]) -> float | None:
    """The close of the last session before today."""
    today = datetime.now(dd.IST).date()
    before = [b for b in bars if datetime.fromtimestamp(b[0], dd.IST).date() < today]
    return before[-1][4] if before else None


def chart(name: str, bars: list[tuple]) -> go.Figure:
    frame = pd.DataFrame(bars, columns=["t", "open", "high", "low", "close", "volume"])
    frame["day"] = pd.to_datetime(frame["t"], unit="s", utc=True).dt.tz_convert(dd.IST).dt.strftime("%d %b")
    fig = go.Figure(go.Candlestick(x=frame["day"], open=frame["open"], high=frame["high"], low=frame["low"],
                                   close=frame["close"], increasing_line_color="#1a7f37", decreasing_line_color="#cf222e",
                                   increasing_fillcolor="#1a7f37", decreasing_fillcolor="#cf222e", name=name))
    last = frame["close"].iloc[-1]
    fig.add_hline(y=last, line=dict(color="#7f8c8d", width=1, dash="dot"), annotation_text=f"{last:,.2f}",
                  annotation_position="right")
    fig.update_layout(height=460, margin=dict(l=10, r=60, t=10, b=10), xaxis_rangeslider_visible=False,
                      xaxis=dict(type="category", nticks=8), yaxis=dict(side="right", tickformat=",.0f"),
                      showlegend=False, hovermode="x unified")
    return fig


def open_builder(name: str) -> None:
    st.session_state["desk-name"] = name


st.title("Watchlist")
if "desk-watch" not in st.session_state:
    try:
        saved, version = store.read(store.WATCHLIST, DEFAULT)
    except Exception as exc:  # GitHub not reachable: the default list, not saved over
        saved, version = DEFAULT, None
        st.caption(f"The saved watchlist could not be read ({exc}); showing the default.")
    st.session_state["desk-watch"] = [n for n in saved if n in instruments.names()] or DEFAULT
    st.session_state["desk-watch-version"] = version
watch = st.session_state["desk-watch"]

left, right = st.columns([1, 2.3], gap="medium")
with left:
    with st.popover("Add or remove", width="stretch"):
        picked = st.multiselect("Underlyings", instruments.names(), default=watch, key="desk-watch-edit",
                                placeholder="Type a stock name")
        if st.button("Save the list", type="primary", width="stretch"):
            fresh = picked or DEFAULT
            error = store.write(store.WATCHLIST, fresh, st.session_state.get("desk-watch-version"), "watchlist")
            if error:
                st.error(f"Not saved: {error}")
            else:
                st.session_state["desk-watch"] = fresh
                _, st.session_state["desk-watch-version"] = store.read(store.WATCHLIST, DEFAULT)
                st.rerun()
    try:
        live = quotes(tuple(watch))
    except dd.DhanError as exc:
        st.error(f"Dhan: {exc}")
        st.stop()
    rows = []
    for n in watch:
        q = live.get(n) or {}
        last = q.get("last_price")
        try:
            prev = previous_close(daily(n))
        except dd.DhanError:
            prev = None
        change = last - prev if last and prev else None
        rows.append({"Name": n, "Price": last, "Change": change,
                     "Change %": 100 * change / prev if change is not None else None})
    table = pd.DataFrame(rows)
    shown = st.dataframe(
        table, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row", key="desk-watch-table",
        height=min(38 * (len(table) + 1) + 4, 560),
        column_config={"Price": st.column_config.NumberColumn(format="%.2f"),
                       "Change": st.column_config.NumberColumn(format="%+.2f"),
                       "Change %": st.column_config.NumberColumn(format="%+.2f%%")})
    st.caption("Click a row for its chart. Prices refresh every 15 seconds when the page reruns.")

picked_rows = shown.selection.rows if shown and shown.selection else []
if picked_rows:
    st.session_state["desk-watch-on"] = table["Name"].iloc[picked_rows[0]]
current = st.session_state.get("desk-watch-on")
current = current if current in watch else watch[0]

with right:
    head = st.columns([3, 1.2], vertical_alignment="center")
    q = live.get(current) or {}
    try:
        bars = with_today(daily(current), q)
    except dd.DhanError as exc:
        st.error(f"Dhan: {exc}")
        st.stop()
    row = table[table["Name"] == current].iloc[0]
    colour = "#1a7f37" if (row["Change"] or 0) >= 0 else "#cf222e"
    head[0].markdown(
        f"**{current}** · 1 month, daily &nbsp; <span style='font-size:1.2rem;font-weight:700'>{row['Price']:,.2f}</span> "
        f"<span style='color:{colour};font-weight:600'>{row['Change']:+,.2f} ({row['Change %']:+.2f}%)</span>"
        if pd.notna(row["Price"]) and pd.notna(row["Change"]) else f"**{current}** · 1 month, daily",
        unsafe_allow_html=True)
    if head[1].button("Build a strategy", icon="📐", width="stretch", on_click=open_builder, args=(current,)):
        st.switch_page("desk_builder_page.py")
    if bars:
        st.plotly_chart(chart(current, bars), width="stretch", config={"displayModeBar": False})
        month = pd.DataFrame(bars, columns=["t", "open", "high", "low", "close", "volume"])
        span = st.columns(3)
        span[0].metric("Month high", f"{month['high'].max():,.2f}")
        span[1].metric("Month low", f"{month['low'].min():,.2f}")
        span[2].metric("Month change", f"{100 * (month['close'].iloc[-1] / month['open'].iloc[0] - 1):+.2f}%")
    else:
        st.info("No daily candles from Dhan for this one right now.")
