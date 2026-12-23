"""
The 1 year and 2 year volume profile and the last cross above the daily and weekly SMA 20 and 50 and the daily SMA 200
of every company on NSE's cash market, for the Volume profile tabs of Technical Triggers and the Option chain page
(vp_signals.py) and the 200 SMA tab (sma200.py).

    python cash_vp.py <data branch folder> <price cache folder>

Run in the evening by .github/workflows/cash_vp.yml into cash-vp/levels.json on the auto-trader-data branch. From
NSE's daily price files (two years; each kept in the cache folder, so a run reads only the new ones): the profile
spreads each day's volume evenly from its low to its high, in volume_profile.py's bins and 70% value area. Coarser
than that module's 15 / 60-minute bars (Yahoo can't be asked for 2,000 stocks), so the F&O stocks keep its levels.

Companies only (NSE's list of listed equities): no ETFs, SME or bonds. The price files aren't adjusted for
splits and bonuses (nor is their previous close), so the days before one are scaled by NSE's corporate actions list.
Nothing before a demerger is used. A renamed stock keeps its history. A period a stock wasn't listed for is blank.
"""

from __future__ import annotations

import csv
import io
import json
import re
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

import volume_profile as vp

FILE = "cash-vp/levels.json"
IST = timezone(timedelta(hours=5, minutes=30))
BHAV = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{:%d%m%Y}.csv"
LISTED = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/131.0 Safari/537.36"}
ACTIONS = "https://www.nseindia.com/api/corporates-corporateActions"
RENAMED = "https://nsearchives.nseindia.com/content/equities/symbolchange.csv"
SERIES = ("EQ", "BE")  # normal, and trade-to-trade
COLUMNS = ["OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE", "TTL_TRD_QNTY", "TURNOVER_LACS"]
PERIODS = ("1Y", "2Y")
SMAS = (20, 50, 200)  # on the daily and the weekly candles (200 only daily: two years has no 200 weeks)
TURNOVER_DAYS = 20
SPLITS_KEPT = 100  # calendar days
MIN_DAYS = 450  # trading days needed in two years, or the file isn't replaced


def _get(url: str, params: dict | None = None) -> requests.Response:
    for attempt in range(4):
        try:
            reply = requests.get(url, params=params, headers=HEADERS, timeout=40)
            if reply.status_code in (200, 404):
                return reply
            error = f"HTTP {reply.status_code}"
        except requests.RequestException as exc:
            error = str(exc)
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"{url}: {error}")


def trim(text: str) -> tuple[str, dict[str, list[float]]] | None:
    """(the file's own date, {symbol: COLUMNS}) of a daily price file."""
    found, day = {}, None
    for row in csv.DictReader(io.StringIO(text), skipinitialspace=True):
        row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
        if row.get("SERIES") not in SERIES:
            continue
        try:
            found[row["SYMBOL"]] = [float(row[c]) for c in COLUMNS]
            day = day or datetime.strptime(row["DATE1"], "%d-%b-%Y").date().isoformat()
        except (KeyError, ValueError):
            continue
    return (day, found) if day else None


def price_days(cache: Path, end: date, log=print) -> dict[str, dict[str, list[float]]]:
    """{day: {symbol: COLUMNS}} of the two years to `end`. Weekend days are asked for too (a special session, like
    Diwali's); on a holiday NSE serves another day's file, known by its own date. A day without its own file is
    remembered as none once it is a week old."""
    cache.mkdir(parents=True, exist_ok=True)
    first, read, days = end - timedelta(days=731), 0, {}
    for old in cache.glob("*.json"):
        if old.stem < first.isoformat():
            old.unlink()
    for k in range((end - first).days + 1):
        day = first + timedelta(days=k)
        path = cache / f"{day}.json"
        if path.exists():
            found = json.loads(path.read_text(encoding="utf-8"))
        else:
            reply = _get(BHAV.format(day))
            got = trim(reply.text) if reply.status_code == 200 else None
            found = got[1] if got and got[0] == day.isoformat() else {}
            read += 1
            time.sleep(0.15)
            if found or (end - day).days > 7:
                path.write_text(json.dumps(found, separators=(",", ":")), encoding="utf-8")
        if found:
            days[day.isoformat()] = found
    log(f"{len(days)} trading days, {read} file(s) asked for")
    return days


