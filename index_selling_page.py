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
import ha_spread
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


@st.cache_data(ttl=3600, show_spinner=False)
def _pair_margin(sell_id: int, wing_id: int, qty: int, sell_price: float, wing_price: float) -> float | None:
    """Dhan's margin for a sell and its wing together, for open sells opened before it was kept at the entry."""
    return opt_sell.pair_margin(sell_id, wing_id, qty, sell_price, wing_price)


def hedge_money(p: dict) -> dict:
    """An open sell's money, both legs: the naked sell's broker margin, the hedge (wing) bought, the hedged pair's
    margin (what Dhan blocks for the two legs together, kept at the entry: opt_sell.pair_margin) and the most the
    pair can lose (the strikes' gap × qty less the net credit)."""
    h, qty = p.get("hedge"), p["qty"]
    if not h:
        return {"Sell margin ₹": p.get("margin"), "Hedge buy ₹": None, "Hedged margin ₹": None, "Margin saved ₹": None,
                "Max loss ₹": None}
    hedged = h.get("margin")
    if hedged is None and p.get("security_id") and h.get("security_id"):
        hedged = _pair_margin(int(p["security_id"]), int(h["security_id"]), qty, p["entry"], h["entry"])
    naked = p.get("margin")
    return {"Sell margin ₹": naked, "Hedge buy ₹": round(h["entry"] * qty),
            "Hedged margin ₹": round(hedged) if hedged else None,
            "Margin saved ₹": round(naked - hedged) if naked and hedged else None,
            "Max loss ₹": round(opt_sell.max_loss(abs(h["strike"] - p["strike"]), qty, p["entry"] - h["entry"]))}


