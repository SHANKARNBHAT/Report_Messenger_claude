"""
200 SMA tab of Technical Triggers (chartink_dashboard.py): every company on NSE's cash market whose price is above its
daily SMA 200, and every one below it, the closest to the SMA first.

The SMAs: cash_vp.py's nightly file (vp_signals.saved), with the days before a split or bonus scaled; Chartink's own
SMA is off for a few stocks after one. The price: one Chartink scan, so in market hours it is live, and counts as
today's close in the SMAs.
"""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import requests
import streamlit as st

import chartink_dashboard as cd
import lazy_tabs

SIDES = ("Above 200 SMA", "Below 200 SMA")
SMA50 = ("All", "Above 50 SMA", "Below 50 SMA")
ROWS = 4000  # more than NSE's cash market has
QUERY = ("select latest close as 'Price' WHERE( {cash} ( latest close > 0 and latest volume > 0 ) ) "
         "GROUP BY symbol ORDER BY 1 desc")
SPLIT_MOVE = (0.65, 1.5)  # a day's move outside this is a split or bonus that tonight's file will scale for


@st.cache_data(ttl=50, show_spinner=False)
def prices() -> tuple[dict[str, float], datetime]:
    """{symbol: price now} of the cash market, and the data's time."""
    with requests.Session() as session:
        session.headers.update(cd.CHARTINK_HEADERS)
        url, token, _, widgets = cd.open_dashboard(session, cd.DEFAULT_DASHBOARD)
        payload = cd.widget_payload(session, url, token, {"query": QUERY, "id": widgets[0].get("id")}, ROWS, 1)
    table, as_of = cd.widget_table(QUERY, payload)
    if table.empty or as_of is None or "Price" not in table:
        raise cd.ChartinkError("the price scan came back empty")
    price = pd.to_numeric(table["Price"], errors="coerce")
    return {s: float(p) for s, p in zip(table["Symbol"], price) if 0 < p < cd.NO_VALUE}, as_of


def rows(stocks: dict[str, dict], made_to: str, live: dict[str, float], day: str) -> pd.DataFrame:
    """Every stock of the nightly file with a 200 SMA, the closest to it first. `made_to`: the file's last day; `day`:
    the day of the `live` prices, which count as one more close in the SMAs when it is a later one."""
    found = []
    for symbol, r in stocks.items():
        if "D200" not in r or "D50" not in r:
            continue
        price, smas = r["close"], [r["D200"][0], r["D50"][0]]
        if day > made_to and symbol in live:
            price = live[symbol]
            if not SPLIT_MOVE[0] < price / r["close"] < SPLIT_MOVE[1]:
                continue
            smas = [sma + (price - r[k][1]) / n for sma, k, n in zip(smas, ("D200", "D50"), (200, 50))]
        found.append([symbol, float(price), *smas, *(100 * (price / sma - 1) for sma in smas), float(r["cr"])])
    table = pd.DataFrame(found, columns=["Symbol", "Price", "200 SMA", "50 SMA", "From 200 SMA %", "From 50 SMA %",
                                         "₹ cr a day"])
    return table.loc[table["From 200 SMA %"].abs().sort_values(kind="stable").index]


def show(show_table, key: str = "sma200") -> None:
    """The tab; `show_table`: Technical Triggers' (its chart choice and delivery columns)."""
    import vp_signals

    try:
        data = vp_signals.saved()
        stocks, made_to = data["stocks"], data["to"]
    except (requests.RequestException, OSError, ValueError, KeyError) as exc:
        st.error(f"Could not read the 200 SMAs: {exc}")
        return
    try:
        with st.spinner("Loading the prices..."):
            live, as_of = prices()
        day, when = as_of.date().isoformat(), f"prices of {as_of:%d %b, %H:%M} IST"
    except (requests.RequestException, ValueError, KeyError, cd.ChartinkError) as exc:
        live, day, when = {}, made_to, f"closes of {datetime.fromisoformat(made_to):%d %b}"
        st.warning(f"Could not read the live prices, so these are the last closes: {exc}")
    table = rows(stocks, made_to, live, day)

    traded_col, sma_col = st.columns([3, 2])
    traded = traded_col.segmented_control("Traded a day (20-day average)", list(vp_signals.TRADED), default="All",
                                          key=f"{key}-traded", help="Leaves out the stocks that trade less: small ones "
                                          "are hard to buy or sell at the price shown") or "All"
    sma50 = sma_col.segmented_control("50 SMA", SMA50, default=SMA50[0], key=f"{key}-50") or SMA50[0]
    table = table[table["₹ cr a day"] >= vp_signals.TRADED[traded]]
    if sma50 != SMA50[0]:
        table = table[table["From 50 SMA %"].gt(0) if sma50 == SMA50[1] else table["From 50 SMA %"].lt(0)]
    gap = table["From 200 SMA %"]
    found = {SIDES[0]: table[gap > 0], SIDES[1]: table[gap < 0]}
    st.markdown(f"**{len(found[SIDES[0]])}** above the 200 SMA · **{len(found[SIDES[1]])}** below · {when}")
    for tab, side in zip(lazy_tabs.tabs(list(SIDES), key=key), SIDES):
        with tab:
            if not tab.open:
                continue
            if found[side].empty:
                st.info("No stock matches.")
                continue
            percent = {c: st.column_config.NumberColumn(c, format="%+.2f%%") for c in table.columns if c.endswith("%")}
            show_table(found[side].reset_index(drop=True), percent, delivery_last=True)
    st.caption("Daily 200 SMA: the average close of the last 200 trading days, today's price included, so a stock can "
               "still change sides before 3:30 PM. The closest to the SMA first; click a column's title to sort by it. "
               "Every company on NSE's cash market listed for at least 200 trading days (no ETFs or SME stocks).")