def companies() -> set[str]:
    reply = _get(LISTED)
    rows = list(csv.DictReader(io.StringIO(reply.text)))
    found = {(r.get("SYMBOL") or "").strip() for r in rows} - {""}
    if len(found) < 1000:
        raise RuntimeError(f"NSE's company list has only {len(found)} names")
    return found


def action_factor(subject: str) -> float:
    """What a corporate action multiplies the price by: 0.5 for "Bonus 1:1", 0.2 for a split from Rs 10 to Rs 2,
    1 for anything else (a dividend, a demerger, a bonus of preference shares)."""
    found = re.search(r"^\s*bonus\s+(\d+)\s*:\s*(\d+)", subject, re.I)
    if found and int(found[1]) and int(found[2]):
        return int(found[2]) / (int(found[1]) + int(found[2]))
    found = re.search(r"(?:split|sub-division|consolidation).*?from\s+r[se]\.?\s*([\d.]+).*?to\s+r[se]\.?\s*([\d.]+)",
                      subject, re.I)
    if found and float(found[1]) and float(found[2]):
        return float(found[2]) / float(found[1])
    return 1.0


def actions(first: date, last: date) -> dict[str, dict[str, float]]:
    """{symbol: {ex-date: factor}} of the splits and bonuses between the days."""
    rows = _get(ACTIONS, {"index": "equities", "from_date": f"{first:%d-%m-%Y}", "to_date": f"{last:%d-%m-%Y}"}).json()
    if len(rows) < 500:  # two years have about 4,000, dividends with them
        raise RuntimeError(f"NSE's corporate actions list has only {len(rows)} rows")
    found: dict[str, dict[str, float]] = defaultdict(dict)
    seen = set()
    for r in rows:
        key = (r["symbol"], r["exDate"], r["subject"])
        factor = action_factor(r["subject"])
        if factor == 1 or key in seen or r["exDate"] == "-":
            continue
        seen.add(key)  # the same action can be listed for both series
        day = datetime.strptime(r["exDate"], "%d-%b-%Y").date().isoformat()
        found[r["symbol"]][day] = found[r["symbol"]].get(day, 1.0) * factor
    return found


def renamed(since: date) -> dict[str, str]:
    """{old symbol: the symbol it is now} of the changes since the day."""
    new = {}
    for row in csv.reader(io.StringIO(_get(RENAMED).text)):
        try:
            old, now, day = row[1].strip(), row[2].strip(), datetime.strptime(row[3].strip(), "%d-%b-%Y").date()
        except (IndexError, ValueError):
            continue
        if day >= since:
            new[old] = now
    for old in new:
        for _ in range(5):  # renamed twice
            new[old] = new.get(new[old], new[old])
    return new


def adjusted(bars: pd.DataFrame, factors: dict[str, float]) -> pd.DataFrame:
    """A stock's days (columns open, high, low, close, volume, turnover; oldest first) in today's terms: the days
    before a split or bonus scaled ({ex-date: factor}), and only the days since the last demerger."""
    factor = pd.Series(1.0, index=bars.index)
    for day, f in factors.items():
        at = bars.index.searchsorted(pd.Timestamp(day))  # the ex-date, or the first day traded after it
        if 0 < at < len(bars):
            factor.iloc[at] *= f
    gap = (bars["open"] / (bars["close"].shift() * factor) - 1).abs() > vp.GAP
    scale = factor[::-1].cumprod()[::-1].shift(-1).fillna(1.0)  # the product of the factors after each day
    out = bars.assign(volume=bars["volume"] / scale, **{c: bars[c] * scale for c in ("open", "high", "low", "close")})
    return out.loc[gap[gap].index[-1]:] if gap.any() else out


def last_cross(close: pd.Series, n: int) -> list | None:
    """[SMA n now, the oldest close in it, above it now, the candle that closed above it last, candles since, that
    candle's close] of the closes; the last three None when it isn't above, or was all the way back."""
    if len(close) < n:
        return None
    sma = close.rolling(n).mean()
    above = (close > sma).to_numpy()
    out = [round(float(sma.iloc[-1]), 4), round(float(close.iloc[-n]), 4), bool(above[-1]), None, None, None]
    below = np.flatnonzero(~above[n - 1:])
    if above[-1] and len(below):
        at = n + int(below[-1])
        out[3:] = [f"{close.index[at]:%Y-%m-%d}", len(close) - 1 - at, round(float(close.iloc[at]), 2)]
    return out


