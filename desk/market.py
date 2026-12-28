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


# The last answers Dhan gave, kept while the app runs: shown (with stale() saying so) when Dhan is down.
_good: dict[tuple, tuple[float, object]] = {}
_stale: dict[tuple, str] = {}


def _kept(key: tuple, fetch):
    try:
        got = fetch()
    except dd.DhanError as exc:
        if key not in _good:
            raise
        _stale[key] = str(exc)
        return _good[key][1]
    _good[key] = (time.time(), got)
    _stale.pop(key, None)
    return got


def stale(*key) -> str | None:
    """When the last expiries(name) / chain(name, expiry) call fell back on an earlier answer: a note saying from
    when, and why."""
    if key not in _stale:
        return None
    return f"Dhan is not answering, so this is its answer of {time.strftime('%d %b %H:%M', time.localtime(_good[key][0]))}: {_stale[key]}"


@st.cache_data(ttl=3600, show_spinner=False)
def _expiries(name: str) -> list[str]:
    _pace()
    return dd.expiries(instruments.underlying(name))


@st.cache_data(ttl=20, show_spinner=False)
def _chain(name: str, expiry: str) -> tuple[float, list[dict]]:
    _pace()
    return dd.option_chain(expiry, instruments.underlying(name))


def expiries(name: str) -> list[str]:
    return _kept((name,), lambda: _expiries(name))


def chain(name: str, expiry: str) -> tuple[float, list[dict]]:
    """(spot, rows by strike with ce_* / pe_* ltp, bid, ask, iv, delta, theta, gamma, vega, oi, id)."""
    return _kept((name, expiry), lambda: _chain(name, expiry))


chain.clear = _chain.clear
expiries.clear = _expiries.clear


def margin(legs: list[dict]) -> dict | None:
    """Dhan's margin for all the legs together: {"total", "span", "exposure"} in rupees, or None (with the reason in
    "error"). Legs need "security_id", "side", "qty", "price"."""
    legs = [leg for leg in legs if leg.get("security_id")]
    if not legs:
        return None
    try:
        got = dd.margin_multi(legs)
    except dd.DhanError as exc:
        return {"error": str(exc)}
    return {"total": float(got.get("totalMargin") or 0), "span": float(got.get("spanMargin") or 0),
            "exposure": float(got.get("exposure") or 0),
            "hedge_benefit": float(got.get("hedgeBenefit") or 0)}


@st.cache_data(ttl=60, show_spinner=False)
def margin_cached(key: tuple) -> dict | None:
    """margin() cached on the legs: key = tuple of (security_id, side, qty, price) per leg."""
    return margin([{"security_id": s, "side": side, "qty": q, "price": p} for s, side, q, p in key])


@st.cache_data(ttl=5, show_spinner=False)
def future_price(security_id: int, instrument: str) -> float | None:
    """The live futures LTP from Dhan, for the margin calculator's price."""
    data = dd.post("/marketfeed/quote", {"NSE_FNO": [security_id]})
    got = data.get("data") or {}
    quote = (got.get("NSE_FNO") or {}).get(str(security_id)) or {}
    if quote.get("last_price") is not None:
        return float(quote["last_price"])
    bars = dd.candles(security_id, minutes=1, days=2, instrument=instrument)
    return float(bars[-1][4]) if bars else None
