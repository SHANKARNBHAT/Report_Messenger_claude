"""
Backtest of the NIFTY / BANKNIFTY predictor (nifty_predictor.py): replays its 9:08 prediction for every session
from START, with what was known that morning, and checks it against the day. Writes backtest_index_predictor.json
(one row per index and day: the prediction's parts, signs, range and targets, and the day's open, high, low, close)
for tuning.

  * Weights: NSE's monthly weightage file of the month before each day (as the live run reads it).
  * Opens: each heavyweight's open that day (the 9:08 pre-open sets it) and the close before (Dhan daily candles).
  * Volume profile: rebuilt for each day from Yahoo's 60-minute bars (15-minute ones for the last 60 days), as
    volume_profile.py would have written it the evening before. Only Weekly, Monthly (stocks and index) and 3M
    (index) are needed.
  * India VIX: Yahoo's daily closes. Options OI: none (no history of the option chain), so that part is 0.

    python backtest_index_predictor.py [START]       # START: YYYY-MM-DD, default 2026-03-02
"""

from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import pandas as pd

import dhan_data
import nifty_predictor as npd
import volume_profile as vp

OUT = "backtest_index_predictor.json"
SUMMARY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index_predictor_backtest.json")  # the page shows it


def intraday(underlying: dict, start: date, end: date) -> list[tuple]:
    """The index's 15-minute bars from start to end, in Dhan's 90-day windows."""
    bars, a = [], start
    while a <= end:
        b = min(a + timedelta(days=85), end)
        data = npd.throttled(dhan_data.post, "/charts/intraday", {
            "securityId": str(underlying["id"]), "exchangeSegment": "IDX_I", "instrument": "INDEX", "interval": "15",
            "oi": False, "fromDate": f"{a} 09:15:00", "toDate": f"{b} 15:30:00"})
        bars += dhan_data._bars(data)
        a = b + timedelta(days=1)
    return sorted(set(bars))


def stock_daily(symbols) -> dict[str, dict[date, tuple]]:
    """{stock: {day: (open, close)}} from Dhan's daily candles."""
    out = {}
    for s, sid in npd.equity_ids(symbols).items():
        try:
            out[s] = {npd.ist_date(b[0]): (b[1], b[4]) for b in npd.throttled(dhan_data.daily_candles, sid, days=450)}
        except dhan_data.DhanError as e:
            print(f"{s}: {e}")
    return out


_levels_cache: dict = {}


def period_levels(name: str, bars: pd.DataFrame, end: pd.Timestamp, periods) -> dict:
    """A volume_profile.py row (only `periods`) as of the evening of `end`."""
    row = {"Symbol": name}
    days = bars.index.tz_localize(None).normalize()
    for period, (first, last) in vp.period_spans(end).items():
        if period not in periods:
            continue
        key = (name, period, first, last)
        if key not in _levels_cache:
            found = vp.levels(bars[(days >= first) & (days <= last)]) if days[0] <= first + pd.Timedelta(days=7) else None
            _levels_cache[key] = found or {}
        row.update({f"{period} {k}": v for k, v in _levels_cache[key].items()})
    return row


def main(start: date, cache: str | None = None) -> None:
    """`cache`: a file to keep the fetched history in (pickle), for re-runs while tuning."""
    import os
    import pickle
    now = datetime.now(dhan_data.IST)
    if cache and os.path.exists(cache):
        with open(cache, "rb") as f:
            weights, heavy, bars, index_bars, opens, vix_hist, series, end = pickle.load(f)
        return replay(start, end, weights, heavy, bars, index_bars, opens, vix_hist, series)
    end = now.date() if now.hour >= 16 else now.date() - timedelta(days=1)
    vp.HISTORY_DAYS = (now.date() - start).days + 130  # bars back far enough for a 3-month profile at the start
    months = sorted({(start + timedelta(days=d)).replace(day=1) for d in range((end - start).days + 1)})
    weights = {}
    for index in npd.FOLDERS:
        for m in months:
            weights[(index, m)] = npd.weights(m + timedelta(days=1), index)  # the file of the month before
            time.sleep(0.5)
    heavy = {k: npd.heavyweights(w) for k, (_, w) in weights.items()}
    names = sorted({s for h in heavy.values() for s in h} | {s for _, ms in vp.INDEX_MEMBERS.values() for s in ms})
    print(f"{len(names)} stocks; Yahoo bars...")
    bars: dict[str, pd.DataFrame] = {}

    def one(s):
        try:
            bars[s] = vp.stock_bars(s, now)
        except Exception as e:  # noqa: BLE001
            print(f"{s}: {e}")
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(one, names))
    index_bars = {ix: vp.index_bars(y, {s: bars[s] for s in ms if s in bars}, now) for ix, (y, ms) in vp.INDEX_MEMBERS.items()}
    print("Dhan candles...")
    opens = stock_daily({s for h in heavy.values() for s in h})
    vix_hist = npd.vix_history()
    series = {}
    for index in npd.FOLDERS:
        u = dhan_data.INDICES[index]
        series[index] = (npd.throttled(dhan_data.daily_candles, u["id"], days=(now.date() - start).days + 450,
                                       instrument="INDEX", segment="IDX_I"),
                         intraday(u, start - timedelta(days=30), end))
    if cache:
        with open(cache, "wb") as f:
            pickle.dump((weights, heavy, bars, index_bars, opens, vix_hist, series, end), f)
    replay(start, end, weights, heavy, bars, index_bars, opens, vix_hist, series)


