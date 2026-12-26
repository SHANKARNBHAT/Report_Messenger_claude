"""Fetch stock monthly-expiry CE/PE 15m bars, ATM-8..ATM+8, with each bar's real strike (Dhan rolling option).
Dhan serves at most 2 days per call, so windows are Mon-Tue, Wed-Thu, Fri. Cached per (symbol, window, offset, side)
in opt_stk_cache/<SYMBOL>/. Run from the repo folder: python <this> START END SYMBOL:DHAN_ID ..."""
import json, sys, time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import dhan_data as dd

ROOT = Path(__file__).with_name("opt_stk_cache")
OFFSETS = range(-8, 9)
FIELDS = ["open", "high", "low", "close", "volume", "strike", "spot", "timestamp", "iv", "oi"]


def windows(start: date, end: date):
    day = start
    while day < end:
        if day.weekday() in (0, 2):
            yield day, min(day + timedelta(days=1), end - timedelta(days=1))
        elif day.weekday() == 4 or (day == start and day.weekday() in (1, 3)):
            yield day, day
        day += timedelta(days=1)


def one(cache: Path, sid: str, fr: date, to: date, k: int, side: str):
    f = cache / f"{fr}_{k}_{side}.json"
    if f.exists():
        return
    strike = "ATM" if k == 0 else f"ATM{k:+d}"
    for attempt in range(6):
        try:
            d = dd.post("/charts/rollingoption", {
                "exchangeSegment": "NSE_FNO", "interval": "15", "securityId": sid, "instrument": "OPTSTK",
                "expiryFlag": "MONTH", "expiryCode": "1", "strike": strike,
                "drvOptionType": "CALL" if side == "CE" else "PUT", "requiredData": FIELDS,
                "fromDate": fr.isoformat(), "toDate": to.isoformat()})
            f.write_text(json.dumps((d.get("data") or {}).get(side.lower()) or {}))
            return
        except dd.DhanError as e:
            if "HTTP 400" in str(e):  # no data for the window (holidays): cache empty
                f.write_text("{}")
                return
            print(fr, k, side, "retry", e, flush=True)
            time.sleep(3 + attempt * 5)


start, end = date.fromisoformat(sys.argv[1]), date.fromisoformat(sys.argv[2])
for arg in sys.argv[3:]:
    symbol, sid = arg.split(":")
    cache = ROOT / symbol
    cache.mkdir(parents=True, exist_ok=True)
    for fr, to in windows(start, end):
        for k in OFFSETS:
            for side in ("CE", "PE"):
                one(cache, sid, fr, to, k, side)
                time.sleep(0.21)
        print(symbol, fr, flush=True)
    print(symbol, "DONE", flush=True)
print("ALL DONE")
