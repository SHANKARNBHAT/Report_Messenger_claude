"""
Walk-forward test (walk_forward.py) of the Auto trader's RSI strategies, RSI (2H), RSI 4H and RSI Daily, buying and
selling, replayed on 15-minute candles of the F&O stocks by the Auto trader's own rules:

  * Signal: the Technical Triggers scans as written in trigger_marks.RULES, read every 15 minutes on the running
    candle ("live", as the Auto trader does), or only once the candle is finished ("finished").
  * Entry: the next 15-minute open, up to LAST_ENTRY; once a session and side, not while a trade of the strategy is
    open in the stock, and not on a day it gapped by more than its daily ATR.
  * SL: the previous 2H candle's low (high), or SL % away, whichever is further. At the target the trade is kept with
    a trailing SL in 0.5% steps. Profit lock at 1.5x the risk, 2.5 daily ATR behind (futures_simulator.replay).
  * Out too when a finished 30-minute candle has its SMA 14 of RSI 14 past 40 / 60, and at 3:15 PM on expiry day.
  * Settings tried (24): live / finished x SL 1.5% / 2.5% x target and trail 2 / 1, 3 / 1.5, 5 / 2.5% x the
    30-minute RSI exit on / off. CURRENT is what the Auto trader runs.

Result, 12 Dec 2026 (209 stocks, Apr 2022 - Dec 2026), CURRENT, a trade after costs: 2H -0.04% (buys +0.06%, sells
-0.23%), 4H +0.06% (+0.13%, -0.07%), Daily +0.09% (+0.15%, -0.06%), and 0.13%, 0.10% and 0.06% less than the average
F&O stock over the same candles: no edge, in any setting. 312 real paper trades of Nov - Dec 2026 match the replay's.

Costs, the comparison with the average stock ("beat"; a sell is compared with selling it) and the limits are
walk_forward.py's. Also: the high-ATR stock filter isn't applied over the years (it needs past strike steps); one
line shows today's high-ATR stocks alone.

    python walk_forward_auto.py       # the candles are read from Dhan once (about 35 minutes)
"""

from __future__ import annotations

import calendar
import logging
import math
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from itertools import product

import numpy as np
import pandas as pd

import auto_trader as at
import futures_simulator as fs
import trigger_marks as tm
import walk_forward as wf

FRAMES = {"RSI (2H)": ("2H", 120), "RSI 4H": ("4H", 240), "RSI Daily": ("D", 1440)}
TUNE, TEST = 12, 3  # months
GRID = list(product(("live", "finished"), (1.5, 2.5), ((2.0, 1.0), (3.0, 1.5), (5.0, 2.5)), (True, False)))
NAMES = [(when, f"SL {sl:g}%", f"target {tp:g}% trail {tr:g}%", "30m RSI exit" if rx else "no RSI exit")
         for when, sl, (tp, tr), rx in GRID]
CURRENT = GRID.index(("live", fs.AUTO_SL_PCT, (fs.AUTO_TP_PCT, fs.AUTO_TRAIL_PCT), True))
CHARGES = at.charges(wf.VALUE, wf.VALUE) / wf.VALUE  # of the entry: the profit lock's "cost"


