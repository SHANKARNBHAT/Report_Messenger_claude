"""Futures strategy builder: estimate Dhan margin for a future plus a bought option hedge."""

from __future__ import annotations

import csv
from datetime import datetime

import numpy as np
import plotly.graph_objects as go
import requests
import streamlit as st

import dhan_data as dd
from desk import futures
from desk import instruments
from desk import market
from desk.helpers import rs


def payoff_at_expiry(spot, future_price: float, future_qty: int, future_side: str,
                     option: dict | None = None, option_price: float = 0.0,
                     option_qty: int = 0, option_kind: str = "CE") -> np.ndarray:
    """P&L at expiry for the futures position and its bought option hedge."""
    spots = np.asarray(spot, dtype=float)
    future_sign = 1 if future_side == "BUY" else -1
    pnl = future_sign * (spots - future_price) * future_qty
    if option is not None:
        strike = float(option["strike"])
        intrinsic = np.maximum(spots - strike, 0) if option_kind == "CE" else np.maximum(strike - spots, 0)
        pnl += option_qty * (intrinsic - option_price)
    return pnl


def breakevens(xs: np.ndarray, pnl: np.ndarray) -> list[float]:
    """The prices where P&L crosses zero."""
    found = []
    for i in range(len(xs) - 1):
        y0, y1 = pnl[i], pnl[i + 1]
        if y0 == 0:
            found.append(float(xs[i]))
        elif y0 * y1 < 0:
            found.append(float(xs[i] - y0 * (xs[i + 1] - xs[i]) / (y1 - y0)))
    if pnl[-1] == 0:
        found.append(float(xs[-1]))
    return sorted(set(round(value, 2) for value in found))


def payoff_chart(xs: np.ndarray, pnl: np.ndarray, spot: float, breaks: list[float]) -> go.Figure:
    """A blue P&L curve, green profit and red loss areas, plus current and breakeven prices."""
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=xs, y=np.where(pnl >= 0, pnl, 0), fill="tozeroy", mode="none",
                             fillcolor="rgba(26,127,55,0.15)", hoverinfo="skip", showlegend=False))
    fig.add_trace(go.Scatter(x=xs, y=np.where(pnl < 0, pnl, 0), fill="tozeroy", mode="none",
                             fillcolor="rgba(207,34,46,0.13)", hoverinfo="skip", showlegend=False))
    fig.add_trace(go.Scatter(x=xs, y=pnl, name="P&L at expiry", line=dict(color="#2a78d6", width=2.5),
                             hovertemplate="Price %{x:,.0f}<br>P&L ₹%{y:,.0f}<extra>At expiry</extra>"))
    fig.add_vline(x=spot, line=dict(color="#7f8c8d", width=1), annotation_text=f"Now {spot:,.0f}",
                  annotation_position="top")
    for value in breaks:
        fig.add_vline(x=value, line=dict(color="#9b59d0", width=1, dash="dash"),
                      annotation_text=f"BE {value:,.0f}", annotation_position="bottom")
    fig.add_hline(y=0, line=dict(color="#555", width=1))
    fig.update_layout(height=420, margin=dict(l=10, r=10, t=30, b=10), hovermode="x unified",
                      legend=dict(orientation="h", y=1.08), xaxis_title="Underlying price at expiry",
                      yaxis_title="P&L ₹")
    return fig


st.title("Futures strategy builder")
st.caption("Estimate the Dhan margin for a bought or sold futures contract with a bought option hedge.")

if st.button("↻ Refresh prices", key="futures-builder-refresh"):
    market.future_price.clear()
    market.chain.clear()
    st.rerun()

names = instruments.names()
name = st.selectbox("Underlying", names, key="futures-builder-name")
try:
    contracts = futures.for_underlying(name)
except (requests.RequestException, ValueError, csv.Error) as exc:
    st.error(f"Could not load the futures contracts: {exc}")
    st.stop()
if not contracts:
    st.error(f"No future contract is available for {name}.")
    st.stop()

future = st.selectbox(
    "Futures expiry",
    contracts,
    format_func=lambda c: f"{c['expiry']:%d %b %Y} · lot {c['lot']}",
    key="futures-builder-expiry",
)
side = st.segmented_control("Futures side", ["BUY", "SELL"], default="BUY",
                            key="futures-builder-side") or "BUY"
lots = st.number_input("Futures lots", min_value=1, max_value=100, value=1, step=1,
                       key="futures-builder-lots")

try:
    default_future_price = market.future_price(future["security_id"], future["instrument"])
except dd.DhanError as exc:
    default_future_price = None
    st.warning(f"Could not read the futures LTP: {exc}. Enter its price below.")
