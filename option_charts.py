"""
The ATM CE / PE charts on 15-minute candles (Heikin Ashi or normal, from Dhan), at the day's opening ATM
strike and at the ATM now, with the strategy's entry stars (the first solid green HA candle after a red one,
opt_atm.py trades it): shared by the Option chain page (option_chain_page.py) and the Auto Options Buying
page (index_trader_page.py).
"""

from __future__ import annotations

import hashlib
import pickle
from datetime import datetime, time, timedelta
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import dhan_data as dd
import option_paper as op
import option_vp as ovp

CANDLE_UP, CANDLE_DOWN, SIGNAL_COLOR = "#1a9e6f", "#d64545", "#eda100"  # as the Auto trader chart
CHART_DAYS = 2  # trading days of 15-minute candles on the small charts
# The CE / PE chart timeframes: minutes -> (calendar days of Dhan's 15-minute bars to ask, trading days shown).
# Enough days are asked for the SMA 50 to run across the whole chart (when the contract is that old).
LEG_TIMEFRAMES = {15: (8, 2), 30: (12, 3), 60: (20, 5), 120: (35, 10), 240: (70, 20)}
# Simple moving averages of the close drawn on the CE / PE charts: length -> line colour.
SMAS = {8: "#2f6fde", 14: "#c2185b", 50: "#8a6d3b"}
SMA_NOTE = "Lines: SMA 8 (blue), SMA 14 (pink) and SMA 50 (brown) of the normal candles' close."
SESSION_OPEN, SESSION_CLOSE = time(9, 15), time(15, 30)


def tf_label(minutes: int) -> str:
    return "1 day" if minutes >= 1440 else f"{minutes} min" if minutes < 60 else f"{minutes // 60} hour"


# Lot sizes: the F&O stocks' from the ATR data (the page's underlying["lot"]), else these (opt_atm's),
# else 'futures stocks.csv'.
INDEX_LOTS = {"NIFTY": 65, "BANKNIFTY": 30}
LOTS_CSV = Path(__file__).with_name("futures stocks.csv")


@st.cache_data(ttl=86400, show_spinner=False)
def csv_lots() -> dict[str, int]:
    try:
        frame = pd.read_csv(LOTS_CSV)
        return {str(s).strip(): int(n) for s, n in zip(frame["Symbol"], frame["Lot size"]) if pd.notna(n)}
    except (OSError, KeyError, ValueError):
        return {}


def lot_size(name: str, underlying: dict) -> int | None:
    lot = underlying.get("lot") or INDEX_LOTS.get(name) or csv_lots().get(name)
    return int(lot) if lot else None


@st.cache_data(ttl=300, show_spinner=False)
def load_margin(security_id: int, quantity: int, _price: float) -> dict:
    """Kept 5 minutes per contract (not per price: a selling margin hardly moves with the premium)."""
    return dd.margin(security_id, quantity, _price, side="SELL")


def lot_costs(index: str, underlying: dict, row: pd.Series) -> None:
    """One lot of the ATM CE and PE: lot size, the premium paid to buy it, and to sell it the premium
    received and Dhan's margin blocked (its margin calculator; carry forward)."""
    lot = lot_size(index, underlying)
    if not lot:
        st.caption(f"No lot size known for {index}.")
        return
    rows, notes = [], []
    for side in ("ce", "pe"):
        ltp, sid = row.get(f"{side}_ltp"), row.get(f"{side}_id")
        if ltp is None or pd.isna(ltp):
            continue
        premium = float(ltp) * lot
        need = None
        if sid:
            try:
                reply = fetch(load_margin, int(sid), lot, float(ltp))
                need = reply.get("totalMargin") or reply.get("total_margin")
                need = float(need) if need is not None else None
            except (dd.DhanError, TypeError, ValueError) as e:
                notes.append(f"{side.upper()} margin: {e}")
        rows.append({"Option": f"{int(row['strike'])} {side.upper()}", "LTP": float(ltp), "Lot size": lot,
                     "Buy: premium paid ₹": round(premium), "Sell: premium received ₹": round(premium),
                     "Sell: margin needed ₹": round(need) if need is not None else None})
    if not rows:
        return
    st.markdown(f"**1 lot of the ATM options** ({index}, lot {lot})")
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", column_config={
        "LTP": st.column_config.NumberColumn(format="%.2f"),
        "Buy: premium paid ₹": st.column_config.NumberColumn(format="localized"),
        "Sell: premium received ₹": st.column_config.NumberColumn(format="localized"),
        "Sell: margin needed ₹": st.column_config.NumberColumn(format="localized"),
    })
    st.caption("Buying: the most you can lose is the premium paid (plus charges). Selling: the premium is "
               "received, and the broker blocks the margin (its margin calculator, carry forward, before any "
               "hedge benefit); the loss is not capped." + (" " + " · ".join(notes) if notes else ""))