def main() -> None:
    st.set_page_config(page_title="Auto Options selling", page_icon="📉", layout="wide")
    st.title("📉 Auto Options selling")
    import strategies

    strategies.show_glossary([c for c in strategies.GLOSSARY if c.startswith(("SELL ", "HEDGED "))])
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
        st.caption(f"**Hedged (from 23 Dec 2026):** beside each sell, the same side's option {opt_sell.HEDGE_STEPS} "
                   "strikes further out of the money is bought (a credit spread), at its price at the sell's entry, and "
                   "sold at the minute the sell is bought back. The pair's result is shown apart: net premium taken in, "
                   "net paid to close, both legs' charges. Its margin is what Dhan blocks for the two legs together (from 24 Dec "
                   "2026; its multi-leg calculator); its max loss, the most it can lose (the strikes' gap × qty less the "
                   "premium taken in). The naked sells above go on as before.")
        st.caption(f"**ATR spread (from 24 Dec 2026), for a ₹30–50k account:** on each OPT ATM HA entry of NIFTY or "
                   f"BANKNIFTY, the opposite option is sold at least {ha_spread.ATR_SHARE:g} × the index's daily ATR from "
                   f"the ATM (an 800-point range: 360 points out) and the one {ha_spread.PROTECT} strikes further out is "
                   "bought. No stop loss: the bought option caps the loss. Both legs closed at 3:15 PM. 1 lot, one pair "
                   "at a time per index.")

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

    hedged = history[history["System"].isin(opt_sell.SELL_OF)].copy()
    if pick != "All" and not hedged.empty:
        hedged = hedged[underlying_of(hedged).map(group_of) == pick]

    open_pnl = sum((p["entry"] - p["ltp"]) * p["qty"] for p in positions if p.get("ltp"))
    margins = sells["margin"].dropna() if "margin" in sells else pd.Series(dtype=float)
    hedged_margins = (hedged["margin"].where(hedged["margin"] > 0).dropna() if "margin" in hedged
                      else pd.Series(dtype=float))
    net = sells["net"].sum() if not sells.empty else 0.0
    m = st.columns(6)
    m[0].metric("Net P&L (closed)", f"₹{net:,.0f}", help=atp.spread_help(sells))
    m[1].metric("Open P&L", f"₹{open_pnl:,.0f}")
    m[2].metric("Trades closed", len(sells))
    m[3].metric("Win rate", f"{100 * (sells['net'] > 0).mean():.1f}%" if len(sells) else "—")
    hedged_now = sum((hedge_money(p)["Hedged margin ₹"] or 0) for p in positions if p.get("hedge"))
    m[4].metric("Margin blocked now", f"₹{sum(p.get('margin') or 0 for p in positions):,.0f}",
                f"hedged ₹{hedged_now:,.0f}" if hedged_now else None, delta_color="off",
                help="The broker's margin for the open sells, sold naked; below it, the same sells with their hedges "
                     "(Dhan's margin for each sell and its hedge together)")
    hedged_rom = (f"hedged {100 * hedged.loc[hedged_margins.index, 'net'].sum() / hedged_margins.mean():.1f}%"
                  f" ({len(hedged_margins)} trades)" if len(hedged_margins) else None)
    m[5].metric("Return on margin", f"{100 * sells.loc[margins.index, 'net'].sum() / margins.mean():.1f}%"
                if len(margins) else "—", hedged_rom, delta_color="off",
                help="Naked: net of the closed sells over the average broker margin one sell blocks (one position at a "
                     "time). Hedged: the hedged trades' net over their average hedged margin (Dhan's margin for the two legs together). "
                     "The hedged trades started on 23 Dec 2026, so compare them once there are as many.")

    if positions:
        st.markdown(f"**Open ({len(positions)})**")
        import row_details

        row_details.table(pd.DataFrame([{
            "Sold": atp.when(p["time"]), "Option": p["symbol"], "Strategy": strategy(p["system"], p.get("mirror_of"), live_buys),
            "Qty": p["qty"], "Sold at": p["entry"],
            "Required ₹": atp.required_money(p["entry"], p["qty"], p.get("charges")),
            "SL now": p.get("stop"), "LTP": p.get("ltp"),
            "P&L ₹": round((p["entry"] - p["ltp"]) * p["qty"]) if p.get("ltp") else None,
            **hedge_money(p),
            "Hedge": f"{p['hedge']['strike']:g} bought at {p['hedge']['entry']}" if p.get("hedge") else "—",
            "Why": p.get("why")} for p in positions]), "sell-open",
            details=[{**p, **hedge_money(p)} for p in positions], title=lambda r: r.get("symbol", "Sell"),
            width="stretch",
            column_config={c: st.column_config.NumberColumn(c, format="₹%d") for c in
                           ("Sell margin ₹", "Hedge buy ₹", "Hedged margin ₹", "Margin saved ₹", "Max loss ₹")}
            | {"Required ₹": st.column_config.NumberColumn(format="₹%.2f", help="Entry × Qty + Charges")})
        row_details.hint()
        st.caption("Sell margin: the broker's margin to sell the option on its own. Hedge buy: the premium paid for the "
                   f"wing ({opt_sell.HEDGE_STEPS} strikes further out). Hedged margin: what Dhan blocks for the sell and "
                   "the hedge together (span + exposure, less the hedge benefit). Margin saved: naked less hedged. "
                   "Max loss: the most the pair can lose (strikes' gap × qty less the net credit).")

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

    show_hedged(hedged, sells)
    show_atr_spread(history, account, pick)

    if not sells.empty:
        st.markdown(f"**Closed ({len(sells)})**")
        shown = sells.assign(Sold=sells["entry_time"].map(atp.when), Bought_back=sells["exit_time"].map(atp.when))
        shown["Required ₹"] = [atp.required_money(e, q, c) for e, q, c in
                               zip(shown["entry"], shown["qty"], shown["charges"])]
        # Each sell's hedged twin (id "<sell id>-H"): the wing's cost and the pair's margin beside the naked margin.
        if not hedged.empty:
            twin = hedged.assign(id=hedged["id"].str.removesuffix("-H")).set_index("id")
            shown["hedge_buy"] = shown["id"].map((twin["wing_entry"] * twin["qty"]).round()) if "wing_entry" in twin else None
            shown["hedged_margin"] = shown["id"].map(twin["margin"])
            shown["hedged_net"] = shown["id"].map(twin["net"])
            for col, src in (("hedge_strike", "wing_strike"), ("hedge_entry", "wing_entry"), ("hedge_exit", "wing_exit")):
                if src in twin:
                    shown[col] = shown["id"].map(twin[src])  # the pop-up's hedge lines
        cols = ["Bought_back", "symbol", "Strategy", "qty", "entry", "Required ₹", "exit", "reason", "net", "margin",
                "hedge_buy", "hedged_margin", "hedged_net", "Sold"]
        money = ("Net ₹", "Sell margin ₹", "Hedge buy ₹", "Hedged margin ₹", "Hedged net ₹")
        import row_details

        row_details.table(shown[[c for c in cols if c in shown]].rename(columns={
            "Bought_back": "Bought back", "symbol": "Option", "entry": "Sold at", "exit": "Bought back at",
            "net": "Net ₹", "margin": "Sell margin ₹", "hedge_buy": "Hedge buy ₹", "hedged_margin": "Hedged margin ₹",
            "hedged_net": "Hedged net ₹"}), "sell-closed", details=shown.to_dict("records"),
            title=lambda r: r.get("symbol", "Sell"), width="stretch",
            column_config={c: st.column_config.NumberColumn(c, format="₹%d") for c in money}
            | {"Required ₹": st.column_config.NumberColumn(format="₹%.2f", help="Entry × Qty + Charges")})
    elif not positions:
        st.info("No sells yet: they start with the next option buy of the Auto Options Buying page.")


