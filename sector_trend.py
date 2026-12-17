"""
Industry sectors (the Pre open page's Industry Sector news tab): each NSE sector index's trend by the SMA rules
(price, SMA 20, SMA 50; SMA 200 for the long term) and where it stands against its daily, weekly and monthly CPR.

Data: Dhan's daily candles of each index (IDX_I; the ids from Dhan's scrip master) and one quote request for the
live prices. CPR: cpr.py (Frank Ochoa).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

import pandas as pd
import streamlit as st

import cpr
import dhan_data

# (Dhan security id, name): NIFTY 50 first, as the benchmark.
SECTORS = [
    (13, "NIFTY 50"), (25, "Bank"), (15, "Private Bank"), (33, "PSU Bank"), (27, "Financial Services"),
    (495, "Fin Services ex Bank"), (803, "Capital Markets"), (29, "IT"), (473, "India Digital"), (32, "Pharma"),
    (447, "Healthcare"), (14, "Auto"), (491, "EV & New Age Auto"), (818, "Mobility"), (28, "FMCG"),
    (466, "Consumer Durables"), (40, "Consumption"), (825, "Rural"), (31, "Metal"), (39, "Commodities"),
    (42, "Energy"), (470, "Oil & Gas"), (34, "Realty"), (814, "Housing"), (43, "Infra"), (474, "Manufacturing"),
    (493, "Defence"), (41, "PSE"), (45, "CPSE"), (44, "MNC"), (46, "Services"), (30, "Media"), (815, "Tourism"),
    (830, "Transport & Logistics"),
]
SMAS = (20, 50, 200)
HISTORY_DAYS = 450  # calendar days of daily candles: enough for the SMA 200 and the monthly CPR's history
DAILY_WIDTHS = 30   # the last days' CPR widths a daily CPR is called narrow / wide against
STATE_ORDER = {"🟢 Bullish": 0, "⚪ Sideways": 1, "🔴 Bearish": 2}
WHERE = {"above": "▲ above", "below": "▼ below", "inside": "↔ inside"}


@st.cache_data(ttl=12 * 3600, show_spinner=False)
def history(sid: int, day: str) -> list[tuple]:
    """The index's daily candles (start, open, high, low, close) before `day`, oldest first. A Dhan failure
    raises, so it isn't kept in the cache (safe_history turns it into [])."""
    bars = dhan_data.daily_candles(sid, days=HISTORY_DAYS, instrument="INDEX", segment="IDX_I")
    return [tuple(b[:5]) for b in bars if datetime.fromtimestamp(b[0], dhan_data.IST).date().isoformat() < day]


def safe_history(sid: int, day: str) -> list[tuple]:
    try:
        return history(sid, day)
    except dhan_data.DhanError:
        return []


@st.cache_data(ttl=60, show_spinner=False)
def live(ids: tuple[int, ...]) -> dict[int, float]:
    """{id: last price} from one Dhan quote request ({} if it fails)."""
    try:
        data = dhan_data.post("/marketfeed/quote", {"IDX_I": list(ids)})
    except dhan_data.DhanError:
        return {}
    quotes = (data.get("data") or {}).get("IDX_I") or {}
    return {sid: float(quotes[str(sid)]["last_price"]) for sid in ids if (quotes.get(str(sid)) or {}).get("last_price")}


def market_open(now: datetime) -> bool:
    return now.weekday() < 5 and (9, 15) <= (now.hour, now.minute) <= (15, 30)


def trend(price: float, s20: float | None, s50: float | None) -> str:
    """🟢 Bullish: price above SMA 20 and SMA 20 above SMA 50; 🔴 Bearish: the mirror; ⚪ Sideways: anything else."""
    if s20 is None or s50 is None:
        return "⚪ Sideways"
    if price > s20 > s50:
        return "🟢 Bullish"
    if price < s20 < s50:
        return "🔴 Bearish"
    return "⚪ Sideways"


def why(price: float, s20: float | None, s50: float | None) -> str:
    """The SMA picture in words, e.g. a Sideways that is a pullback in an uptrend."""
    if s20 is None or s50 is None:
        return "not enough candles"
    up, above = s20 > s50, price > s20
    if up and above:
        return "uptrend: above a rising SMA 20"
    if not up and not above:
        return "downtrend: below a falling SMA 20"
    if up:
        return "pullback in an uptrend (below SMA 20, SMA 20 > 50)"
    return "bounce in a downtrend (above SMA 20, SMA 20 < 50)"


def daily_cpr(bars: list[tuple]) -> dict | None:
    """Today's CPR (from the last finished day), its size against the last DAILY_WIDTHS days' and its relation to
    yesterday's."""
    if len(bars) < 2:
        return None
    cur = cpr.levels(*bars[-1][2:5])
    widths = [cpr.levels(*b[2:5])["Width %"] for b in bars[-1 - DAILY_WIDTHS:-1]]
    rank = sum(w < cur["Width %"] for w in widths) / len(widths) if len(widths) >= cpr.MIN_HISTORY else None
    size = "" if rank is None else "Narrow" if rank <= cpr.NARROW else "Wide" if rank >= cpr.WIDE else "Normal"
    return cur | {"Size": size, "Relation": cpr.relation(cur, cpr.levels(*bars[-2][2:5]))}


