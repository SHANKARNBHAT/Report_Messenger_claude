"""
GIFT Nifty (the NIFTY future on NSE IX, GIFT City): its daily candles and its price at 9 AM.

  * Daily OHLC and volume: NSE IX's public daily bhavcopy (G_T_Bhavcopy_FO_DDMMYY.CSV), the most traded NIFTY
    future each day (normally the near month), kept in gift/daily.json on the data branch; about 300 trading
    days back-filled on 10 Dec 2026.
  * The price at 9 AM: NSE IX's market watch, saved by the Pre open workflow (started 9:01 by cron-job.org) to
    gift/at9.json, with NIFTY's previous close, to check later how well GIFT called NIFTY's open.

  python gift_nifty.py data   the workflow: add the new daily candles and today's 9 AM price under data/gift
"""

from __future__ import annotations

import csv
import io
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

IST = ZoneInfo("Asia/Kolkata")
NSEIX = "https://www.nseix.com/api/"
BHAV = NSEIX + "content/daily_report/G_T_Bhavcopy_FO_{:%d%m%y}.CSV"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://www.nseix.com/"}
DAILY, AT9 = "gift/daily.json", "gift/at9.json"
KEEP = 300  # trading days of daily candles


def _get(url: str) -> requests.Response | None:
    try:
        reply = requests.get(url, headers=HEADERS, timeout=30)
    except requests.RequestException:
        return None
    return reply if reply.status_code == 200 else None


def parse_bhav(text: str) -> list | None:
    """[open, high, low, close, volume, contract] of the day's most traded NIFTY future, or None."""
    best = None
    for row in csv.DictReader(io.StringIO(text)):
        name = (row.get("CONTRACT_D") or "").strip()
        if not name.startswith("FUTIDXNIFTY") or not name[len("FUTIDXNIFTY"):][:1].isdigit():
            continue  # NIFTY only (not BANKNIFTY / NIFTYIT ...)
        try:
            qty = float(row.get("TRADED_QUA") or 0)
            bar = [float(row[k]) for k in ("OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRIC")]
        except (KeyError, ValueError):
            continue
        if qty > 0 and all(bar) and (best is None or qty > best[4]):
            best = [*bar, qty, name[len("FUTIDXNIFTY"):]]
    return best


def bhav_day(day: date) -> list | None:
    reply = _get(BHAV.format(day))
    return parse_bhav(reply.text) if reply and "CONTRACT_D" in reply.text else None


def add_days(saved: dict[str, list], until: date, back: int = 15) -> dict[str, list]:
    """`saved` ({ISO day: bar}) with the bhavcopy days missing from the last `back` days before `until` added,
    trimmed to the last KEEP days."""
    for k in range(back, 0, -1):
        day = until - timedelta(days=k)
        if day.weekday() < 5 and day.isoformat() not in saved:
            bar = bhav_day(day)
            if bar:
                saved[day.isoformat()] = bar
    return dict(sorted(saved.items())[-KEEP:])


def live() -> dict | None:
    """GIFT Nifty now (NSE IX's market watch): the near-month NIFTY future's price, change, % and last trade."""
    reply = _get(NSEIX + "streamer-market-watch/")
    try:
        rows = [r for t in reply.json().get("MBP_data_Market_Watch", []) for r in t.get("token_data", [])
                if r.get("SYMBOL") == "NIFTY" and r.get("INSTRUMENTTYPE") == "FUTIDX"] if reply else []
    except ValueError:
        return None
    if not rows:
        return None

    def expiry(r):
        try:
            return datetime.strptime(r["EXPIRYDATE"], "%d-%b-%Y")
        except (KeyError, ValueError):
            return datetime.max
    r = min(rows, key=expiry)
    def num(k):  # NSE IX sends "-" or "" for a value it doesn't have (between sessions)
        try:
            return float(str(r.get(k) or 0).replace(",", ""))
        except ValueError:
            return 0.0
    return {"price": num("LASTPRICE"), "change": num("CHANGE"), "pct": num("PERCHANGE"), "prev": num("CLOSE"),
            "open": num("OPEN"), "high": num("HIGH"), "low": num("LOW"), "expiry": r.get("EXPIRYDATE"),
            "at": r.get("LTT")}


def nifty_close() -> tuple[float | None, str | None]:
    reply = _get(NSEIX + "nifty-market-rate")
    try:
        spot = reply.json()[0]
        return float(str(spot["CURRVALUE"]).replace(",", "")), spot.get("TIMESTAMP")
    except (AttributeError, ValueError, KeyError, IndexError, TypeError):
        return None, None


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def main(folder: str) -> None:
    """The workflow at 9:01: add the new daily candles and today's 9 AM price under `folder`/gift."""
    now = datetime.now(IST)
    root = Path(folder)
    (root / "gift").mkdir(parents=True, exist_ok=True)
    daily = add_days(_load(root / DAILY), now.date())
    (root / DAILY).write_text(json.dumps(daily, separators=(",", ":")))
    print(f"GIFT daily: {len(daily)} days, last {max(daily) if daily else None}")
    g = live()
    if not g:
        print("GIFT Nifty now: NSE IX unreadable")
        return
    close, close_day = nifty_close()
    at9 = _load(root / AT9)
    at9[now.date().isoformat()] = {**g, "saved": now.strftime("%H:%M:%S"), "nifty_prev": close,
                                   "nifty_prev_day": close_day}
    (root / AT9).write_text(json.dumps(dict(sorted(at9.items())[-KEEP:]), separators=(",", ":")))
    print(f"GIFT Nifty at {now:%H:%M}: {g['price']} ({g['pct']:+.2f}%), NIFTY prev close {close}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data")