def show_atr_spread(history: pd.DataFrame, account: dict, pick: str) -> None:
    """The ATR spreads (ha_spread.py): the open pairs, the totals and the closed pairs."""
    st.markdown(f"**ATR spread · sold {ha_spread.ATR_SHARE:g} × ATR out, protection {ha_spread.PROTECT} strikes "
                "further, no stop**")
    pairs = history[history["System"] == ha_spread.SYSTEM].copy()
    open_ = [p for p in account["positions"] if p.get("system") == ha_spread.SYSTEM]
    if pick != "All":
        pairs = pairs[underlying_of(pairs).map(group_of) == pick] if not pairs.empty else pairs
        open_ = [p for p in open_ if group_of(p.get("underlying", "")) == pick]
    import row_details

    if open_:
        row_details.table(pd.DataFrame([{
            "Opened": atp.when(p["time"]), "Pair (sold / bought)": p["symbol"], "Credit": p["entry"],
            "Required ₹": atp.required_money(p["entry"], p["qty"], p.get("charges")),
            "Now": p.get("ltp"), "P&L ₹": round((p["entry"] - p["ltp"]) * p["qty"]) if p.get("ltp") is not None else None,
            "Margin ₹": (p.get("hedge") or {}).get("margin"), "Max loss ₹": p.get("max_loss"), "ATR": p.get("atr")}
            for p in open_]), "atr-open", details=open_, title=lambda r: r.get("symbol", "Pair"), width="stretch",
            column_config={c: st.column_config.NumberColumn(c, format="₹%d") for c in ("P&L ₹", "Margin ₹", "Max loss ₹")}
            | {"Required ₹": st.column_config.NumberColumn(format="₹%.2f", help="Entry × Qty + Charges")})
    if pairs.empty:
        st.caption("No ATR spreads closed yet: they start with the next OPT ATM HA entry of NIFTY or BANKNIFTY.")
        return
    m = st.columns(5)
    m[0].metric("Net P&L", f"₹{pairs['net'].sum():,.0f}")
    m[1].metric("Pairs", len(pairs))
    m[2].metric("Won", f"{100 * (pairs['net'] > 0).mean():.0f}%")
    m[3].metric("Worst pair", f"₹{pairs['net'].min():,.0f}",
                f"cap ₹{pairs['max_loss'].max():,.0f}" if "max_loss" in pairs and pairs["max_loss"].notna().any() else None,
                delta_color="off", help="The worst closed pair, and below it the largest max loss a pair had")
    margin = pairs["margin"].dropna() if "margin" in pairs else pd.Series(dtype=float)
    m[4].metric("Avg margin", f"₹{margin.mean():,.0f}" if len(margin) else "—",
                help="What Dhan blocked for a pair (both legs together), at the entry")
    shown = pairs.assign(Opened=pairs["entry_time"].map(atp.when), Closed=pairs["exit_time"].map(atp.when)).iloc[::-1]
    shown["Required ₹"] = [atp.required_money(e, q, c) for e, q, c in
                           zip(shown["entry"], shown["qty"], shown["charges"])]
    cols = ["Closed", "symbol", "qty", "sold_entry", "wing_entry", "entry", "Required ₹", "sold_exit", "wing_exit",
            "exit", "net", "margin", "max_loss", "atr", "Opened"]
    row_details.table(shown[[c for c in cols if c in shown]].rename(columns={
        "symbol": "Pair (sold / bought)", "sold_entry": "Sold at", "wing_entry": "Protection bought at",
        "entry": "Net credit", "sold_exit": "Bought back at", "wing_exit": "Protection sold at", "exit": "Net to close",
        "net": "Net ₹", "margin": "Margin ₹", "max_loss": "Max loss ₹", "atr": "ATR"}), "atr-closed",
        details=shown.to_dict("records"), title=lambda r: r.get("symbol", "Pair"), width="stretch",
        column_config={c: st.column_config.NumberColumn(c, format="₹%d") for c in ("Net ₹", "Margin ₹", "Max loss ₹")}
        | {"Required ₹": st.column_config.NumberColumn(format="₹%.2f", help="Entry × Qty + Charges")})


