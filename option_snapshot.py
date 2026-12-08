"""
The Option chain page outside market hours: whether NSE is trading now (market_open), and the last option chain
seen in market hours per index / stock (save / load), kept in option-chain/<SYMBOL>.json on the auto-trader-data
branch, so the page shows it without asking Dhan before 9:15, after 15:30, at weekends and on holidays.
"""

from __future__ import annotations

import base64
import json
from datetime import datetime, time

import requests
import streamlit as st

import dhan_data as dd

OPEN, CLOSE = time(9, 15), time(15, 30)
SAVE_EVERY = 15 * 60   # seconds between saves of one index / stock's chain in market hours
LAST_CALL = time(15, 25)  # a save after this too, so the day's last chain is kept


@st.cache_data(ttl=600, show_spinner=False)
def _traded_today(day: str) -> bool:
    """Whether NIFTY has 5-minute bars from `day` on Yahoo (not Dhan): False on an NSE holiday."""
    import futures_simulator as fs

    try:
        bars = fs.fetch_bars((("^NSEI", "1d"),)).get(("^NSEI", "1d"))
    except Exception:
        return True  # can't tell: count it as a trading day
    if not isinstance(bars, list) or not bars:
        return True
    return datetime.fromtimestamp(bars[-1][0], dd.IST).date().isoformat() == day


def market_open(now: datetime | None = None) -> bool:
    now = now or datetime.now(dd.IST)
    if now.weekday() >= 5 or not OPEN <= now.time() < CLOSE:
        return False
    return _traded_today(now.date().isoformat())


def _url(symbol: str) -> str:
    return f"https://api.github.com/repos/{dd.SHARED_REPO}/contents/option-chain/{symbol}.json"


def _read(symbol: str) -> tuple[dict | None, str | None]:
    reply = requests.get(_url(symbol), params={"ref": dd.SHARED_BRANCH}, headers=dd._github_headers(), timeout=15)
    if reply.status_code == 404:
        return None, None
    reply.raise_for_status()
    meta = reply.json()
    return json.loads(base64.b64decode(meta.get("content") or "") or b"null"), meta.get("sha")


@st.cache_data(ttl=600, show_spinner=False)
def load(symbol: str) -> dict | None:
    """The last chain saved for `symbol`: {expiry, expiries, price, rows, at (ISO time)}, or None."""
    try:
        return _read(symbol)[0]
    except (requests.RequestException, ValueError):
        return None


@st.cache_resource
def _saved_at() -> dict[str, datetime]:
    return {}


def save(symbol: str, expiry: str, expiries: list[str], price: float, rows: list[dict]) -> None:
    """Keep the chain for outside market hours: every SAVE_EVERY seconds per stock, and once after LAST_CALL.
    Quietly does nothing without GITHUB_TOKEN or if GitHub fails (the page goes on)."""
    now = datetime.now(dd.IST)
    last = _saved_at().get(symbol)
    due = (last is None or (now - last).total_seconds() >= SAVE_EVERY
           or (now.time() >= LAST_CALL and last.time() < LAST_CALL))
    if not due or not dd.secret("GITHUB_TOKEN"):
        return
    _saved_at()[symbol] = now  # also on failure: not retried on every 15 s refresh
    data = {"expiry": expiry, "expiries": expiries, "price": price, "rows": rows, "at": now.isoformat()}
    try:
        _, sha = _read(symbol)
        body = {"message": f"Option chain {symbol} {now:%d %b %H:%M}", "branch": dd.SHARED_BRANCH,
                "content": base64.b64encode(json.dumps(data, separators=(",", ":"),
                                                     default=lambda v: v.item() if hasattr(v, "item") else str(v)).encode()).decode()}
        if sha:
            body["sha"] = sha
        requests.put(_url(symbol), json=body, headers=dd._github_headers(), timeout=15)
    except (requests.RequestException, ValueError):
        pass
    load.clear()
