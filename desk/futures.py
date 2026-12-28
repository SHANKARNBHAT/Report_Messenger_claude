"""Dhan's public NSE futures instrument master: contract ids, expiries and lot sizes."""

from __future__ import annotations

import csv
import re
from datetime import datetime

import requests
import streamlit as st

MASTER_URL = "https://images.dhan.co/api-data/api-scrip-master.csv"
INSTRUMENTS = {"FUTIDX", "FUTSTK"}
FUTURE_SUFFIX = re.compile(r"-[A-Za-z]{3}\d{4}-FUT$")


@st.cache_data(ttl=86400, show_spinner=False)
def contracts() -> list[dict]:
    """NSE futures contracts from Dhan's public master, newest rows first."""
    response = requests.get(MASTER_URL, stream=True, timeout=60)
    response.raise_for_status()
    rows = []
    reader = csv.DictReader(line.decode("utf-8-sig") for line in response.iter_lines() if line)
    for row in reader:
        if row.get("SEM_EXM_EXCH_ID") != "NSE" or row.get("SEM_SEGMENT") != "D":
            continue
        instrument = row.get("SEM_INSTRUMENT_NAME")
        if instrument not in INSTRUMENTS:
            continue
        try:
            expiry = datetime.strptime(row["SEM_EXPIRY_DATE"], "%Y-%m-%d %H:%M:%S").date()
            lot = int(float(row["SEM_LOT_UNITS"]))
            security_id = int(row["SEM_SMST_SECURITY_ID"])
        except (KeyError, TypeError, ValueError):
            continue
        symbol = FUTURE_SUFFIX.sub("", row.get("SEM_TRADING_SYMBOL", ""))
        if not symbol:
            continue
        rows.append({"symbol": symbol, "expiry": expiry, "security_id": security_id, "lot": lot,
                     "instrument": instrument, "trading_symbol": row["SEM_TRADING_SYMBOL"]})
    return sorted(rows, key=lambda r: (r["symbol"], r["expiry"]), reverse=True)


def for_underlying(name: str) -> list[dict]:
    """The future contracts for `name`, including only expiries still ahead."""
    today = datetime.now().date()
    return sorted((r for r in contracts() if r["symbol"] == name and r["expiry"] >= today),
                  key=lambda r: r["expiry"])
