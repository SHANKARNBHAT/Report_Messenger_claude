"""Live data from Dhan: expiries, the option chain and the margin of a whole position (hedge benefit included).

Dhan allows one option chain / expiry list request every 3 seconds: _pace() waits when needed, and the results are
cached (expiries for an hour, the chain for 20 seconds)."""

from __future__ import annotations

import threading
import time

import streamlit as st

import dhan_data as dd
from desk import instruments

CHAIN_GAP = 3.1
_lock = threading.Lock()
_last = [0.0]


def _pace() -> None:
    with _lock:
        wait = _last[0] + CHAIN_GAP - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.monotonic()


@st.cache_data(ttl=3600, show_spinner=False)
def expiries(name: str) -> list[str]:
    _pace()
    return dd.expiries(instruments.underlying(name))


@st.cache_data(ttl=20, show_spinner=False)
def chain(name: str, expiry: str) -> tuple[float, list[dict]]:
    """(spot, rows by strike with ce_* / pe_* ltp, bid, ask, iv, delta, theta, gamma, vega, oi, id)."""
    _pace()
    return dd.option_chain(expiry, instruments.underlying(name))


def margin(legs: list[dict]) -> dict | None:
    """Dhan's margin for all the legs together: {"total", "span", "exposure"} in rupees, or None (with the reason in
    "error"). Legs need "security_id", "side", "qty", "price"."""
    scrips = [{"exchangeSegment": "NSE_FNO", "transactionType": leg["side"], "quantity": int(leg["qty"]),
               "productType": "MARGIN", "securityId": str(leg["security_id"]), "price": float(leg["price"]),
               "triggerPrice": 0} for leg in legs if leg.get("security_id")]
    if not scrips:
        return None
    try:
        got = dd.post("/margincalculator/multi", {"dhanClientId": dd.secret("DHAN_CLIENT_ID"),
                                                  "includePosition": "false", "includeOrder": "false",
                                                  "scripList": scrips[:10]})
    except dd.DhanError as exc:
        return {"error": str(exc)}
    got = got.get("data", got) if isinstance(got, dict) else {}
    return {"total": float(got.get("totalMargin") or 0), "span": float(got.get("spanMargin") or 0),
            "exposure": float(got.get("exposure") or 0)}


@st.cache_data(ttl=60, show_spinner=False)
def margin_cached(key: tuple) -> dict | None:
    """margin() cached on the legs: key = tuple of (security_id, side, qty, price) per leg."""
    return margin([{"security_id": s, "side": side, "qty": q, "price": p} for s, side, q, p in key])
