"""
Option sellers' list page: the F&O stocks whose options suit SELLING today (sell_candidates.py's daily file):
rich premium for the stock's real movement (IV / RV), calm enough for the strikes (ATR / strike), liquid, and no
results or dividend before the expiry.
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import quote

import pandas as pd
import streamlit as st

import futures_simulator as fs
import sell_candidates as sc

st.title("🛡️ Option sellers' list")


@st.cache_data(ttl=600, show_spinner=False)
def load() -> dict:
    reply = fs.data_file(sc.FILE)
    reply.raise_for_status()
    return reply.json()


try:
    data = load()
except Exception as exc:  # not made yet, or GitHub not answering
    st.info(f"No sellers' list yet: it is made each trading day at about 10:05 AM ({exc}).")
    st.stop()

rules = data.get("rules", {})
made = datetime.fromisoformat(data["updated"]).strftime("%d %b %H:%M") if data.get("updated") else "–"
st.caption(f"Made {made} · expiry **{data.get('expiry', '–')}** · ATR of {data.get('atr_date', '–')}"
           + ("" if data.get("events_read") else " · ⚠ NSE's event calendar was not read: results dates not checked"))

with st.expander("📖 How stocks are picked"):
    st.markdown(
        f"""A seller earns when the option's price assumes a **bigger move than the stock makes**. A stock passes when:
- **IV ÷ RV ≥ {rules.get('iv_rv_min', sc.IV_RV_MIN):g}**: the ATM options' implied volatility is well above the stock's
  realized volatility over the last {sc.RV_DAYS} days, so the premium is rich.
- **ATR ÷ strike ≤ {rules.get('ratio_max', sc.RATIO_MAX):g}**: a normal day moves only a couple of strikes, so a strike
  sold out of the money usually stays out of reach. (High ATR ÷ strike suits buyers, not sellers.)
- **Spread ≤ {rules.get('spread_max', sc.SPREAD_MAX):g}%**: the ATM options' bid-ask spread is small enough not to eat
  the premium.
- **No results or dividend board meeting** before the expiry (NSE's event calendar): IV is high before results for a
  reason, the stock can gap.

Also shown: **premium ÷ ATR** (the ATM option's price over a normal day's move: higher is better for the seller) and the
ATM options' **OI**. These are general rules of thumb, not yet tested on this app's trades; the paper sells
(Auto Options selling page) will show whether they hold.""")

table = pd.DataFrame(data.get("stocks", []))
if table.empty:
    st.info("No stocks in the list.")
    st.stop()

table["Event before expiry"] = table["event"].map(lambda e: f"{e['purpose']} · {e['date']}" if e else "")
table["Why not"] = table["why_not"].map(lambda w: ", ".join(w))
table["Chart"] = table["symbol"].map(lambda s: f"/chart?stock={quote(s)}&tf=D")

top = st.columns([2, 2, 3], vertical_alignment="bottom")
only = top[0].toggle("Passing stocks only", value=True)
search = top[1].text_input("Find a stock", placeholder="e.g. RELIANCE").strip().upper()
top[2].caption(f"**{int(table['pass'].sum())}** of {len(table)} F&O stocks pass today")

shown = table[table["pass"]] if only else table
if search:
    shown = table[table["symbol"].str.contains(search, regex=False)]
shown = shown.sort_values("iv_rv", ascending=False, na_position="last")

st.dataframe(
    shown[["Chart", "symbol", "pass", "iv_rv", "iv", "rv", "ratio", "premium_atr", "spread", "oi", "price", "atm",
           "premium", "atr", "step", "lot", "Event before expiry", "Why not"]],
    hide_index=True, width="stretch",
    column_config={
        "Chart": st.column_config.LinkColumn("Chart", display_text="📈", width="small"),
        "symbol": "Stock", "pass": st.column_config.CheckboxColumn("Pass"),
        "iv_rv": st.column_config.NumberColumn("IV ÷ RV", format="%.2f", help="Above 1: rich premium"),
        "iv": st.column_config.NumberColumn("ATM IV %", format="%.1f"),
        "rv": st.column_config.NumberColumn(f"RV {sc.RV_DAYS}d %", format="%.1f"),
        "ratio": st.column_config.NumberColumn("ATR ÷ strike", format="%.2f", help="Low suits a seller"),
        "premium_atr": st.column_config.NumberColumn("Premium ÷ ATR", format="%.2f"),
        "spread": st.column_config.NumberColumn("Spread %", format="%.1f"),
        "oi": st.column_config.NumberColumn("ATM OI", format="localized"),
        "price": st.column_config.NumberColumn("Price", format="%.2f"),
        "atm": st.column_config.NumberColumn("ATM", format="%g"),
        "premium": st.column_config.NumberColumn("ATM premium", format="%.2f"),
        "atr": st.column_config.NumberColumn("ATR", format="%.2f"),
        "step": st.column_config.NumberColumn("Strike gap", format="%g"),
        "lot": st.column_config.NumberColumn("Lot", format="localized"),
    })
if data.get("missed"):
    with st.expander(f"Not read today ({len(data['missed'])})"):
        st.caption(" · ".join(data["missed"]))