def row(sid: int, name: str, bars: list[tuple], now_price: float | None, today: date) -> dict | None:
    if len(bars) < 2:
        return None
    closes = [b[4] for b in bars]
    price = now_price if now_price is not None else closes[-1]
    prev = closes[-1] if now_price is not None else closes[-2]
    series = closes + ([price] if now_price is not None else [])  # today's price as today's close
    sma = {n: sum(series[-n:]) / n if len(series) >= n else None for n in SMAS}
    out = {"Sector": name, "State": trend(price, sma[20], sma[50]), "Why": why(price, sma[20], sma[50]),
           "Price": price,
           "Day %": 100 * (price / prev - 1) if prev else None,
           "vs SMA 20 %": 100 * (price / sma[20] - 1) if sma[20] else None,
           **{f"SMA {n}": sma[n] for n in SMAS},
           "Long term": "" if sma[200] is None else "▲ above SMA 200" if price > sma[200] else "▼ below SMA 200"}
    d = daily_cpr(bars)
    if d:
        out |= {"Daily CPR": f"{WHERE[cpr.where(price, d)]}" + (f" · {d['Size'].lower()}" if d["Size"] else ""),
                "Pivot": d["Pivot"], "TC": d["Top"], "BC": d["Bottom"], "vs yesterday's": d["Relation"]}
    periods = cpr.read(bars, today)
    for period in ("Weekly", "Monthly"):
        c = periods.get(period)
        if c:
            out[f"{period} CPR"] = f"{WHERE[cpr.where(price, c)]} {c['Pivot']:,.0f}"
    out["1M %"] = 100 * (price / closes[-21] - 1) if len(closes) > 21 else None
    return out


def table(today: date) -> pd.DataFrame:
    now = datetime.now(dhan_data.IST)
    day = today.isoformat()
    safe_history(SECTORS[0][0], day)  # the first alone: it makes the Dhan token if one is needed
    with ThreadPoolExecutor(3) as pool:  # Dhan's data API: a few requests a second
        got = dict(zip([sid for sid, _ in SECTORS], pool.map(lambda s: safe_history(s[0], day), SECTORS)))
    prices = live(tuple(sid for sid, _ in SECTORS)) if market_open(now) else {}
    rows = [r for sid, name in SECTORS if (r := row(sid, name, got[sid], prices.get(sid), today))]
    return pd.DataFrame(rows)


def show() -> None:
    today = datetime.now(dhan_data.IST).date()
    with st.spinner("Reading the sector indices..."):
        t = table(today)
    if t.empty:
        st.warning("The sector indices couldn't be read from Dhan just now.")
        return
    nifty = t[t["Sector"] == "NIFTY 50"]
    sectors = t[t["Sector"] != "NIFTY 50"]
    counts = sectors["State"].value_counts()
    m = st.columns(4)
    if not nifty.empty:
        n = nifty.iloc[0]
        m[0].metric("NIFTY 50", f"{n['Price']:,.2f}", f"{n['Day %']:+.2f}% · {n['State']}", delta_color="off")
    for col, state in zip(m[1:], STATE_ORDER):
        col.metric(state, f"{int(counts.get(state, 0))} of {len(sectors)}")
    st.caption(("Live prices" if market_open(datetime.now(dhan_data.IST)) else "Last close") +
               " · the strongest bullish sectors first, the weakest bearish last")
    order = t["State"].map(STATE_ORDER).where(t["Sector"] != "NIFTY 50", -1)
    t = t.assign(_o=order, _v=-t["vs SMA 20 %"]).sort_values(["_o", "_v"]).drop(columns=["_o", "_v"])

    def colour(v):
        if not isinstance(v, str):
            return ""
        return ("color: #15803d" if v.startswith(("🟢", "▲")) else "color: #b91c1c" if v.startswith(("🔴", "▼"))
                else "")

    pct = ["Day %", "vs SMA 20 %", "1M %"]
    levels = ["Price", *[f"SMA {n}" for n in SMAS], "Pivot", "TC", "BC"]
    styled = (t.style.map(colour).map(lambda v: "" if pd.isna(v) else "color: #15803d" if v > 0 else "color: #b91c1c"
                                      if v < 0 else "", subset=[c for c in pct if c in t])
              .format({c: "{:+.2f}" for c in pct if c in t} | {c: "{:,.2f}" for c in levels if c in t}, na_rep=""))
    st.dataframe(styled, hide_index=True, width="stretch", height=min(1250, 40 + 35 * len(t)),
                 column_config={"Sector": st.column_config.TextColumn("Sector", pinned=True),
                                "State": st.column_config.TextColumn("State", help="By the SMA rules (📖 below)"),
                                "Daily CPR": st.column_config.TextColumn(
                                    "Daily CPR", help="Where the price is against today's CPR; its width against the "
                                                      f"last {DAILY_WIDTHS} days'"),
                                "TC": st.column_config.NumberColumn("CPR top", format="%.2f"),
                                "BC": st.column_config.NumberColumn("CPR bottom", format="%.2f"),
                                "vs yesterday's": st.column_config.TextColumn(
                                    "vs yesterday's CPR", help="Higher value / overlapping higher: bullish; lower: "
                                                               "bearish; inside: a breakout is coming; outside: "
                                                               "sideways")})
    with st.expander("📖 The rules"):
        st.caption("State, from the daily closes (today's price as today's): 🟢 Bullish: the price above its SMA 20 "
                   "and the SMA 20 above the SMA 50 (an uptrend); 🔴 Bearish: the price below its SMA 20 and the SMA "
                   "20 below the SMA 50; ⚪ Sideways: anything else (the price and the averages disagree). Long "
                   "term: above or below the SMA 200. CPR (Frank Ochoa): from the last finished day's (week's, "
                   "month's) high, low and close: Pivot = (H + L + C) / 3, BC = (H + L) / 2, TC = 2 × Pivot − BC. "
                   "Above the CPR is bullish, below bearish, inside undecided; a narrow daily CPR points to a "
                   "trending day, a wide one to a range. Prices: Dhan (live in market hours). Rules-based, "
                   "not advice.")
