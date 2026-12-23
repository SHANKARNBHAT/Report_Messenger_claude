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

st.title("🛡️ Option sellers' & buyers' list")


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
table["Chart"] = table["symbol"].map(lambda s: f"/chart?stock={quote(s)}&tf=D")
for col in ("poc_gap", "poc_near", "zone", "buy_pass", "buy_why_not", "rv_year", "iv_rv1y", "squeeze"):  # older lists lack them
    if col not in table:
        table[col] = None
table["Zone"] = table["zone"].map({"calm": "🟢 calm", "moving": "🔥 moving"}).fillna("")
COLUMNS = {
    "Chart": st.column_config.LinkColumn("Chart", display_text="📈", width="small"),
    "symbol": "Stock", "Pass": st.column_config.CheckboxColumn("Pass"),
    "iv_rv": st.column_config.NumberColumn("IV ÷ RV", format="%.2f", help="Above 1: rich premium; below 1: cheap"),
    "iv_rv1y": st.column_config.NumberColumn("IV ÷ RV 1Y", format="%.2f",
                                             help="IV against the stock's usual (1 year) movement: at or below 1, cheap"),
    "rv_year": st.column_config.NumberColumn("RV 1Y %", format="%.1f"),
    "squeeze": st.column_config.NumberColumn("Squeeze", format="%.2f",
                                             help="RV 20d ÷ RV 1Y: below 1 the stock is quieter than usual (lower = tighter)"),
    "iv": st.column_config.NumberColumn("ATM IV %", format="%.1f"),
    "rv": st.column_config.NumberColumn(f"RV {sc.RV_DAYS}d %", format="%.1f"),
    "ratio": st.column_config.NumberColumn("ATR ÷ strike", format="%.2f"),
    "premium_atr": st.column_config.NumberColumn("Premium ÷ ATR", format="%.2f"),
    "spread": st.column_config.NumberColumn("Spread %", format="%.1f"),
    "oi": st.column_config.NumberColumn("ATM OI", format="localized"),
    "Zone": st.column_config.TextColumn("POC zone", help="🟢 calm: the 1Y and previous year POCs within 20% and the price "
                                        "within 7% of one (moved 6-8% less the next month in the test); 🔥 moving: the "
                                        "POCs 35%+ apart or the price 15%+ from both (moved more)"),
    "poc_gap": st.column_config.NumberColumn("POC gap %", format="%.1f", help="1Y POC vs the previous year's POC"),
    "poc_near": st.column_config.NumberColumn("From POC %", format="%.1f", help="Price from the nearer of the two"),
    "price": st.column_config.NumberColumn("Price", format="%.2f"),
    "atm": st.column_config.NumberColumn("ATM", format="%g"),
    "premium": st.column_config.NumberColumn("ATM premium", format="%.2f"),
    "atr": st.column_config.NumberColumn("ATR", format="%.2f"),
    "step": st.column_config.NumberColumn("Strike gap", format="%g"),
    "lot": st.column_config.NumberColumn("Lot", format="localized"),
}


def show(kind: str) -> None:
    """The Sellers or Buyers tab: `kind` "sell" / "buy"."""
    sell = kind == "sell"
    t = table.assign(Pass=table["pass" if sell else "buy_pass"].fillna(False).astype(bool),
                     **{"Why not": table["why_not" if sell else "buy_why_not"].map(lambda w: ", ".join(w or []))})
    top = st.columns([2, 2, 3], vertical_alignment="bottom")
    only = top[0].toggle("Passing stocks only", value=True, key=f"{kind}-only")
    search = top[1].text_input("Find a stock", placeholder="e.g. RELIANCE", key=f"{kind}-find").strip().upper()
    top[2].caption(f"**{int(t['Pass'].sum())}** of {len(t)} F&O stocks pass today")
    shown = t[t["Pass"]] if only else t
    if search:
        shown = t[t["symbol"].str.contains(search, regex=False)]
    # sellers: the richest premium first; buyers: the cheapest
    shown = shown.sort_values("iv_rv" if sell else "iv_rv1y", ascending=not sell, na_position="last")
    vol = ["iv_rv", "iv", "rv"] if sell else ["iv_rv1y", "squeeze", "iv", "rv_year", "rv", "iv_rv"]
    cols = ["Chart", "symbol", "Pass", *vol, "ratio", "Zone", "poc_gap", "poc_near", "premium_atr",
            "spread", "oi", "price", "atm", "premium", "atr", "step", "lot", "Event before expiry", "Why not"]
    # The deciding columns first; the rest behind a switch (phones).
    main = (["Chart", "symbol", "Pass", "iv_rv", "ratio", "Zone", "spread", "Event before expiry", "Why not"] if sell else
            ["Chart", "symbol", "Pass", "iv_rv1y", "squeeze", "Zone", "spread", "Event before expiry", "Why not"])
    if not st.toggle("More columns", value=False, key=f"{kind}-more",
                     help="IV and RV themselves, POC gap, premium ÷ ATR, OI, price, ATM, premium, ATR, strike gap, lot"):
        cols = main
    st.dataframe(shown[cols], hide_index=True, width="stretch", column_config=COLUMNS)


sell_tab, buy_tab = st.tabs(["🛡️ Sellers", "🎯 Buyers"])
with sell_tab:
    show("sell")
with buy_tab:
    st.caption(f"**Buying:** a stock passes when its ATM options are **cheap for how the stock really moves** (IV ÷ RV 1Y ≤ "
               f"{rules.get('buy_iv_rv_max', sc.BUY_IV_RV_MAX):g}: implied volatility at or under the stock's usual, 1 "
               "year movement) and the spread is ≤ {rules.get('spread_max', sc.SPREAD_MAX):g}%. "
               "A buyer needs the move to beat the premium's decay, so the cheaper the premium for the movement, the "
               "better. **Squeeze** (RV 20d ÷ RV 1Y) below 1 = quieter than usual: in the test the quietest fifth moved "
               "about 32% more the next month than its last 20 days, which is why IV is judged against the 1 year "
               "movement, not the last 20 days. A squeeze breakout gave no direction in the tests: it says cheap, "
               "not which way. 🔥 moving stocks (far from their POCs, or POCs far apart) moved more the next month in the "
               "test; a results date before expiry means a likely big move but also a likely IV drop after it. ATR ÷ "
               "strike is shown, but in the paper buys (30 Nov-22 Dec) every ATR ÷ strike group lost.")
    show("buy")
if data.get("missed"):
    with st.expander(f"Not read today ({len(data['missed'])})"):
        st.caption(" · ".join(data["missed"]))
