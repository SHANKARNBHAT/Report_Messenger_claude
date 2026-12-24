"""Paper positions: live P&L, Greeks and margin of the open ones, close them at the market, and the closed record."""

from __future__ import annotations

import time
from datetime import date, datetime

import pandas as pd
import streamlit as st

import dhan_data as dd
from desk import market
from desk import pricing
from desk import store
from desk.helpers import live_price, rs

st.title("Paper positions")
st.caption(f"Saved on {store.where()}. \"Now\" is what closing would get: a sold leg bought back at the ask, a "
           "bought leg sold at the bid.")
if st.button("↻ Refresh prices"):
    market.chain.clear()
try:
    positions, version = store.load()
except Exception as exc:  # network / GitHub trouble
    st.error(f"Couldn't load the positions: {exc}")
    st.stop()
if not positions:
    st.info("No paper positions yet: build one on the Strategy builder and save it.")
    st.stop()

now = datetime.now(dd.IST)
today = now.date().isoformat()


def exit_price(leg: dict, row: dict | None) -> float | None:
    """The price to close the leg now: buy back a sold leg at the ask, sell a bought one at the bid."""
    if row is None:
        return None
    return live_price(row, leg["kind"], "BUY" if leg["side"] == "SELL" else "SELL")


def value(p: dict) -> dict:
    """Live state of an open position: spot, exit price per leg, P&L, Greeks, days left."""
    out = {"spot": None, "prices": [], "pnl": None, "greeks": None, "days": None, "error": None}
    if p["expiry"] < today:
        out["error"] = "expired: close it at the final price"
        return out
    try:
        spot, rows = market.chain(p["underlying"], p["expiry"])
    except dd.DhanError as exc:
        out["error"] = str(exc)
        return out
    by_strike = {r["strike"]: r for r in rows}
    prices = [exit_price(leg, by_strike.get(leg["strike"])) for leg in p["legs"]]
    t = pricing.years_left(p["expiry"], now)
    out.update(spot=spot, prices=prices, days=t * pricing.YEAR_DAYS)
    if all(x is not None for x in prices):
        out["pnl"] = sum(pricing.sign(l) * l["qty"] * (x - l["price"]) for l, x in zip(p["legs"], prices))
        live_legs = [{**l, "iv": float(by_strike[l["strike"]].get(f"{l['kind'].lower()}_iv") or l["iv"])}
                     for l in p["legs"]]
        out["greeks"] = pricing.position_greeks(live_legs, spot, t)
    return out


def close(p: dict, prices: list[float], reason: str) -> None:
    fresh, ver = store.load()  # the latest copy, in case it changed since this page loaded
    for q in fresh:
        if q["id"] == p["id"] and q["status"] == "open":
            pnl = sum(pricing.sign(l) * l["qty"] * (x - l["price"]) for l, x in zip(q["legs"], prices))
            q.update(status="closed", closed=int(time.time() * 1000), exit_prices=prices, pnl=round(pnl, 2),
                     reason=reason)
    error = store.save(fresh, ver, f"Paper: close {p['name']}")
    if error:
        st.error(error)
    else:
        st.rerun()


open_ = [p for p in positions if p["status"] == "open"]
closed = [p for p in positions if p["status"] == "closed"]
states = {p["id"]: value(p) for p in open_}

if open_:
    total = sum(s["pnl"] or 0 for s in states.values())
    m = st.columns(4)
    m[0].metric("Open positions", len(open_))
    m[1].metric("P&L now (not booked)", rs(total, True))
    m[2].metric("Margin blocked", rs(sum(p.get("margin") or 0 for p in open_)))
    m[3].metric("Theta", rs(sum((s["greeks"] or {}).get("theta", 0) for s in states.values()), True) + "/day")

