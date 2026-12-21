"""
Screener.in stocks: the user's Screener.in screen of low-debt, high-return companies (screener_stocks.csv, pasted from
Screener on 21 Dec 2026: Debt to equity < 0.3, ROCE > 15, interest cover > 5, market cap > Rs 1000 cr, 5-year profit
growth > 10%, pledge < 5%), split in two: the F&O stocks on the OPTIONS page, the rest on the CASH page
(screener_options_page.py, screener_cash_page.py).

Screener's own figures (results to Mar 2026 mostly) as pasted; next to them, from the app's data, where the price is
now against the 1 year / 2 year POC and the daily 200 / 50 SMA (cash_vp.py's nightly file, vp_signals.saved; the F&O
stocks with the futures' own levels). A company without an NSE symbol found (BSE-only or SME) is left out.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

import pandas as pd
import requests
import streamlit as st

FILE = Path(__file__).with_name("screener_stocks.csv")
SCREEN = ("Debt / equity under 0.3 · ROCE over 15% · interest cover over 5 · market cap over ₹1,000 cr · "
          "5-year profit growth over 10% · pledge under 5%")
SCREENED = "21 Dec 2026"
POSITIONS = ("All", "Below 1Y & 2Y POC", "Above 1Y & 2Y POC", "Below 200 SMA", "Above 200 SMA")


@st.cache_data(ttl=3600, show_spinner=False)
def listed() -> pd.DataFrame:
    table = pd.read_csv(FILE, dtype={"Symbol": str})
    return table[table["Symbol"].notna() & (table["Symbol"].str.strip() != "")].reset_index(drop=True)


def fno_symbols() -> set[str]:
    import observation

    return observation.fno()


def with_levels(table: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    """The Screener rows with the app's price, POCs and SMAs (blank when the nightly file hasn't the stock), and the
    file's date."""
    import vp_signals

    try:
        data = vp_signals.saved()
        stocks, made_to = data["stocks"], data["to"]
    except (requests.RequestException, OSError, ValueError, KeyError) as exc:
        st.warning(f"Could not read the POC and SMA levels, so only Screener's figures show: {exc}")
        stocks, made_to = {}, ""
    rows = []
    for symbol in table["Symbol"]:
        r = stocks.get(symbol) or {}
        price = r.get("close")
        poc1, poc2 = r.get("1Y POC"), r.get("2Y POC")
        sma200 = (r.get("D200") or [None])[0]
        sma50 = (r.get("D50") or [None])[0]

        def gap(level):
            return 100 * (price / level - 1) if price and level else None
        rows.append({"Price": price, "vs 1Y POC %": gap(poc1), "vs 2Y POC %": gap(poc2), "vs 200 SMA %": gap(sma200),
                     "vs 50 SMA %": gap(sma50), "1Y POC": poc1, "2Y POC": poc2, "₹ cr a day": r.get("cr")})
    return pd.concat([table, pd.DataFrame(rows)], axis=1), made_to


