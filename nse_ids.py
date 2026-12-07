"""
Writes nse_equity_ids.json: each NSE equity's (EQ series) Dhan security id, from Dhan's scrip master. The
HeatCharting chart links need it (heatcharting.com/chart/IN:NSE_EQ:<id>). Run again now and then for new
listings: python nse_ids.py
"""

import csv
import io
import json
import os

import requests

try:  # trust the Windows certificate store too (antivirus HTTPS scanning on the home PC)
    import truststore

    truststore.inject_into_ssl()
except ImportError:
    pass

MASTER = "https://images.dhan.co/api-data/api-scrip-master.csv"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "nse_equity_ids.json")

if __name__ == "__main__":
    reply = requests.get(MASTER, timeout=120)
    reply.raise_for_status()
    ids = {row["SEM_TRADING_SYMBOL"]: int(row["SEM_SMST_SECURITY_ID"])
           for row in csv.DictReader(io.StringIO(reply.text))
           if row["SEM_EXM_EXCH_ID"] == "NSE" and row["SEM_INSTRUMENT_NAME"] == "EQUITY" and row["SEM_SERIES"] == "EQ"}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(dict(sorted(ids.items())), f, separators=(",", ":"))
    print(f"{len(ids)} NSE equities -> {OUT}")
