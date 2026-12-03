"""
The Pre open page's candles, split by what changes: the past (fixed all day) and today's (new each 15 minutes).

The past: each stock's candles before today, kind by kind (KINDS: 15-minute, hourly, daily), saved once a
morning by the Pre open workflow (pre_open.py, while it waits for the 9:08 open) to
pre-open/candles-<date>.json.gz on the auto-trader-data branch. The page reads that one file and keeps it
all day; on a day it's missing the page fetches the past from Dhan itself, once a day per stock.

Today's (or since the file's day): 15-minute bars from Dhan, all the stocks at once, again only when a
15-minute candle has finished; 2H / 4H and today's daily candle are built from them (combine).
"""

from __future__ import annotations

import gzip
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import dhan_data

FOLDER = "pre-open"
KINDS = {"15": (15, 20), "60": (60, 90), "D": ("D", 800)}  # daily: 800 days, last calendar year whole (CPR)  # kind: (Dhan bar minutes or "D", days back)
WORKERS = 2  # Dhan's data API: a few requests a second (more: HTTP 429)


def file_name(day: str) -> str:
    return f"{FOLDER}/candles-{day}.json.gz"


def ist_date(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, dhan_data.IST).date().isoformat()


def compact(bars: list[tuple]) -> list[list]:
    return [[int(b[0]), *(round(float(x), 2) for x in b[1:5])] for b in bars]


def past(sid: int, kind: str, before: str) -> list[list]:
    """A stock's `kind` candles (start, open, high, low, close) from Dhan, the days before `before` only."""
    minutes, days = KINDS[kind]
    if minutes == "D":
        bars = dhan_data.daily_candles(sid, days=days)
    else:
        bars = dhan_data.candles(sid, minutes=minutes, days=days, instrument="EQUITY", segment="NSE_EQ")
    return [b for b in compact(bars) if ist_date(b[0]) < before]


def build(ids: dict[str, int], day: str, log=print) -> dict:
    """{"date": day, "kinds": {kind: {symbol: bars}}}: every stock's past candles."""
    kinds: dict[str, dict] = {k: {} for k in KINDS}
    failed = []
    for symbol, sid in ids.items():
        try:
            for kind in KINDS:
                kinds[kind][symbol] = past(sid, kind, day)
        except dhan_data.DhanError as e:
            failed.append(symbol)
            log(f"Candles of {symbol}: {e}")
        time.sleep(0.2)
    if failed:
        log(f"No past candles for {len(failed)}: {', '.join(failed)}")
    return {"date": day, "kinds": kinds}


def save(data_dir: str, ids: dict[str, int], day: str, log=print) -> None:
    """Saves today's file in `data_dir` (the data branch's checkout) and removes the older days'."""
    started = time.time()
    data = build(ids, day, log)
    folder = os.path.join(data_dir, FOLDER)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(data_dir, file_name(day))
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
    for name in os.listdir(folder):
        if name.startswith("candles-") and name != os.path.basename(path):
            os.remove(os.path.join(folder, name))
    log(f"Saved {path} ({os.path.getsize(path) / 1e6:.1f} MB) in {time.time() - started:.0f}s")


def load(raw: bytes) -> dict:
    return json.loads(gzip.decompress(raw))


def recent_one(sid: int, since: str) -> list[list]:
    """A stock's 15-minute bars from `since` 9:15 up to now, from Dhan ([] if it fails); waits and tries
    again when Dhan says too many requests."""
    now = datetime.now(dhan_data.IST)
    for attempt in range(4):
        try:
            data = dhan_data.post("/charts/intraday", {
                "securityId": str(sid), "exchangeSegment": "NSE_EQ", "instrument": "EQUITY", "interval": "15",
                "oi": False, "fromDate": f"{since} 09:15:00", "toDate": now.strftime("%Y-%m-%d %H:%M:%S")})
            return compact(dhan_data._bars(data))
        except dhan_data.DhanError as e:
            if "429" not in str(e) or attempt == 3:
                return []
            time.sleep(1 + attempt)
    return []


def recent(stocks: list[tuple[str, int]], since: str) -> dict[str, list[list]]:
    """{symbol: its 15-minute bars from `since` 9:15 up to now}, two stocks at a time (Dhan allows a few
    requests a second; the first alone, so a token renewal happens once)."""
    if not stocks:
        return {}
    out = {stocks[0][0]: recent_one(stocks[0][1], since)}
    with ThreadPoolExecutor(WORKERS) as pool:
        out |= dict(zip([s for s, _ in stocks[1:]], pool.map(lambda i: recent_one(i, since), [i for _, i in stocks[1:]])))
    return out


def daily_of(bars: list[list]) -> list[list]:
    """Daily candles built from 15-minute bars (each day's first bar's start)."""
    out = {}
    for t, o, h, l, c in bars:
        d = ist_date(t)
        if d not in out:
            out[d] = [t, o, h, l, c]
        else:
            row = out[d]
            row[2], row[3], row[4] = max(row[2], h), min(row[3], l), c
    return list(out.values())


def combine(past_bars: dict[str, list], new_15m: list[list], since: str) -> dict[str, list]:
    """{kind: past + new} with the new 15-minute bars (from `since`) added to each kind: as they are to the
    15-minute, as is to the hourly (2H / 4H are grouped from 9:15 either way), by day to the daily."""
    new = [b for b in new_15m if ist_date(b[0]) >= since]
    keep = {k: [b for b in past_bars.get(k, []) if ist_date(b[0]) < since] for k in KINDS}
    return {"15": keep["15"] + new, "60": keep["60"] + new, "D": keep["D"] + daily_of(new)}


def bucket(minutes: int | None = 15, now: datetime | None = None) -> str:
    """Changes when a `minutes` candle (from 9:15; None: the day's) finishes, 30 seconds after, for Dhan to have
    it whole; fixed outside market hours. Today's bars are fetched again only when it changes."""
    now = (now or datetime.now(dhan_data.IST)) - timedelta(seconds=30)
    since_open = now.hour * 60 + now.minute - (9 * 60 + 15)
    if now.weekday() >= 5 or since_open < 0:
        return f"{now.date()} before"
    if since_open >= 375:
        return f"{now.date()} closed"
    return f"{now.date()} {since_open // minutes if minutes else 'open'}"


def last_close(minutes: int | None, now: datetime | None = None) -> datetime:
    """When the last `minutes` candle (from 9:15; None: the day's) finished, 30 seconds after (for Dhan to have
    it whole): bars fetched after this have it."""
    now = now or datetime.now(dhan_data.IST)
    t = now - timedelta(seconds=30)
    open_ = t.replace(hour=9, minute=15, second=0, microsecond=0)
    close = t.replace(hour=15, minute=30, second=0, microsecond=0)
    if t.weekday() < 5 and t >= close:
        end = close
    elif t.weekday() < 5 and t >= open_ and minutes:
        end = open_ + timedelta(minutes=(t - open_).seconds // 60 // minutes * minutes)
    else:  # before 9:15, a weekend, or Daily in market hours: the last weekday's close
        end = close - timedelta(days=1)
        while end.weekday() >= 5:
            end -= timedelta(days=1)
    return end + timedelta(seconds=30)


def last_days(n: int = 7, day: date | None = None) -> list[str]:
    day = day or datetime.now(dhan_data.IST).date()
    return [(day - timedelta(days=back)).isoformat() for back in range(n)]