def running(f: pd.DataFrame, tf: str, minutes: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(bullish, bearish, candle finished) at each 15-minute candle's close: trigger_marks.strategy on the finished
    `tf` candles plus the running one as it stands then."""
    # The day's last candle runs to the close, as Chartink's (auto_trader.candle_end): three 2H ones a day.
    r, key = tm.RULES[tf], f["day"] * 100 + np.minimum((f["clock"] - 555) // minutes, 359 // minutes)
    k = pd.factorize(key)[0]
    g = f.groupby(k)
    c, v, o = f["c"].to_numpy(), g["v"].cumsum().to_numpy(), g["o"].transform("first").to_numpy()
    ends = np.r_[k[1:] != k[:-1], True]
    C, V = pd.Series(c[ends]), pd.Series(v[ends])  # the finished candles
    was = lambda s, n=1: s.shift(n).to_numpy()[k]  # a finished candle's value, n candles before the running one

    def sma(n):
        """(the SMA with the running close, the last finished candle's, the one's before it)"""
        done = C.rolling(n).mean()
        return (was(C.rolling(n - 1).sum()) + c) / n, was(done), was(done, 2)

    diff = C.diff()
    up, down = (d.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean() for d in (diff.clip(lower=0), -diff.clip(upper=0)))
    move = c - was(C)
    up_now, down_now = (was(up) * 13 + np.maximum(move, 0)) / 14, (was(down) * 13 + np.maximum(-move, 0)) / 14
    with np.errstate(divide="ignore", invalid="ignore"):
        rsi_now = 100 - 100 / (1 + up_now / down_now)
    R = 100 - 100 / (1 + up / down)
    rsi_sma = (was(R.rolling(13).sum()) + rsi_now) / 14
    volume = v > (was(V.rolling(4).sum()) + v) / 5
    smas = {n: sma(n) for n in {200, *r["trend"], *r["now"], *r["before"], *r["vs_prev"]}}
    c1, c2, r1 = was(C), was(C, 2), was(R)
    out = []
    for bull in (True, False):
        s = 1 if bull else -1
        over = lambda a, b: (a - b) * s > 0
        past = lambda a, b: (a - b) * s <= 0  # at it or on the other side
        hit = over(rsi_now, r["rsi"][0 if bull else 1]) & past(r1, r["rsi"][0 if bull else 1])
        for n in r["now"]:
            hit |= over(c, smas[n][0]) & past(c1, smas[n][1])
        for n in r["before"]:
            hit |= over(c1, smas[n][1]) & past(c2, smas[n][2])
        for n in r["vs_prev"]:
            hit |= over(c, smas[n][1]) & past(c1, smas[n][2])
        fast, slow = smas[r["trend"][0]][0], smas[r["trend"][1]][0]
        out.append(hit & over(c, o) & volume & ~over(smas[200][0], c) & ~over(slow, fast)
                   & ~over(r["rsi_sma"][0 if bull else 1], rsi_sma) & ~np.isnan(smas[200][0]) & ~np.isnan(rsi_sma))
    return out[0], out[1], ends


def expiries(days: list[date]) -> list[date]:
    """The monthly futures expiries: the last Thursday, from September 2025 the last Tuesday, or the trading day
    before."""
    found, open_ = [], set(days)
    for y in range(days[0].year, days[-1].year + 1):
        for m in range(1, 13):
            d = date(y, m, calendar.monthrange(y, m)[1])
            d -= timedelta(days=(d.weekday() - (calendar.TUESDAY if (y, m) >= (2025, 9) else calendar.THURSDAY)) % 7)
            while d not in open_ and days[0] < d < days[-1]:
                d -= timedelta(days=1)
            found.append(d)
    return found


def leave(b: dict, e: int, long: bool, sl: float, tp: float, trail: float, rsi_exit: bool) -> tuple[int, float, float, str]:
    """(the 15-minute candle it ended on, entry, exit, why) of a trade entered at candle e's open:
    futures_simulator.replay and auto_trader.rsi30_exit. Worked out as a long; a short on mirrored prices."""
    s = 1 if long else -1
    o, h, l, c = (b["o"], b["h"], b["l"], b["c"]) if long else (b["-o"], b["-l"], b["-h"], b["-c"])
    entry = o[e]
    size = abs(entry)
    stop = entry - size * sl / 100
    level = b["low2h"][e] if long else -b["high2h"][e]
    if level < stop:
        stop = level
    target, risk, atr, best = entry + size * tp / 100, entry - stop, b["atr"][e], -math.inf
    back, step, anchor, passed, locked = size * trail / 100, size * fs.AUTO_STEP_PCT / 100, entry, False, False
    out_rsi = b["rsi30"]
    for i in range(e, b["last"][e] + 1):
        if l[i] <= stop:
            return i, entry * s, min(o[i], stop) * s, "TSL after target" if passed else "Profit lock" if locked else "Stop loss"
        if not passed and h[i] >= target:
            passed, anchor = True, max(entry, o[i], target)
            stop = max(stop, anchor - back)
        if passed and h[i] - anchor >= step:
            anchor += math.floor((h[i] - anchor) / step) * step
            stop = max(stop, anchor - back)
        best = max(best, h[i])
        if best - entry >= fs.PROTECT_TRIGGER_R * risk:
            floor = max(entry + size * CHARGES, best - fs.PROTECT_TRAIL_ATR * atr)
            if floor > stop:
                stop, locked = floor, True
        if rsi_exit and (out_rsi[i] < 40 if long else out_rsi[i] > 60):  # NaN but on a 30-minute candle's end
            return i, entry * s, c[i] * s, "30m RSI"
    i = b["last"][e]
    return i, entry * s, c[i] * s, "Expiry" if i < b["n"] - 1 else "Still open"


def one(job: tuple[str, list]) -> tuple[str, pd.Series | None, list]:
    """(the stock, its 15-minute opens, [(system, setting, long, start, end, gross %, why)])."""
    stock, bars = job
    f = wf.clean(bars)
    if len(f) < 6000:
        return stock, None, []
    when = pd.to_datetime(f["t"], unit="s", utc=True).dt.tz_convert(tm.IST)
    f["clock"], days = when.dt.hour * 60 + when.dt.minute, when.dt.date
    f["day"] = pd.factorize(days)[0]
    day, clock = f["day"].to_numpy(), f["clock"].to_numpy()
    daily = f.groupby("day").agg(o=("o", "first"), h=("h", "max"), l=("l", "min"), c=("c", "last"))
    before = daily["c"].shift()
    true_range = pd.concat([daily["h"] - daily["l"], (daily["h"] - before).abs(), (daily["l"] - before).abs()], axis=1).max(axis=1)
    atr = true_range.rolling(14).mean().shift()
    gapped = ((daily["o"] - before).abs() > atr).to_numpy()[day]
    two = pd.factorize(f["day"] * 100 + np.minimum((f["clock"] - 555) // 120, 2))[0]  # the last runs to the close
    g2 = f.groupby(two).agg(h=("h", "max"), l=("l", "min")).shift()
    half = pd.factorize(f["day"] * 100 + (f["clock"] - 555) // 30)[0]
    end30 = np.r_[half[1:] != half[:-1], True]
    value = tm.rsi(f["c"][end30]).rolling(14).mean()
    unique = list(dict.fromkeys(days))
    ends = [d for d in expiries(unique)]
    last_bar = {d: i for i, (d, m) in enumerate(zip(days, clock)) if m < 915}  # up to 3:15 PM
    until, e = {}, 0
    for d in unique:
        while e < len(ends) and ends[e] <= d:
            e += 1
        until[d] = last_bar.get(ends[e], len(f) - 1) if e < len(ends) else len(f) - 1
    b = {k: f[k].tolist() for k in ("o", "h", "l", "c")}
    b |= {f"-{k}": (-f[k]).tolist() for k in ("o", "h", "l", "c")}
    b |= {"low2h": g2["l"].to_numpy()[two].tolist(), "high2h": g2["h"].to_numpy()[two].tolist(), "n": len(f),
          "atr": atr.to_numpy()[day].tolist(), "rsi30": value.reindex(f.index).tolist(),
          "last": [until[d] for d in days]}
    t, out = f["t"].to_numpy(), []
    for system, (tf, minutes) in FRAMES.items():
        bull, bear, finished = running(f, tf, minutes)
        for long, hits in ((True, bull), (False, bear)):
            for k, (kind, sl, (tp, trail), rsi_exit) in enumerate(GRID):
                free, done_day = 0, -1
                for i in np.flatnonzero(hits & finished if kind == "finished" else hits).tolist():
                    e = i + 1
                    # A finished Daily / last candle is bought the next morning; a running one the same day.
                    if (e >= len(f) or e < free or day[e] == done_day or clock[e] >= 900 or gapped[e]
                            or math.isnan(b["atr"][e]) or (kind == "live" and day[e] != day[i])):
                        continue
                    x, entry, price, why = leave(b, e, long, sl, tp, trail, rsi_exit)
                    out.append((system, k, long, t[e], t[min(x + 1, len(f) - 1)],
                                100 * (price / entry - 1) * (1 if long else -1), why))
                    free, done_day = x + 1, day[e]
    return stock, pd.Series(f["o"].to_numpy(), index=t), out


def every_trade() -> pd.DataFrame:
    rows, opens = [], {}
    with ProcessPoolExecutor(6) as pool:
        for stock, series, got in pool.map(one, wf.load(15).items()):
            if series is not None:
                opens[stock] = series
                rows += [(stock, *r) for r in got]
    out = pd.DataFrame(rows, columns=["stock", "system", "setting", "long", "start", "end", "gross", "why"])
    prices = pd.DataFrame(opens).sort_index().ffill()
    place = pd.Series(range(len(prices)), index=prices.index)
    values = prices.to_numpy(dtype=np.float32)
    spans = out[["start", "end"]].drop_duplicates().reset_index(drop=True)
    a, z = spans["start"].map(place).to_numpy(), spans["end"].map(place).to_numpy()
    spans["market"] = np.concatenate([100 * (np.nanmean(values[z[i:i + 5000]] / values[a[i:i + 5000]], axis=1) - 1)
                                      for i in range(0, len(spans), 5000)])
    out = out.merge(spans, on=["start", "end"], how="left")
    out["net"] = out["gross"] - wf.COST
    out["beat"] = out["net"] - out.pop("market") * np.where(out["long"], 1, -1)
    for k in ("start", "end"):
        out[k] = pd.to_datetime(out[k], unit="s", utc=True).dt.tz_convert(tm.IST).dt.tz_localize(None)
    return out


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    logging.disable(logging.WARNING)
    every = every_trade()
    if len(sys.argv) > 1:
        every.to_pickle(sys.argv[1])
    try:
        high = fs.high_atr_symbols()
    except Exception:  # only for one line of the report
        high = None
    print(f"{every['stock'].nunique()} stocks; costs {wf.COST:.2f}% a round trip; settings now: {' · '.join(NAMES[CURRENT])}")
    for system in FRAMES:
        mine = every[every["system"] == system]
        unseen, folds = wf.walk(mine, TUNE, TEST, NAMES)
        f = pd.DataFrame(folds)
        same = mine[mine["start"] >= unseen["start"].min()]
        now = same[same["setting"] == CURRENT]
        print(f"\n=== {system}: tuned on {TUNE} months, tested on the next {TEST}, {len(f)} times; unseen "
              f"{unseen['start'].min():%b %Y} - {unseen['start'].max():%b %Y}")
        print(f"  Average of the folds: tuned {f['tuned'].mean():+.2f}% -> unseen {f['unseen'].mean():+.2f}% a trade; "
              f"unseen above 0 in {(f['unseen'] > 0).sum()} of {len(f)}; rank of the pick {f['rank'].mean():.0f} (50 = chance)")
        print(wf.line("CURRENT settings", now))
        print(wf.line("  buys", now[now["long"]]))
        print(wf.line("  sells", now[~now["long"]]))
        if high:
            print(wf.line("  today's high-ATR stocks", now[now["stock"].isin(high)]))
        print(wf.line("Walk-forward (unseen)", unseen))
        print(wf.line("  buys", unseen[unseen["long"]]))
        print(wf.line("  sells", unseen[~unseen["long"]]))
        for name, test in (("live", lambda g: g[0] == "live"), ("finished", lambda g: g[0] == "finished"),
                           ("30m RSI exit", lambda g: g[3]), ("no RSI exit", lambda g: not g[3])):
            print(wf.line(f"All with: {name}", same[same["setting"].isin([k for k, g in enumerate(GRID) if test(g)])]))
        best = same.groupby("setting")["net"].mean().idxmax()
        print(wf.line("Best in hindsight", same[same["setting"] == best]), "|", " · ".join(NAMES[best]))
        years = now.groupby(now["start"].dt.year)[["net", "beat"]].mean()
        print("  CURRENT by year, net (beat):", ", ".join(f"{y} {r['net']:+.2f}% ({r['beat']:+.2f})" for y, r in years.iterrows()))
        print("  CURRENT exits:", ", ".join(f"{w} {n} ({a:+.2f}%)" for w, n, a in
                                           now.groupby("why")["net"].agg(["size", "mean"]).itertuples()))


if __name__ == "__main__":
    main()