future_price = st.number_input(
    "Futures price",
    min_value=0.0,
    value=float(default_future_price or 0),
    step=0.05,
    format="%.2f",
    key=f"futures-builder-price-{future['security_id']}",
)

hedge = st.toggle("Buy option hedge", value=True, key="futures-builder-hedge")
option = None
option_price = 0.0
option_lots = 1
current_spot = future_price
if hedge:
    try:
        expiries = market.expiries(name)
        spot, rows = market.chain(name, expiries[0])
    except (dd.DhanError, IndexError) as exc:
        st.error(f"Could not load the option hedge: {exc}")
        st.stop()
    current_spot = spot
    option_expiry = st.selectbox(
        "Option expiry",
        expiries[:8],
        format_func=lambda e: f"{datetime.fromisoformat(e):%d %b %Y}",
        key="futures-builder-option-expiry",
    )
    if option_expiry != expiries[0]:
        try:
            spot, rows = market.chain(name, option_expiry)
        except dd.DhanError as exc:
            st.error(f"Could not load the option chain: {exc}")
            st.stop()
    current_spot = spot
    default_kind = "PE" if side == "SELL" else "CE"
    option_kind = st.segmented_control("Option type", ["CE", "PE"], default=default_kind,
                                       key=f"futures-builder-option-kind-{side}") or default_kind
    strike_rows = {r["strike"]: r for r in rows if r.get(f"{option_kind.lower()}_id")}
    if not strike_rows:
        st.error(f"No {option_kind} contracts are available.")
        st.stop()
    atm = min(strike_rows, key=lambda s: abs(s - spot))
    strike = st.selectbox("Option strike", sorted(strike_rows), index=sorted(strike_rows).index(atm),
                          key="futures-builder-option-strike")
    option_lots = st.number_input("Option lots", min_value=1, max_value=100, value=1, step=1,
                                  key="futures-builder-option-lots")
    option = strike_rows[strike]
    option_price = st.number_input(
        "Option price",
        min_value=0.0,
        value=float(option.get(f"{option_kind.lower()}_ltp") or 0),
        step=0.05,
        format="%.2f",
        key=f"futures-builder-option-price-{option[f'{option_kind.lower()}_id']}",
    )

if st.button("Estimate margin", type="primary", key="futures-builder-estimate"):
    if future_price <= 0:
        st.error("Enter a valid futures price.")
        st.stop()
    u = instruments.underlying(name)
    legs = [{"security_id": future["security_id"], "side": side, "qty": int(lots) * future["lot"],
             "price": future_price}]
    option_premium = 0.0
    if option is not None:
        if option_price <= 0:
            st.error("Enter a valid option price.")
            st.stop()
        option_premium = option_price * int(option_lots) * u["lot"]
        legs.append({"security_id": option[f"{option_kind.lower()}_id"], "side": "BUY",
                     "qty": int(option_lots) * u["lot"], "price": option_price})
    result = market.margin(legs)
    if result is None:
        st.error("No margin data was returned.")
    elif "error" in result:
        st.error(result["error"])
    else:
        m = st.columns(5)
        m[0].metric("Margin needed", rs(result["total"]))
        m[1].metric("SPAN", rs(result["span"]))
        m[2].metric("Exposure", rs(result["exposure"]))
        m[3].metric("Hedge benefit", rs(result["hedge_benefit"]))
        m[4].metric("Option premium", rs(option_premium))
        if option_premium:
            st.caption(f"Cash required: {rs(result['total'] + option_premium)} (margin + option premium)")
        else:
            st.caption(f"Cash required: {rs(result['total'])} (margin)")

        future_qty = int(lots) * future["lot"]
        option_qty = int(option_lots) * u["lot"] if option is not None else 0
        strike = float(option["strike"]) if option is not None else future_price
        span = max(abs(future_price - strike), future_price * 0.10, 100.0)
        xs = np.linspace(max(future_price - span, 0.01), future_price + span, 801)
        pnl = payoff_at_expiry(xs, future_price, future_qty, side, option, option_price,
                               option_qty, option_kind if option is not None else "CE")
        breaks = breakevens(xs, pnl)
        st.markdown("### Profit / loss at expiry")
        st.metric("Breakeven price" + ("s" if len(breaks) > 1 else ""),
                  " / ".join(f"{value:,.0f}" for value in breaks) or "None")
        st.plotly_chart(payoff_chart(xs, pnl, current_spot, breaks), width="stretch")
        st.caption("Green: profit · Red: loss · Purple dashed: breakeven price. "
                   "The futures P&L is linear; the bought option is valued at its expiry intrinsic value.")
