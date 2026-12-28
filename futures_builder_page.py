"""Futures strategy builder: estimate Dhan margin for a future plus a bought option hedge."""

from __future__ import annotations

import csv
from datetime import datetime

import requests
import streamlit as st

import dhan_data as dd
from desk import futures
from desk import instruments
from desk import market
from desk.helpers import rs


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
if hedge:
    try:
        expiries = market.expiries(name)
        spot, rows = market.chain(name, expiries[0])
    except (dd.DhanError, IndexError) as exc:
        st.error(f"Could not load the option hedge: {exc}")
        st.stop()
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
    option_kind = st.segmented_control("Option type", ["CE", "PE"], default="CE",
                                       key="futures-builder-option-kind") or "CE"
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