for p in open_:
    s = states[p["id"]]
    with st.container(border=True):
        head = st.columns([3, 1, 1, 1, 1], vertical_alignment="center")
        head[0].markdown(f"**{p['name']}**  \n{p['underlying']} · expiry {datetime.fromisoformat(p['expiry']):%d %b} · "
                         f"opened {datetime.fromtimestamp(p['opened'] / 1000, dd.IST):%d %b %H:%M} at {p['spot']:,.0f}"
                         + (f"  \n_{p['note']}_" if p.get("note") else ""))
        if s["error"]:
            head[1].warning(s["error"])
        else:
            pnl = s["pnl"]
            head[1].metric("P&L now", rs(pnl, True) if pnl is not None else "–",
                           f"{pnl / p['margin']:+.1%} of margin" if pnl is not None and p.get("margin") else None)
            head[2].metric("Spot", f"{s['spot']:,.0f}", f"{s['spot'] - p['spot']:+,.0f}")
            head[3].metric("Days left", f"{s['days']:.1f}")
            head[4].metric("Theta/day", rs((s["greeks"] or {}).get("theta"), True) if s["greeks"] else "–")
        legs = pd.DataFrame([{"Leg": f"{l['side']} {l['lots']}× {l['strike']:g} {l['kind']}", "Entry": l["price"],
                              "Now": x, "P&L ₹": (pricing.sign(l) * l["qty"] * (x - l["price"])) if x is not None else None}
                             for l, x in zip(p["legs"], s["prices"] or [None] * len(p["legs"]))])
        st.dataframe(legs, hide_index=True, width="stretch",
                     column_config={"P&L ₹": st.column_config.NumberColumn(format="%+.0f")})
        info = (f"Entered for {rs(abs(p['credit']))} {'credit' if p['credit'] >= 0 else 'debit'} · max profit "
                f"{rs(p['max_profit'])} · max loss {rs(p['max_loss'])} · margin {rs(p.get('margin'))} · breakevens "
                + " / ".join(f"{b:,.0f}" for b in p.get("breakevens") or []))
        st.caption(info)
        act = st.columns([1, 1, 4])
        if s["prices"] and all(x is not None for x in s["prices"]):
            if act[0].button("Close at market", key=f"desk-close-{p['id']}"):
                close(p, s["prices"], "closed at market")
        elif p["expiry"] < today:
            final = act[0].number_input("Final price of " + p["underlying"], 0.0, value=float(p["spot"]),
                                        key=f"desk-final-{p['id']}")
            if act[1].button("Close at expiry", key=f"desk-exp-{p['id']}"):
                prices = [max(final - l["strike"], 0) if l["kind"] == "CE" else max(l["strike"] - final, 0)
                          for l in p["legs"]]
                close(p, prices, f"expired at {final:,.0f}")
        if act[2].button("Delete (no record)", key=f"desk-del-{p['id']}"):
            fresh, ver = store.load()
            error = store.save([q for q in fresh if q["id"] != p["id"]], ver, f"Paper: delete {p['name']}")
            st.error(error) if error else st.rerun()

if closed:
    st.markdown(f"### Closed ({len(closed)})")
    won = sum((p.get("pnl") or 0) > 0 for p in closed)
    m = st.columns(3)
    m[0].metric("Total P&L", rs(sum(p.get("pnl") or 0 for p in closed), True))
    m[1].metric("Won", f"{won}/{len(closed)}")
    margins = [p["margin"] for p in closed if p.get("margin")]
    if margins:
        m[2].metric("Return on average margin", f"{sum(p.get('pnl') or 0 for p in closed) / (sum(margins) / len(margins)):+.1%}")
    st.dataframe(pd.DataFrame([{
        "Closed": datetime.fromtimestamp(p["closed"] / 1000, dd.IST).strftime("%d %b %H:%M"), "Name": p["name"],
        "Credit ₹": p["credit"], "P&L ₹": p.get("pnl"), "Margin ₹": p.get("margin"),
        "Return on margin": (p.get("pnl") or 0) / p["margin"] if p.get("margin") else None,
        "How": p.get("reason")} for p in closed]), hide_index=True, width="stretch",
        column_config={"Credit ₹": st.column_config.NumberColumn(format="%.0f"),
                       "P&L ₹": st.column_config.NumberColumn(format="%+.0f"),
                       "Margin ₹": st.column_config.NumberColumn(format="%.0f"),
                       "Return on margin": st.column_config.NumberColumn(format="percent")})
