"""
Auto Options selling page: the paper option SELLS of opt_sell.py, made by the Auto trader runs
beside each option buy of the Auto Options Buying page (OPT ATM HA, OPT RSI, OPT RSI X): same signal and view,
the opposite option sold naked (bullish -> sell the PE, bearish -> sell the CE), intraday, with Dhan's margin.
Shows the totals, return on margin, buying vs selling on the same signals, the open sells and the closed ones.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

import auto_trader_page as atp
import opt_sell

SELL_NAMES = {"SELL ATM HA": "OPT ATM HA", "SELL RSI": "OPT RSI", "SELL RSI X": "OPT RSI X"}
GROUPS = ["All", "NIFTY", "BANKNIFTY", "Stocks"]
LIVE_NAME = atp.LIVE_LABELS["OPT ATM HA"]  # the sells beside BANKNIFTY's live OTM buys (opt_atm.LIVE), from 22 Dec 2026


def strategy(system: str, mirror_of, live_buys: set) -> str:
    """The buying strategy a sell mirrors; "OPT OTM HA live" when its buy was a live one."""
    return LIVE_NAME if mirror_of in live_buys else SELL_NAMES.get(system)


def group_of(underlying: str) -> str:
    return underlying if underlying in ("NIFTY", "BANKNIFTY") else "Stocks"


def underlying_of(frame: pd.DataFrame) -> pd.Series:
    """The trade's underlying (older OPT ATM HA trades don't record it: the symbol's first word)."""
    named = frame["underlying"] if "underlying" in frame else pd.Series(index=frame.index, dtype="object")
    return named.fillna(frame["symbol"].astype(str).str.split().str[0])