def stock_row(bars: pd.DataFrame, factors: dict[str, float], end: pd.Timestamp) -> dict | None:
    """The stock's entry in the file, or None when it has no SMA or no profile."""
    bars = adjusted(bars, factors)
    close = bars["close"]
    # each week's last close, the running week's with it
    weekly = close[~pd.Series(close.index.to_period("W"), index=close.index).duplicated(keep="last")]
    row = {"close": round(float(close.iloc[-1]), 2),
           "cr": round(float(bars["turnover"].iloc[-TURNOVER_DAYS:].mean()) / 100, 2)}
    for frame, closes in (("D", close), ("W", weekly)):
        row |= {f"{frame}{n}": found for n in SMAS if (found := last_cross(closes, n))}
    spans = vp.period_spans(end)
    for period in PERIODS:
        first, last = spans[period]
        if bars.index[0] > first + pd.Timedelta(days=vp.LATE_START_DAYS):
            continue
        found = vp.levels(bars[(bars.index >= first) & (bars.index <= last)])
        if found:
            row |= {f"{period} VAL": found["VAL"], f"{period} POC": found["POC"]}
    # The previous year's POC (the year before the latest one): with the 1Y POC, the Option sellers' list's POC gap.
    first, last = spans["2Y"][0], spans["1Y"][0] - pd.Timedelta(days=1)
    if bars.index[0] <= first + pd.Timedelta(days=vp.LATE_START_DAYS):
        found = vp.levels(bars[(bars.index >= first) & (bars.index <= last)])
        if found:
            row["PY POC"] = found["POC"]
    return row if "D20" in row and any(f"{p} POC" in row for p in PERIODS) else None


def build(days: dict[str, dict[str, list[float]]], names: set[str], ids: dict[str, int],
          splits: dict[str, dict[str, float]], new: dict[str, str], log=print) -> dict:
    by: dict[str, list] = defaultdict(list)
    for day in sorted(days):
        for symbol, values in days[day].items():
            symbol = new.get(symbol, symbol)
            if symbol in names and not (by[symbol] and by[symbol][-1][0] == day):
                by[symbol].append((day, *values))
    factors: dict[str, dict[str, float]] = defaultdict(dict)
    for symbol, found in splits.items():  # listed under the old or the new symbol
        factors[new.get(symbol, symbol)] |= found
    latest = max(days)
    end, stocks = pd.Timestamp(latest), {}
    for symbol, rows in by.items():
        if not rows or rows[-1][0] != latest:  # not traded on the last day: suspended or delisted
            continue
        bars = pd.DataFrame([r[1:] for r in rows], index=pd.to_datetime([r[0] for r in rows]),
                            columns=["open", "high", "low", "close", "volume", "turnover"])
        row = stock_row(bars, factors[symbol], end)
        if row:
            stocks[symbol] = row | ({"id": ids[symbol]} if symbol in ids else {})
    log(f"{len(stocks)} of {len(names)} companies, to {latest}")
    # the last weeks' splits, for the prices other pages compare over them (inst_study.py)
    since = (date.fromisoformat(latest) - timedelta(days=SPLITS_KEPT)).isoformat()
    recent = {s: kept for s, f in factors.items() if (kept := {d: x for d, x in f.items() if since <= d <= latest})}
    return {"made": datetime.now(IST).strftime("%Y-%m-%d %H:%M"), "to": latest, "stocks": stocks, "splits": recent}


def main(data_dir: str, cache_dir: str) -> None:
    out = Path(data_dir) / FILE
    days = price_days(Path(cache_dir), datetime.now(IST).date())
    if len(days) < MIN_DAYS:
        raise SystemExit(f"Only {len(days)} trading days read: the saved file is kept.")
    if out.exists() and json.loads(out.read_text(encoding="utf-8")).get("to") == max(days):
        print(f"Already made for {max(days)}.")
        return
    import strike_steps

    try:
        ids = strike_steps.option_strikes()[1]  # Dhan's ids, for the live prices
    except requests.RequestException as exc:
        print(f"No Dhan ids ({exc}): the tab shows closes only")
        ids = {}
    first = date.fromisoformat(min(days))
    made = build(days, companies(), ids, actions(first, datetime.now(IST).date()), renamed(first))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(made, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:3])