def resample(bars: list[tuple], minutes: int) -> list[tuple]:
    """15-minute bars (start, open, high, low, close, volume) in `minutes` candles from 9:15 AM (as
    Chartink: 2 hours = 9:15-11:15, 11:15-1:15, 1:15-3:15, 3:15-3:30), oldest first."""
    if minutes <= 15:
        return bars
    out: list[list] = []
    step = timedelta(minutes=minutes)
    for start, open_, high, low, close, *rest in bars:
        moment = datetime.fromtimestamp(start, dd.IST)
        if not SESSION_OPEN <= moment.time() < SESSION_CLOSE:
            continue
        session = datetime.combine(moment.date(), SESSION_OPEN, dd.IST)
        begins = int((session + (moment - session) // step * step).timestamp())
        volume = (rest[0] if rest else 0) or 0
        if not out or out[-1][0] != begins:
            out.append([begins, open_, high, low, close, volume])
        else:
            c = out[-1]
            c[2], c[3], c[4], c[5] = max(c[2], high), min(c[3], low), close, c[5] + volume
    return [tuple(c) for c in out]


# The last data each loader got from Dhan: when Dhan does not answer (token being renewed, "Too many
# attempts"...), the charts and tables show it, however old, with its time instead of an error. Kept in
# memory and in files (LAST_DIR), so it is there after the app restarts too.
_LAST: dict = {}
LAST_DIR = Path(__file__).with_name(".dhan_last")
SAVE_EVERY = 60  # seconds between saving one loader's data to its file


def _last_file(key: tuple) -> Path:
    return LAST_DIR / (hashlib.sha1(repr(key).encode()).hexdigest() + ".pkl")


def _remember(key: tuple, value) -> None:
    now = datetime.now(dd.IST)
    saved = _LAST.get(key, (None, None, None))[2]
    _LAST[key] = (value, now, saved)
    if saved is None or (now - saved).total_seconds() >= SAVE_EVERY:
        try:
            LAST_DIR.mkdir(exist_ok=True)
            _last_file(key).write_bytes(pickle.dumps((value, now)))
            _LAST[key] = (value, now, now)
        except (OSError, pickle.PicklingError):
            pass


def _recall(key: tuple):
    """(value, time) last got for `key`: from memory, else its file; None if never."""
    if key in _LAST:
        return _LAST[key][:2]
    try:
        value, at = pickle.loads(_last_file(key).read_bytes())
    except (OSError, pickle.UnpicklingError, EOFError, ValueError, TypeError):
        return None
    _LAST[key] = (value, at, at)
    return value, at


def fetch(loader, *args):
    """loader(*args), remembered; if Dhan fails, the last answer for the same arguments with a note saying
    how old it is. Raises only if there never was one."""
    key = (getattr(loader, "__qualname__", repr(loader)), repr(args))
    try:
        value = loader(*args)
    except dd.DhanError as e:
        last = _recall(key)
        if last is None:
            raise
        value, at = last
        age = max(0, int((datetime.now(dd.IST) - at).total_seconds() // 60))
        old = "under a minute" if age < 1 else f"{age} min" if age < 120 else f"{age // 60} h"
        reason = str(e).split(":")[0].split(" (")[0][:90]
        when = f"{at:%H:%M:%S}" if at.date() == datetime.now(dd.IST).date() else f"{at:%d %b %H:%M}"
        wait = dd.renew_wait()
        st.caption(f"⏳ Data as of {when} ({old} old): "
                   f"The data feed is not answering right now ({reason.rstrip(')')}). "
                   + (f"Please wait about {wait // 60 + 1} min for the data to refresh." if wait
                      else "It updates by itself when the feed is back."))
        return value
    _remember(key, value)
    return value


def connected() -> bool:
    return bool(dd.secret("DHAN_CLIENT_ID") and (dd.can_make_token() or dd.secret("DHAN_ACCESS_TOKEN")))


@st.cache_data(ttl=600, show_spinner=False)
def load_expiries(underlying: dict) -> list[str]:
    return dd.expiries(underlying)


@st.cache_data(ttl=5, show_spinner=False)  # Dhan allows one chain request every 3 seconds
def load_chain(underlying: dict, expiry: str) -> tuple[float, list[dict], str]:
    price, rows = dd.option_chain(expiry, underlying)
    return price, rows, datetime.now(dd.IST).strftime("%H:%M:%S")


@st.cache_data(ttl=60, show_spinner=False)
def load_candles(security_id: int, instrument: str, days: int = 5) -> list[tuple]:
    return dd.candles(security_id, minutes=15, days=days, instrument=instrument)


@st.cache_data(ttl=300, show_spinner=False)
def load_day_open(underlying: dict) -> tuple[float, str] | None:
    """The underlying's open on its latest trading day in Dhan's 15-minute candles (today once
    the market opens), with that day's date; None if Dhan gives no candles."""
    bars = dd.underlying_candles(underlying)
    if not bars:
        return None
    day = datetime.fromtimestamp(bars[-1][0], dd.IST).date()
    first = next(b for b in bars if datetime.fromtimestamp(b[0], dd.IST).date() == day)
    return float(first[1]), day.strftime("%d %b")


def regular_strikes(rows: list[dict], underlying: dict) -> pd.DataFrame:
    """The chain's rows on the regular strike interval: after a dividend NSE also lists adjusted
    strikes (e.g. 364.75 by 365)."""
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    step = underlying["step"]
    return df[((df["strike"] / step) - (df["strike"] / step).round()).abs() < 1e-6].reset_index(drop=True)


def is_entry(ha: list[dict], k: int) -> bool:
    """The strategy's entry candle: solid green (no lower wick) right after a red one."""
    return k > 0 and ha[k]["solid"] and not ha[k - 1]["green"]


def sma(closes: list[float], length: int) -> list[float | None]:
    """The simple moving average of `closes` over `length` candles; None until there are that many."""
    return [None if pd.isna(v) else float(v) for v in pd.Series(closes, dtype=float).rolling(length).mean()]


def ha_chart(ha: list[dict], key: str, normal: list[dict] | None = None, days_shown: int = CHART_DAYS,
             closes: list[float] | None = None, levels: list[tuple] | None = None, on_pick=None,
             volume: dict | None = None) -> None:
    """A small candle chart (HA, or the `normal` candles) of the last `days_shown` trading days, the
    column's width, with an amber star under each HA entry candle and the SMAS of `closes` (the normal
    candles' closes, one per HA candle, worked out over all of them so the lines start at the left edge).
    Times are categories, so nights leave no gap. `levels`: (price, label, colour, dash) lines (the paper
    trades'); `on_pick`: called when a candle is tapped (its high, low or close: the dots, invisible);
    `volume`: the contract's volume profiles (option_vp.for_contract)."""
    shown = normal or ha
    days = sorted({datetime.fromtimestamp(c["start"], dd.IST).date() for c in ha})[-days_shown:]
    keep = [k for k, c in enumerate(ha) if datetime.fromtimestamp(c["start"], dd.IST).date() in days]
    if not keep:
        return
    label = [datetime.fromtimestamp(ha[k]["start"], dd.IST).strftime("%d %b %H:%M") for k in keep]
    figure = go.Figure(go.Candlestick(
        x=label, open=[shown[k]["open"] for k in keep], high=[shown[k]["high"] for k in keep],
        low=[shown[k]["low"] for k in keep], close=[shown[k]["close"] for k in keep], name="Normal" if normal else "HA",
        increasing=dict(line=dict(color=CANDLE_UP, width=1), fillcolor=CANDLE_UP),
        decreasing=dict(line=dict(color=CANDLE_DOWN, width=1), fillcolor=CANDLE_DOWN)))
    if closes and len(closes) == len(ha):
        for length, color in SMAS.items():
            line = sma(closes, length)
            figure.add_trace(go.Scatter(
                x=label, y=[line[k] for k in keep], mode="lines", name=f"SMA {length}",
                line=dict(color=color, width=1.3), connectgaps=False,
                hovertemplate=f"SMA {length} %{{y:,.2f}}<extra></extra>"))
    entries = [n for n, k in enumerate(keep) if is_entry(ha, k)]
    if entries:
        gap = 0.04 * (max(shown[k]["high"] for k in keep) - min(shown[k]["low"] for k in keep))
        figure.add_trace(go.Scatter(
            x=[label[n] for n in entries], y=[shown[keep[n]]["low"] - gap for n in entries], mode="markers",
            name="Entry", marker=dict(symbol="star-triangle-up", size=10, color=SIGNAL_COLOR,
                                      line=dict(width=1, color="white")),
            hovertemplate="Entry candle<br>%{x}<extra></extra>"))
    if on_pick:  # tap targets: each candle's high, low and close, so a tap gives a price
        for part in ("high", "low", "close"):
            figure.add_trace(go.Scatter(
                x=label, y=[shown[k][part] for k in keep], mode="markers", name=part.title(),
                marker=dict(size=14, opacity=0.01, color="#888"),
                hovertemplate=f"{part.title()} %{{y:,.2f}}<br>%{{x}}<extra>tap to set</extra>"))
    for value, text, color, dash in levels or []:
        figure.add_hline(y=value, line=dict(color=color, width=1.3, dash=dash),
                         annotation_text=text, annotation_position="top left", annotation_font_size=10)
    ovp.draw(figure, volume or {}, min(shown[k]["low"] for k in keep), max(shown[k]["high"] for k in keep))
    day_starts = [n for n in range(len(keep)) if n == 0 or label[n][:6] != label[n - 1][:6]]
    every = max(1, len(keep) // 6)
    figure.update_layout(
        height=230, margin=dict(l=4, r=4, t=4, b=4), showlegend=False, hovermode="x",
        xaxis=dict(type="category", rangeslider_visible=False, tickangle=0, nticks=6,
                   tickvals=[label[n] for n in range(0, len(keep), every)],
                   ticktext=[label[n][7:] if n not in day_starts else label[n][:6] for n in range(0, len(keep), every)],
                   gridcolor="rgba(128,128,128,0.10)"),
        yaxis=dict(tickformat=",.0f", gridcolor="rgba(128,128,128,0.15)", side="right", fixedrange=True))
    for n in (day_starts[1:] if len(days) <= 5 else []):  # day lines only while they stay readable
        figure.add_vline(x=n - 0.5, line=dict(color="rgba(128,128,128,0.45)", width=1, dash="dot"))
    figure.update_layout(dragmode="pan")  # dragging moves the chart
    if on_pick:
        figure.update_layout(hovermode="closest", clickmode="event+select")  # a tap picks one point
        st.plotly_chart(figure, width="stretch", key=key, config={"displayModeBar": False, "scrollZoom": True},
                        on_select=on_pick, selection_mode="points")
    else:
        st.plotly_chart(figure, width="stretch", key=key, config={"displayModeBar": False, "scrollZoom": True})


def leg_charts(index: str, underlying: dict, row: pd.Series, key: str, normal: bool, minutes: int = 15,
               paper: bool = False, vp_periods=()) -> None:
    """The CE and PE of one strike side by side: the chart and the last 12 HA candles; with `paper`, the
    paper trade form under each chart (option_paper.py), its levels and trades drawn on it; `vp_periods`: the
    volume profiles drawn on it (option_vp.PERIODS)."""
    cols = st.columns(2)
    for col, side in zip(cols, ("ce", "pe")):
        sid = row.get(f"{side}_id")
        with col:
            st.markdown(f"**{index} {int(row['strike'])} {side.upper()}** · LTP {row.get(f'{side}_ltp')}")
            if not sid:
                st.caption("No security id for this option.")
                continue
            try:
                ask, days_shown = LEG_TIMEFRAMES[minutes]
                raw = resample(fetch(load_candles, int(sid), underlying["instrument"], ask), minutes)
                ha = dd.heikin_ashi(raw)
            except dd.DhanError as e:
                st.error(str(e))
                continue
            if not ha:
                st.caption("No candles yet.")
                continue
            chart_key = f"{key}-{index}-{side}-{minutes}"
            form_key = f"paper-{index}-{int(row['strike'])}-{side}"
            volume = ovp.for_contract(sid, underlying["instrument"], vp_periods)
            ha_chart(ha, key=chart_key, volume=volume,
                     normal=[{"start": b[0], "open": b[1], "high": b[2], "low": b[3], "close": b[4]} for b in raw]
                     if normal else None, days_shown=days_shown, closes=[b[4] for b in raw],
                     levels=op.levels_on_chart(form_key, sid) if paper else None,
                     on_pick=(lambda c=chart_key, f=form_key: op.pick_into(c, f)) if paper else None)
            ovp.caption(volume, vp_periods)
            if paper:
                op.order_form(index, underlying, row["strike"], side, sid, row.get(f"{side}_ltp"), ha,
                              lot_size(index, underlying), form_key,
                              targets=ovp.targets(volume, float(row.get(f"{side}_ltp") or 0)))
            last = ha[-12:]
            frame = pd.DataFrame({
                "Time": [datetime.fromtimestamp(c["start"], dd.IST).strftime("%d %b %H:%M") for c in last],
                "HA Open": [c["open"] for c in last], "HA High": [c["high"] for c in last],
                "HA Low": [c["low"] for c in last], "HA Close": [c["close"] for c in last],
                "Candle": ["🟢 solid" if c["solid"] else "🟢" if c["green"] else "🔴" for c in last],
            })
            start = len(ha) - len(last)
            frame["Entry?"] = ["✅" if is_entry(ha, start + k) else "" for k in range(len(last))]
            st.dataframe(frame.iloc[::-1].style.format(precision=2), hide_index=True, width="stretch")
            st.caption("The newest candle (top) may still be forming.")


CANDLE_STYLES = ("Heikin Ashi", "Normal")


def candle_choice(prefix: str, where: str) -> bool:
    """The Heikin Ashi / Normal switch right above a pair of CE / PE charts (True: Normal). Each pair has its own
    switch, all kept on one choice: changing one changes the others (at the next run, which the change starts)."""
    shared, key = f"{prefix}-leg-candles", f"{prefix}-leg-candles-{where}"
    st.session_state[key] = st.session_state.get(shared, CANDLE_STYLES[0])

    def keep():
        st.session_state[shared] = st.session_state[key] or st.session_state.get(shared, CANDLE_STYLES[0])
    st.segmented_control("Chart candles", CANDLE_STYLES, key=key, on_change=keep,
                         help="The table and the stars stay Heikin Ashi (the strategy's)")
    return st.session_state.get(shared, CANDLE_STYLES[0]) == "Normal"


def atm_section(index: str, underlying: dict, df: pd.DataFrame, price: float, prefix: str,
                paper: bool = False) -> None:
    """The heading with the Heikin Ashi / normal switch, then the CE and PE charts at the day's opening
    ATM strike (when it differs from the ATM now) and at the ATM now. `df`: regular_strikes of the chain;
    `prefix` keeps the widget keys of each page apart."""
    atm = dd.atm_strike(price, underlying)
    i = (df["strike"] - atm).abs().idxmin()
    head = st.columns([2, 3])
    minutes = head[1].segmented_control("Timeframe", list(LEG_TIMEFRAMES), default=15, format_func=tf_label,
                                        key=f"{prefix}-leg-tf") or 15
    head[0].subheader(f"ATM CE / PE, {tf_label(minutes)} candles")
    st.caption("Strategy entry (amber star): the first solid green HA candle (no lower wick) after a red one "
               "(the auto trader trades it on 15 minutes). SL: that candle's previous HA candle's low. Charts: the "
               f"last {LEG_TIMEFRAMES[minutes][1]} trading days; 30 minutes and up are made from the 15-minute "
               "candles from 9:15 AM. " + SMA_NOTE)
    vp_periods = ovp.picker(prefix)
    # First the day's opening (BOD) ATM strike: where the ATM was at the first candle, e.g. 25350
    # when the day ended at 25800; shown only when it differs from the ATM now. Then the ATM now.
    try:
        opened = fetch(load_day_open, underlying)
    except dd.DhanError as e:
        opened = None
        st.caption(f"Opening ATM not available: {e}")
    if opened:
        open_price, open_day = opened
        open_atm = dd.atm_strike(open_price, underlying)
        j = (df["strike"] - open_atm).abs().idxmin()
        if open_atm == atm:
            st.caption(f"Opening ATM ({open_day}, open {open_price:,.2f}) is the same strike, {atm:,.0f}.")
        elif abs(df.loc[j, "strike"] - open_atm) > 1e-6:
            st.caption(f"Opening ATM {open_atm:,.0f} is not in the option chain for this expiry.")
        else:
            st.markdown(f"[⬇ Jump to Now: ATM {atm:,.0f}](#{prefix}-now)")
            st.markdown(f"##### At the open ({open_day}, {index} {open_price:,.2f}): ATM {open_atm:,.0f}")
            leg_charts(index, underlying, df.loc[j], key=f"{prefix}-open", normal=candle_choice(prefix, "open"),
                       minutes=minutes,
                       paper=paper, vp_periods=vp_periods)

    st.markdown(f'<div id="{prefix}-now"></div>', unsafe_allow_html=True)  # the jump link's target
    st.markdown(f"##### Now: ATM {atm:,.0f}")
    lot_costs(index, underlying, df.loc[i])
    leg_charts(index, underlying, df.loc[i], key=f"{prefix}-now", normal=candle_choice(prefix, "now"), minutes=minutes,
               paper=paper, vp_periods=vp_periods)