def show_hedged(hedged: pd.DataFrame, sells: pd.DataFrame) -> None:
    """The hedged sells (opt_sell.HEDGED): each next to the same sell naked, then the trades."""
    st.markdown("**Hedged vs naked, the same sells**")
    if hedged.empty:
        st.caption("No hedged sells closed yet: they start with the next sell (from 23 Dec 2026).")
        return
    naked = sells.set_index("id") if not sells.empty else pd.DataFrame()
    rows = []
    for name, g in hedged.assign(Strategy=hedged["System"].map(opt_sell.SELL_OF)).groupby("Strategy"):
        same = naked.reindex(g["id"].str.removesuffix("-H")) if not naked.empty else pd.DataFrame()
        same = same.dropna(subset=["net"]) if not same.empty else same
        rows.append({"Strategy": name, "Sells": len(g),
                     "Naked: net ₹": round(same["net"].sum()) if len(same) else None,
                     "Naked: worst ₹": round(same["net"].min()) if len(same) else None,
                     "Naked: avg margin ₹": round(same["margin"].mean()) if len(same) and same["margin"].notna().any() else None,
                     "Hedged: net ₹": round(g["net"].sum()), "Hedged: worst ₹": round(g["net"].min()),
                     "Hedged: won %": round(100 * (g["net"] > 0).mean()),
                     "Hedged: avg margin ₹": round(g["margin"].mean()) if g["margin"].notna().any() else None,
                     "Hedged: avg max loss ₹": round(g["max_loss"].mean()) if "max_loss" in g and g["max_loss"].notna().any() else None})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption("Naked: the same sells without the hedge. Hedged costs the wing's premium on every trade and caps the "
               "loss on a big move. Hedged margin: what Dhan blocks for the two legs together; max loss: the most the pair "
               "can lose (strikes' gap less the credit).")
    shown = hedged.assign(Sold=hedged["entry_time"].map(atp.when), Closed=hedged["exit_time"].map(atp.when),
                          Strategy=hedged["System"].map(opt_sell.SELL_OF))
    shown["Required ₹"] = [atp.required_money(e, q, c) for e, q, c in
                           zip(shown["entry"], shown["qty"], shown["charges"])]
    cols = ["Closed", "symbol", "Strategy", "qty", "sold_entry", "wing_entry", "entry", "Required ₹", "sold_exit",
            "wing_exit", "exit", "reason", "net", "margin", "max_loss", "Sold"]
    with st.expander(f"Hedged trades ({len(hedged)})"):
        import row_details

        newest = shown.iloc[::-1]
        row_details.table(newest[[c for c in cols if c in newest]].rename(columns={
            "symbol": "Sold / hedge strike", "sold_entry": "Sold at", "wing_entry": "Hedge bought at",
            "entry": "Net credit", "sold_exit": "Bought back at", "wing_exit": "Hedge sold at", "exit": "Net to close",
            "net": "Net ₹", "margin": "Hedged margin ₹", "max_loss": "Max loss ₹"}), "sell-hedged",
            details=newest.to_dict("records"), title=lambda r: r.get("symbol", "Hedged trade"), width="stretch",
            column_config={"Required ₹": st.column_config.NumberColumn(format="₹%.2f",
                                                                       help="Entry × Qty + Charges")})


if __name__ == "__main__":
    main()