def replay(start, end, weights, heavy, bars, index_bars, opens, vix_hist, series) -> None:
    rows = []
    for index in npd.FOLDERS:
        daily, m15 = series[index]
        days = [b for b in daily if start <= npd.ist_date(b[0]) <= end]
        for bar in days:
            day = npd.ist_date(bar[0])
            prev = max(npd.ist_date(b[0]) for b in daily if npd.ist_date(b[0]) < day)
            month, w = weights[(index, day.replace(day=1))]
            h = heavy[(index, day.replace(day=1))]
            got = {s: {"Open": opens[s][day][0], "Prev close": opens[s][prev][1]}
                   for s in h if s in opens and day in opens[s] and prev in opens[s]}
            stamp = pd.Timestamp(prev)
            profile = {"stocks": [period_levels(s, bars[s][bars[s].index.tz_localize(None).normalize() <= stamp], stamp,
                                                ("Weekly", "Monthly")) for s in h if s in bars],
                       "indices": [period_levels(index, index_bars[index][index_bars[index].index.tz_localize(None)
                                                 .normalize() <= stamp], stamp, npd.VP_PERIODS)]}
            try:
                p = npd.predict(day, got, profile, daily, m15, w, month, vix_hist, None, index)
            except (LookupError, ValueError, IndexError) as e:
                print(f"{index} {day}: {e}")
                continue
            rows.append({k: p[k] for k in ("index", "date", "open", "prev_close", "gap %", "parts", "score", "bias",
                                           "signs", "trend points", "day type", "base", "k", "range", "typical", "up", "down",
                                           "atr", "covered %")}
                        | {"actual": list(bar[1:5])})
        print(f"{index}: {sum(r['index'] == index for r in rows)} days")
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(rows, f, default=float)
    print(f"Saved {OUT}: {len(rows)} rows")
    with open(SUMMARY, "w", encoding="utf-8") as f:
        json.dump(summary(rows), f, indent=1)
    print(json.dumps(summary(rows), indent=1))


def summary(rows: list[dict]) -> dict:
    """Per index: how often each part of the prediction was right."""
    pct = lambda xs: round(100 * sum(xs) / len(xs)) if xs else None
    out = {}
    for index in npd.FOLDERS:
        R = [r for r in rows if r["index"] == index]
        if not R:
            continue
        act = [r["actual"] for r in R]  # open, high, low, close
        called = [(r["bias"], a) for r, a in zip(R, act) if r["bias"] != "Neutral"]
        trend = [abs(a[3] - a[0]) >= 0.5 * (a[1] - a[2]) for a in act]
        err = sorted(abs(r["open"] - a[0]) for r, a in zip(R, act))
        targets = {}
        for side in ("up", "down"):
            for t in range(3):
                hits = [(a[1] >= r[side][t]["level"]) if side == "up" else (a[2] <= r[side][t]["level"])
                        for r, a in zip(R, act) if len(r[side]) > t]
                targets[f"{side} T{t + 1}"] = pct(hits)
        out[index] = {
            "from": R[0]["date"], "to": R[-1]["date"], "days": len(R),
            "open error": err[len(err) // 2],
            "range held": pct([a[2] >= r["range"][0] and a[1] <= r["range"][1] for r, a in zip(R, act)]),
            "typical high reached": pct([a[1] >= r["typical"][1] for r, a in zip(R, act)]),
            "typical low reached": pct([a[2] <= r["typical"][0] for r, a in zip(R, act)]),
            "targets hit": targets,
            "bias right": pct([(a[3] > a[0]) == (b == "Bullish") for b, a in called]), "bias called": len(called),
            "trending right": pct([t for r, t in zip(R, trend) if r["day type"] == "Trending"]),
            "range right": pct([not t for r, t in zip(R, trend) if r["day type"] == "Range"]),
            "trending days": pct(trend)}
    return out


if __name__ == "__main__":
    main(date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date(2026, 3, 2),
         sys.argv[2] if len(sys.argv) > 2 else None)