def main() -> None:
    st.set_page_config(page_title="Auto Options selling", page_icon="📉", layout="wide")
    st.title("📉 Auto Options selling")
    account, error = atp.load_account()
    top = st.columns([1, 5])
    if top[0].button("↻ Reload", width="stretch", key="sell-reload"):
        atp.load_account.clear()
        atp.listing.clear()
        st.rerun()
    top[1].caption(f"[Runs on GitHub]({atp.RUNS_URL}) · made by the same Auto trader runs as the buying page. "
                   f"Last run {atp.when((account or {}).get('updated'))}.")
    atp.live((account or {}).get("updated"))
    if account is None:
        st.info(error)
        return
    with st.expander("📖 The rules"):
        st.caption("**Paper option selling, same signals as the buying page.** Whenever OPT ATM HA, OPT RSI or OPT RSI X "
                   "buys an option, the opposite one is SOLD (naked, the same quantity and expiry): a bullish signal "
                   "(the buyer's CE) sells the PE, a bearish one (the buyer's PE) sells the CE, at the strikes-out setting "
                   "of the buying page (BANKNIFTY 2 out: ATM 63200 → the PE 63000 sold). Sold at the option's price at the "
                   "buyer's entry. SL: the sold option's 15-minute Heikin Ashi high, trailed down to each completed "
                   "candle's HA high; bought back at the SL or at 3:15 PM the same day (none carried overnight). "
                   "Margin: the broker's margin calculator at the entry.")

    history = atp.load_trades("trades")
    sells = history[history["System"].isin(SELL_NAMES)].copy()
    buys = history[history["System"].isin(SELL_NAMES.values())].copy()
    positions = [p for p in account["positions"] if p.get("system") in opt_sell.BUY_OF]
    live_buys = {p["id"] for p in account["positions"] if p.get("live") == True}  # noqa: E712
    if "live" in buys:
        live_buys |= set(buys.loc[buys["live"] == True, "id"])  # noqa: E712 (NaN-safe)
    if not sells.empty:
        sells["Strategy"] = [strategy(s, m, live_buys) for s, m in
                             zip(sells["System"], sells["mirror_of"] if "mirror_of" in sells else [None] * len(sells))]
    pick = st.segmented_control("Underlying", GROUPS, default="All", key="sell-group") or "All"
    if pick != "All":
        sells = sells[underlying_of(sells).map(group_of) == pick] if not sells.empty else sells
        positions = [p for p in positions if group_of(p.get("underlying", "")) == pick]

    open_pnl = sum((p["entry"] - p["ltp"]) * p["qty"] for p in positions if p.get("ltp"))
    margins = sells["margin"].dropna() if "margin" in sells else pd.Series(dtype=float)
    net = sells["net"].sum() if not sells.empty else 0.0
    m = st.columns(6)
    m[0].metric("Net P&L (closed)", f"₹{net:,.0f}")
    m[1].metric("Open P&L", f"₹{open_pnl:,.0f}")
    m[2].metric("Trades closed", len(sells))
    m[3].metric("Win rate", f"{100 * (sells['net'] > 0).mean():.1f}%" if len(sells) else "—")
    m[4].metric("Margin blocked now", f"₹{sum(p.get('margin') or 0 for p in positions):,.0f}",
                help="The broker's margin for the open sells")
    m[5].metric("Return on margin", f"{100 * sells.loc[margins.index, 'net'].sum() / margins.mean():.1f}%"
                if len(margins) else "—",
                help="Net of the closed sells over the average margin one sell blocks (one position at a time)")

    if positions:
        st.markdown(f"**Open ({len(positions)})**")
        st.dataframe(pd.DataFrame([{
            "Sold": atp.when(p["time"]), "Option": p["symbol"], "Strategy": strategy(p["system"], p.get("mirror_of"), live_buys),
            "Qty": p["qty"], "Sold at": p["entry"], "SL now": p.get("stop"), "LTP": p.get("ltp"),
            "P&L ₹": round((p["entry"] - p["ltp"]) * p["qty"]) if p.get("ltp") else None,
            "Margin ₹": p.get("margin"), "Why": p.get("why")} for p in positions]),
            hide_index=True, width="stretch")

    # Buying vs selling, on the same signals: each sell next to the buy it was made beside.
    if not sells.empty and "mirror_of" in sells:
        st.markdown("**Buying vs selling the same signals**")
        paired = sells.merge(buys[["id", "net", "symbol"]].rename(columns={"id": "mirror_of", "net": "buy_net",
                                                                         "symbol": "Bought"}), on="mirror_of", how="left")
        rows = []
        for name, g in paired.groupby("Strategy"):
            both = g.dropna(subset=["buy_net"])
            rows.append({"Strategy": name, "Signals": len(g),
                         "Buy: won %": round(100 * (both["buy_net"] > 0).mean()) if len(both) else None,
                         "Buy: net ₹": round(both["buy_net"].sum()) if len(both) else None,
                         "Sell: won %": round(100 * (g["net"] > 0).mean()),
                         "Sell: net ₹": round(g["net"].sum()),
                         "Sell: avg margin ₹": round(g["margin"].mean()) if g["margin"].notna().any() else None})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        st.caption("Each sell beside the buy it was made with (same signal, the opposite option). Buy net: those buys "
                   "only; the buy may still be open (then not counted).")

    if not sells.empty:
        st.markdown(f"**Closed ({len(sells)})**")
        shown = sells.assign(Sold=sells["entry_time"].map(atp.when), Bought_back=sells["exit_time"].map(atp.when))
        cols = ["Bought_back", "symbol", "Strategy", "qty", "entry", "exit", "reason", "net", "margin", "Sold"]
        st.dataframe(shown[[c for c in cols if c in shown]].rename(columns={
            "Bought_back": "Bought back", "symbol": "Option", "entry": "Sold at", "exit": "Bought back at",
            "net": "Net ₹", "margin": "Margin ₹"}), hide_index=True, width="stretch")
    elif not positions:
        st.info("No sells yet: they start with the next option buy of the Auto Options Buying page.")


if __name__ == "__main__":
    main()
