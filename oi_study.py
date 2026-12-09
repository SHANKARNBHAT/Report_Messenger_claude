"""
The OI study: each check of the Option chain page's "Highest OI vs volume profile levels" (the highest call OI
strike above the ATM, the highest put OI strike below it, the PCR (OI) and the stock's POC / VAH / VAL near them), logged in
market hours to oi-study/YYYY-MM.json on the auto-trader-data branch, at most once per stock and 15-minute candle,
so how often the big OI strikes sit on a level (and what price does next) can be studied later.
"""

from __future__ import annotations

import base64
import json
from datetime import datetime

import pandas as pd
import requests
import streamlit as st

import dhan_data as dd

FOLDER = "oi-study"


def _url(month: str) -> str:
    return f"https://api.github.com/repos/{dd.SHARED_REPO}/contents/{FOLDER}/{month}.json"


def _read(month: str) -> tuple[list[dict], str | None]:
    reply = requests.get(_url(month), params={"ref": dd.SHARED_BRANCH}, headers=dd._github_headers(), timeout=15)
    if reply.status_code == 404:
        return [], None
    reply.raise_for_status()
    meta = reply.json()
    if meta.get("content"):
        return json.loads(base64.b64decode(meta["content"]) or b"[]"), meta.get("sha")
    # over 1 MB the contents API leaves the content out: read it raw
    raw = requests.get(_url(month), params={"ref": dd.SHARED_BRANCH},
                       headers={**dd._github_headers(), "Accept": "application/vnd.github.raw+json"}, timeout=30)
    raw.raise_for_status()
    return raw.json(), meta.get("sha")


@st.cache_data(ttl=300, show_spinner=False)
def load(month: str) -> list[dict]:
    """The month's logged checks, oldest first ([] if none or GitHub can't be read)."""
    try:
        return _read(month)[0]
    except (requests.RequestException, ValueError):
        return []


@st.cache_resource
def _logged() -> dict[str, str]:
    """symbol -> the 15-minute candle (start, "YYYY-MM-DD HH:MM") last logged by this app process."""
    return {}


def bucket(now: datetime) -> str:
    start = now.replace(minute=now.minute - now.minute % 15, second=0, microsecond=0)
    return start.strftime("%Y-%m-%d %H:%M")


def log(record: dict, now: datetime) -> str | None:
    """Add a check (its "symbol" and the rest) once per stock and 15-minute candle; an error message, or None
    (also when it was logged already or there's no GITHUB_TOKEN). Never raises: the page goes on."""
    symbol, candle = record["symbol"], bucket(now)
    if _logged().get(symbol) == candle or not dd.secret("GITHUB_TOKEN"):
        return None
    _logged()[symbol] = candle  # also on failure: not retried on every 15-second refresh
    record = {"time": now.isoformat(timespec="seconds"), "candle": candle, **record}
    month = now.strftime("%Y-%m")
    for _ in range(3):  # the file can change between reading and writing it
        try:
            rows, sha = _read(month)
            if any(r.get("symbol") == symbol and r.get("candle") == candle for r in rows):
                return None  # another browser logged it
            body = {"message": f"OI study: {symbol} {candle}", "branch": dd.SHARED_BRANCH,
                    "content": base64.b64encode(json.dumps(rows + [record], separators=(",", ":"),
                                                           default=str).encode()).decode()}
            if sha:
                body["sha"] = sha
            reply = requests.put(_url(month), json=body, headers=dd._github_headers(), timeout=15)
        except (requests.RequestException, ValueError) as e:
            return f"OI study not logged: {e}"
        if reply.status_code in (200, 201):
            load.clear()
            return None
        if reply.status_code not in (409, 422):
            return f"OI study not logged: HTTP {reply.status_code}"
    return "OI study not logged: the file kept changing"


def _lakh(v):
    return None if v is None or pd.isna(v) else round(v / 1e5, 2)


def view() -> None:
    """The OI study log: this month's checks, and how often each side's highest-OI strike sat on a level."""
    month = datetime.now(dd.IST).strftime("%Y-%m")
    with st.expander("📊 OI study log (this month)"):
        logged = load(month)
        if not logged:
            st.caption("Nothing logged yet: a stock's check is logged when its option chain is shown in market hours.")
            return
        rows = []
        for r in logged:
            for leg in ("CE", "PE"):
                side = r.get(leg)
                if side:
                    rows.append({"Time": r["time"][5:16].replace("T", " "), "Stock": r["symbol"], "Price": r["price"],
                                 "PCR": r.get("pcr"), "Deliv %": r.get("deliv_pct"), "Side": leg, "Strike": side["strike"], "OI (L)": _lakh(side["oi"]),
                                 "At a level": ", ".join(side["at"]) or "none",
                                 "Nearest": f"{side['nearest']} ({side['nearest_pts']:+,.0f} pts)"
                                 if side.get("nearest") else "–"})
        table = pd.DataFrame(rows)
        hit = table["At a level"] != "none"

        def rate(leg: str) -> str:
            mine = table["Side"] == leg
            return f"{hit[mine].mean():.0%}" if mine.any() else "–"

        st.markdown(f"**{len(logged)} checks** of {table['Stock'].nunique()} stocks · highest-OI strike within 1 strike "
                    f"of a level: CE {rate('CE')}, PE {rate('PE')}")
        counts = pd.Series([n for r in logged for leg in ("CE", "PE") for n in (r.get(leg) or {}).get("at", [])])
        if not counts.empty:
            st.caption("Levels hit most: " + ", ".join(f"{k} {v}" for k, v in counts.value_counts().head(8).items()))
        st.dataframe(table.iloc[::-1], hide_index=True, width="stretch", height=300,
                     column_config={"Strike": st.column_config.NumberColumn(format="%.0f")})