def show(fno: bool) -> None:
    """The F&O stocks of the list (OPTIONS) or the rest (CASH)."""
    st.markdown(f"#### Screener.in stocks · {'F&O' if fno else 'cash market'}")
    st.caption(f"Your Screener.in screen of {SCREENED}: {SCREEN}.")
    table = listed()
    futures = fno_symbols()
    if not futures:
        st.warning("The F&O list could not be read, so every stock shows here.")
    else:
        table = table[table["Symbol"].isin(futures) == fno].reset_index(drop=True)
    table, made_to = with_levels(table)
    table["Profit chg %"] = 100 * (table["PAT 12M cr"] / table["PAT prev 12M cr"].where(table["PAT prev 12M cr"] > 0) - 1)

    import nse_daily

    try:  # NSE's delivery of the last trading day: 🔥, Deliv %, its 5-day average, delivered vs usual
        table = nse_daily.add_delivery(table)
    except Exception as exc:  # the delivery columns are extra: the table shows without them
        st.caption(f"Delivery not available just now: {exc}")
    key = f"screener-{'fno' if fno else 'cash'}"
    left, right = st.columns([3, 2])
    where = left.segmented_control("**Price now**", POSITIONS, default=POSITIONS[0], key=f"{key}-where") or POSITIONS[0]
    big = right.toggle("Profit not falling", key=f"{key}-growing",
                       help="Leaves out the companies whose last 12 months' profit is below the 12 months before")
    hot = "Deliv" in table and right.toggle("🔥 delivery only", key=f"{key}-hot",
                                            help="Only the stocks with 🔥 delivery on the last trading day")
    if where == POSITIONS[1]:
        table = table[(table["vs 1Y POC %"] < 0) & (table["vs 2Y POC %"] < 0)]
    elif where == POSITIONS[2]:
        table = table[(table["vs 1Y POC %"] > 0) & (table["vs 2Y POC %"] > 0)]
    elif where == POSITIONS[3]:
        table = table[table["vs 200 SMA %"] < 0]
    elif where == POSITIONS[4]:
        table = table[table["vs 200 SMA %"] > 0]
    if big:
        table = table[~(table["Profit chg %"] < 0)]
    if hot:
        table = table[table["Deliv"] == "🔥"]
    st.markdown(f"**{len(table)}** stocks" + (f" · prices: closes of {pd.Timestamp(made_to):%d %b}" if made_to else ""))
    if table.empty:
        st.info("No stock matches.")
        return
    kind = "" if fno else "&kind=cash"
    table.insert(0, "Chart", table["Symbol"].map(lambda s: f"/chart?stock={quote(s, safe='')}&tf=D{kind}"))
    delivery = [c for c in ("Deliv", "Deliv %", "Deliv 5D avg", nse_daily.DELIVERED_TIMES) if c in table]
    columns = ["Chart", "Company", *delivery, "Price", "vs 1Y POC %", "vs 2Y POC %", "vs 200 SMA %", "vs 50 SMA %", "Mar cap cr",
               "P/E", "ROCE %", "Debt/Eq", "Int cover", "PAT 12M cr", "Profit chg %", "Promoter %", "Promoter chg %",
               "FII %", "DII %", "₹ cr a day", "1Y POC", "2Y POC"]
    percent = {c: st.column_config.NumberColumn(c, format="%+.1f%%") for c in
               ("vs 1Y POC %", "vs 2Y POC %", "vs 200 SMA %", "vs 50 SMA %", "Profit chg %", "Promoter chg %")}
    st.dataframe(
        table[columns], hide_index=True, width="stretch", height=min(38 + 35 * len(table), 760),
        column_config={"Chart": st.column_config.LinkColumn("Symbol", display_text=r"stock=([^&]+)", pinned=True,
                                                            help="Opens the chart"),
                       "Company": st.column_config.TextColumn("Company", pinned=True),
                       "Price": st.column_config.NumberColumn("Price", format="%.2f"),
                       "Mar cap cr": st.column_config.NumberColumn("Mar cap ₹ cr", format="localized"),
                       "PAT 12M cr": st.column_config.NumberColumn("Profit 12M ₹ cr", format="localized"),
                       "ROCE %": st.column_config.NumberColumn("ROCE %", format="%.0f%%"),
                       "Promoter %": st.column_config.NumberColumn("Promoter %", format="%.0f%%"),
                       "FII %": st.column_config.NumberColumn("FII %", format="%.1f%%"),
                       "DII %": st.column_config.NumberColumn("DII %", format="%.1f%%"),
                       "₹ cr a day": st.column_config.NumberColumn("₹ cr a day", format="%.1f",
                                                                   help="Traded a day, 20-day average"),
                       "1Y POC": st.column_config.NumberColumn("1Y POC", format="%.2f"),
                       "2Y POC": st.column_config.NumberColumn("2Y POC", format="%.2f")} | percent
                      | {c: v for c, v in nse_daily.COLUMNS.items() if c in delivery})
    st.caption("Screener's figures as pasted on " + SCREENED + " (most results to Mar 2026); they don't update by "
               "themselves: paste a new screen to refresh the list. Price, POCs and SMAs: the app's nightly data (the "
               "last close). " + nse_daily.delivery_note() + " Highest ROCE first; click a column's title to sort. Low debt and high ROCE pick quality "
               "businesses, not the time to buy: the backtests found no edge in being above or below the POC.")
