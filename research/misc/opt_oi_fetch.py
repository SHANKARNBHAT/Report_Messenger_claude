"""Fetch BANKNIFTY monthly-expiry CE/PE 15m bars, ATM-8..ATM+8, with each bar's real strike (Dhan rolling option).
Cached per (day, offset, side) in opt_oi_cache/. Run from the repo folder: python <this> START END"""
import json, sys, time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import dhan_data as dd

CACHE = Path(__file__).with_name("opt_oi_cache")
CACHE.mkdir(exist_ok=True)
U = dd.BANKNIFTY
OFFSETS = range(-10, 11)


def one(day: date, k: int, side: str):
    f = CACHE / f"{day}_{k}_{side}.json"
    if f.exists():
        return
    strike = "ATM" if k == 0 else f"ATM{k:+d}"
    for attempt in range(5):
        try:
            d = dd.post("/charts/rollingoption", {
                "exchangeSegment": "NSE_FNO", "interval": "15", "securityId": str(U["id"]), "instrument": "OPTIDX",
                "expiryFlag": "MONTH", "expiryCode": "1", "strike": strike,
                "drvOptionType": "CALL" if side == "CE" else "PUT",
                "requiredData": ["open", "high", "low", "close", "volume", "oi", "iv", "strike", "spot", "timestamp"],
                "fromDate": day.isoformat(), "toDate": day.isoformat()})
            data = (d.get("data") or {}).get(side.lower()) or {}
            f.write_text(json.dumps(data))
            return
        except dd.DhanError as e:
            print(day, k, side, "retry", e, flush=True)
            time.sleep(3 + attempt * 5)


start, end = date.fromisoformat(sys.argv[1]), date.fromisoformat(sys.argv[2])
day = start
while day < end:
    if day.weekday() < 5:
        for k in OFFSETS:
            for side in ("CE", "PE"):
                one(day, k, side)
                time.sleep(0.21)
        print(day, flush=True)
    day += timedelta(days=1)
print("DONE")
