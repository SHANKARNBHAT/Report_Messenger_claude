"""
Strategy scorecard page: every paper strategy of the bot (trades/ on the data branch) in one table, with the verdict
of scorecard.py: proven, losing, no edge yet or still testing, after brokerage, taxes and the bid-ask spread.
"""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import auto_trader_page as atp
import opt_sell
import scorecard as sc
import strategies

st.title("📒 Strategy scorecard")
st.caption(
    f"Is a strategy's result real or luck? Each row is one paper strategy, net of brokerage, taxes and the bid-ask "
    f"spread. **Range** is where the average per trade really lies, 95% of the time (the trading days resampled, so a "
    f"day of trades that all went one way counts as one bet). Rules fixed in advance: after **{sc.MIN_TRADES} trades**, "
    f"✅ **Proven** when the whole range is above ₹0, ❌ **Losing** when it's below, ➖ **No edge yet** when it spans "
    f"₹0; before that 🧪 **Testing**.")

history = atp.load_trades("trades")
if history.empty:
    st.info("No closed trades yet.")
    st.stop()

# Switched off on 23 Dec 2026 for their losses (auto_trader.RETIRED / SELL_ONLY): OPT RSI and OPT RSI X still
# find signals for their sells, but buy nothing.
SWITCHED_OFF = {"OPT STK HA", "RSI Weekly", "OPT RSI", "OPT RSI X"}
RETIRED = {*atp.RETIRED_SYSTEMS, *atp.HIDDEN_SYSTEMS, *atp.INDEX_SYSTEMS, *SWITCHED_OFF}
# Removed on 26 Dec 2026: not shown at all, even with "Show retired strategies" (their trades stay in the data).
REMOVED = {"RSI Weekly", "OPT RSI", "OPT RSI X"}
history = history[~history["System"].isin(REMOVED)]
live_col = history["live"] if "live" in history else pd.Series(False, index=history.index)
mirror = history["mirror_of"] if "mirror_of" in history else pd.Series(None, index=history.index)
live_ids = set(history.loc[live_col == True, "id"])  # noqa: E712 (NaN-safe)


def name(system: str, live, mirror_of) -> str:
    """The strategy's name; BANKNIFTY's live OTM rule (and its sells / hedges) as their own rows."""
    if live == True or (isinstance(mirror_of, str) and mirror_of in live_ids):  # noqa: E712
        return {"OPT ATM HA": "OPT OTM HA live", "SELL ATM HA": "SELL OTM HA live",
                "HEDGED ATM HA": "HEDGED OTM HA live"}.get(system, f"{system} live")
    return system


def area(system: str) -> str:
    if system in opt_sell.SELL_OF:
        return "Options · hedged sell"
    if system in opt_sell.BUY_OF:
        return "Options · sell"
    if system.startswith("OPT"):
        return "Options · buy"
    return "Futures"


history = history.assign(Strategy=[name(s, l, m) for s, l, m in zip(history["System"], live_col, mirror)],
                         Area=history["System"].map(area),
                         Retired=history["System"].isin(RETIRED))
top = st.columns([2, 3], vertical_alignment="bottom")
show_retired = top[0].toggle("Show retired strategies", value=False)
areas = top[1].multiselect("Areas", sorted(history["Area"].unique()), default=sorted(history["Area"].unique()))
picked = history[history["Area"].isin(areas) & (show_retired | ~history["Retired"])]
if picked.empty:
    st.info("Nothing to show with these filters.")
    st.stop()

with st.spinner("Working out the ranges…"):
    table = sc.table(picked, by="Strategy")
table.insert(1, "Area", table["Strategy"].map(picked.drop_duplicates("Strategy").set_index("Strategy")["Area"]))
table.insert(1, "What it is", table["Strategy"].map(strategies.plain))
# The columns that answer "is it working?" first; the rest behind a switch (phones).
MAIN = ["Strategy", "What it is", "Verdict", "Trades", "Net ₹", "Avg per trade ₹", "Range low ₹", "Range high ₹",
        "Max drawdown ₹"]
more = st.toggle("More columns", value=False, key="score-more",
                 help="Area, days, win %, worst trade, spread paid and the backtest note")
money = {c: st.column_config.NumberColumn(c, format="₹%d") for c in table.columns if c.endswith("₹")}
st.dataframe(table if more else table[MAIN], hide_index=True, width="stretch", column_config={
    **money,
    "Range low ₹": st.column_config.NumberColumn("Range low ₹", format="₹%d",
                                                 help="The average per trade is above this 97.5% of the time"),
    "Range high ₹": st.column_config.NumberColumn("Range high ₹", format="₹%d",
                                                  help="The average per trade is below this 97.5% of the time"),
    "Win %": st.column_config.NumberColumn("Win %", format="%.1f"),
    "Spread paid ₹": st.column_config.NumberColumn("Spread paid ₹", format="₹%d",
                                                   help="Bid-ask spread a real order would have paid (fill_cost.py)"),
})
st.caption("Max drawdown: the biggest fall of the running P&L from its high. Worst trade: the single biggest loss. "
           "A selling strategy can look proven for weeks and give it all back in one gap day: watch these two, not "
           "only the net.")
strategies.show_glossary(list(table["Strategy"]))

st.subheader("By market context")
one = st.selectbox("Strategy", list(table["Strategy"]), key="context-strategy")
sc.show_context(picked[picked["Strategy"] == one], "context-field")

st.subheader("Running P&L")
choices = list(table["Strategy"])
chosen = st.multiselect("Strategies", choices, default=choices[:min(5, len(choices))], key="curve")
if chosen:
    curve = sc.equity(picked[picked["Strategy"].isin(chosen)], by="Strategy")
    fig = go.Figure()
    for col in curve.columns:
        fig.add_scatter(x=curve.index, y=curve[col], mode="lines", name=col)
    fig.add_hline(y=0, line_width=1, line_color="gray")
    fig.update_layout(height=380, margin=dict(l=10, r=10, t=10, b=10), yaxis_title="₹, net", hovermode="x unified",
                      legend=dict(orientation="h", y=-0.15))
    st.plotly_chart(fig, width="stretch")
