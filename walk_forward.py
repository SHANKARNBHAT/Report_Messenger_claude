"""
Walk-forward test of the RSI comeback scan (long only) on the F&O stocks: the settings are picked on one stretch
of history, then judged only on the next one, which they haven't seen. If the unseen results are far below the
tuned ones, the tuning only fitted the past.

  * Signal, on a finished 2H / 4H / Daily candle: the SMA 14 of the RSI 14 at least its previous value, the close
    above 50 (Daily: volume above 100,000 too), and a trigger: the RSI crossing above 60, the close crossing above
    its SMA 14, either, or both on the same candle.
  * Entry: the next candle's open. One position a stock at a time.
  * Settings tried (24): trigger (either / RSI 60 / both) x SL (the signal candle's low / 2 ATR) x exit (a close
    below the SMA 8, below the SMA 20, after 10 candles, a 2.5 ATR trailing SL). Exits on a close are filled at
    the next open; an SL at its price, or at the open when that is already past it.
  * Costs: the futures charges (auto_trader.charges) on VALUE, and SLIPPAGE each way.
  * "Beat": the trade less the average F&O stock over the same candles, so a rising market doesn't count as skill.

Result, 12 Dec 2026 (209 stocks, Dec 2021 - Dec 2026), a trade on the unseen months after costs: 2H +0.28%, 4H
+0.31%, Daily +1.05%, but 0.19%, 0.21% and 0.36% less than the average F&O stock over the same candles: the gains
are the rising market's, the signal adds nothing. On random prices the script loses about the costs, as it should.

Limits: today's F&O list over all years (stocks dropped from it are missing, which flatters the results); cash
prices stand in for the futures', without their premium.

    python walk_forward.py            # the candles are read from Dhan once (about 30 minutes), kept in CACHE
"""

from __future__ import annotations

import json
import logging
import os
import pickle
import sys
from datetime import date, datetime, timedelta
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

import auto_trader
import dhan_data
import nifty_predictor as npd
import trigger_marks as tm

HERE = Path(__file__).parent
CACHE = Path(os.environ.get("TEMP", "."))  # walk_forward_hourly (or _15m): {stock}.pkl, its candles
YEARS = 5                     # what Dhan keeps of intraday candles
VALUE, SLIPPAGE = 8e5, 0.05   # a futures lot's value (₹); % lost each way to the spread
FRAMES = {"2H": (120, 6, 2), "4H": (240, 6, 2), "Daily": (1440, 12, 3)}  # candle minutes, months tuned, months tested
SPLIT_GAP = 0.22              # an overnight fall past this is taken for a split, not a trade's loss
MIN_TRADES = 100              # in the tuning months, for a setting to be picked
GRID = list(product(("either", "rsi60", "both"), ("candle low", "2 ATR"), ("SMA 8", "SMA 20", "10 candles", "trail")))
COST = auto_trader.charges(VALUE, VALUE) / VALUE * 100 + 2 * SLIPPAGE  # % of the entry, a round trip


def load(minutes: int = 60) -> dict[str, list]:
    """{stock: hourly (or `minutes`) candles}, from CACHE, the missing ones read from Dhan."""
    folder = CACHE / ("walk_forward_hourly" if minutes == 60 else f"walk_forward_{minutes}m")
    ids = json.loads((HERE / "strike_steps.json").read_text(encoding="utf-8"))["ids"]
    folder.mkdir(exist_ok=True)
    out = {}
    for stock, sid in ids.items():
        file = folder / f"{stock}.pkl"
        if not file.exists():
            bars, a, end = set(), date.today() - timedelta(days=365 * YEARS), date.today()
            while a <= end:
                b = min(a + timedelta(days=85), end)
                try:
                    bars |= set(dhan_data._bars(npd.throttled(dhan_data.post, "/charts/intraday", {
                        "securityId": str(sid), "exchangeSegment": "NSE_EQ", "instrument": "EQUITY", "interval": str(minutes),
                        "oi": False, "fromDate": f"{a} 09:00:00", "toDate": f"{b} 15:30:00"})))
                except dhan_data.DhanError as e:
                    if "DH-905" not in str(e) and "400" not in str(e):  # those: not listed yet
                        raise
                a = b + timedelta(days=1)
            file.write_bytes(pickle.dumps(sorted(bars)))
        out[stock] = pickle.loads(file.read_bytes())
    return out


def clean(bars: list) -> pd.DataFrame:
    """The candles as a table, without odd sessions and on one price scale."""
    f = tm.to_frame(bars)
    t = pd.to_datetime(f["t"], unit="s", utc=True).dt.tz_convert(tm.IST)
    clock = t.dt.hour * 60 + t.dt.minute
    # No Muhurat sessions, and no weekends (Dhan has the exchange's mock sessions of some Saturdays).
    f = f[(clock >= 555) & (clock < 930) & (t.dt.weekday < 5)].reset_index(drop=True)
    day = pd.to_datetime(f["t"], unit="s", utc=True).dt.tz_convert(tm.IST).dt.date
    gap = (f["o"] / f["c"].shift()).where((day != day.shift()) & (day.index > 0), 1.0)
    # A split, bonus or demerger Dhan hasn't adjusted: the candles before it are put on the new price.
    later = gap.where(gap < 1 - SPLIT_GAP, 1.0)[::-1].cumprod()[::-1].shift(-1, fill_value=1.0)
    f[["o", "h", "l", "c"]] = f[["o", "h", "l", "c"]].mul(later, axis=0)
    return f


def frame_of(bars: list, minutes: int) -> pd.DataFrame:
    """`minutes` candles with what the rules need."""
    f = clean(bars)
    when = pd.to_datetime(f["t"], unit="s", utc=True).dt.tz_convert(tm.IST)
    # The day's last candle runs to the close, as Chartink's: three 2H ones a day (trigger_marks.group makes four).
    slot = ((when.dt.hour * 60 + when.dt.minute - 555) // minutes).clip(upper=359 // minutes)
    f = f.groupby(when.dt.date.astype(str) + "-" + slot.astype(str), sort=False).agg(
        t=("t", "first"), o=("o", "first"), h=("h", "max"), l=("l", "min"), c=("c", "last"), v=("v", "sum")).reset_index(drop=True)
    c, before = f["c"], f["c"].shift()
    rsi = tm.rsi(c)
    f["sma8"], sma14, f["sma20"] = (c.rolling(n).mean() for n in (8, 14, 20))
    true_range = pd.concat([f["h"] - f["l"], (f["h"] - before).abs(), (f["l"] - before).abs()], axis=1).max(axis=1)
    f["atr"] = true_range.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    rsi_sma = rsi.rolling(14).mean()
    ok = (rsi_sma >= rsi_sma.shift()) & (c > 50) & ((f["v"] > 1e5) if minutes == 1440 else True)
    level = pd.Series(60.0, index=f.index)
    a, b = tm.crossed(rsi, level, True), tm.crossed(c, sma14, True)
    f["either"], f["rsi60"], f["both"] = ok & (a | b), ok & a, ok & a & b
    return f


def trades(f: pd.DataFrame, trigger: str, sl: str, leave: str) -> list[tuple[int, int, float]]:
    """[(entry candle, the candle whose open it was out by, gross % return)] of one stock and setting."""
    o, h, l, c, atr = (f[k].to_numpy() for k in ("o", "h", "l", "c", "atr"))
    sma = f["sma8" if leave == "SMA 8" else "sma20"].to_numpy()
    out, free, last = [], 0, len(f) - 1
    for s in np.flatnonzero(f[trigger].to_numpy()):
        e = s + 1
        if e < free or e > last or np.isnan(atr[s]):
            continue
        entry = o[e]
        stop = l[s] if sl == "candle low" else entry - 2 * atr[s]
        if stop >= entry:
            continue
        best = entry
        for i in range(e, last + 1):
            if l[i] <= stop:
                price, done = min(o[i], stop), i + 1
                break
            best = max(best, h[i])
            if leave == "trail":
                stop = max(stop, best - 2.5 * atr[s])
            elif (i - e + 1 >= 10) if leave == "10 candles" else c[i] < sma[i]:
                if i < last:
                    price, done = o[i + 1], i + 1
                    break
        else:
            price, done = c[last], last + 1  # still open at the end
        out.append((e, min(done, last), 100 * (price / entry - 1)))
        free = done
    return out


def all_trades(candles: dict[str, list], minutes: int) -> pd.DataFrame:
    """Every trade of every setting: setting (its place in GRID), stock, start, end, net and beat (%)."""
    frames = {s: frame_of(b, minutes) for s, b in candles.items() if len(b) > 300}
    opens = pd.DataFrame({s: pd.Series(f["o"].to_numpy(), index=f["t"]) for s, f in frames.items()}).sort_index()
    prices, at = opens.ffill().to_numpy(), pd.Series(range(len(opens)), index=opens.index)
    rows = []
    for stock, f in frames.items():
        t = f["t"].to_numpy()
        for k, setting in enumerate(GRID):
            rows += [(k, stock, t[a], t[b], r - COST) for a, b, r in trades(f, *setting)]
    out = pd.DataFrame(rows, columns=["setting", "stock", "start", "end", "net"])
    # The average stock bought and held over the same candles, open to open.
    spans = out[["start", "end"]].drop_duplicates().reset_index(drop=True)
    a, b = spans["start"].map(at).to_numpy(), spans["end"].map(at).to_numpy()
    spans["market"] = np.concatenate([100 * (np.nanmean(prices[b[i:i + 5000]] / prices[a[i:i + 5000]], axis=1) - 1)
                                      for i in range(0, len(spans), 5000)])
    out = out.merge(spans, on=["start", "end"], how="left")
    out["beat"] = out["net"] - out.pop("market")
    for k in ("start", "end"):
        out[k] = pd.to_datetime(out[k], unit="s", utc=True).dt.tz_convert(tm.IST).dt.tz_localize(None)
    return out


def walk(every: pd.DataFrame, tune: int, test: int, grid: list = GRID) -> tuple[pd.DataFrame, list[dict]]:
    """(the unseen trades, a row a fold: its setting, tuned and unseen averages, and how the setting ranked among
    all of them on the unseen months, 100 = the best)."""
    folds, unseen = [], []
    at, end = every["start"].min().to_period("M").to_timestamp() + pd.DateOffset(months=2), every["start"].max()
    while True:
        split = at + pd.DateOffset(months=tune)
        stop = split + pd.DateOffset(months=test)
        if split + pd.DateOffset(months=1) > end:
            break
        past = every[(every["start"] >= at) & (every["end"] < split)].groupby("setting")["net"].agg(["mean", "size"])
        past = past[past["size"] >= MIN_TRADES]
        ahead = every[(every["start"] >= split) & (every["start"] < stop)]
        if len(past) and len(ahead):
            pick = past["mean"].idxmax()
            mine, means = ahead[ahead["setting"] == pick], ahead.groupby("setting")["net"].mean()
            if len(mine):
                unseen.append(mine)
                folds.append({"from": split.date(), "setting": " · ".join(grid[pick]), "tuned": past["mean"][pick],
                              "unseen": mine["net"].mean(), "trades": len(mine),
                              "rank": 100 * (means < means[pick]).sum() / max(len(means) - 1, 1)})
        at += pd.DateOffset(months=test)
    return pd.concat(unseen), folds


def likely(x: pd.DataFrame, column: str) -> tuple[float, float]:
    """The 95% range of the average, redrawing whole months (trades of the same weeks move together)."""
    g = x.groupby(x["start"].dt.to_period("M"))[column].agg(["sum", "size"]).to_numpy()
    draw = np.random.default_rng(1).integers(0, len(g), (5000, len(g)))
    means = g[draw, 0].sum(axis=1) / g[draw, 1].sum(axis=1)
    return tuple(np.percentile(means, [2.5, 97.5]))


def line(name: str, x: pd.DataFrame) -> str:
    won, lost = x.loc[x["net"] > 0, "net"].sum(), -x.loc[x["net"] <= 0, "net"].sum()
    (a, b), (p, q) = likely(x, "net"), likely(x, "beat")
    return (f"  {name:32s} {len(x):6d} trades  net {x['net'].mean():+.2f}% ({a:+.2f} to {b:+.2f})  won "
            f"{100 * (x['net'] > 0).mean():.0f}%  profit factor {won / lost:.2f}  beat {x['beat'].mean():+.2f}% "
            f"({p:+.2f} to {q:+.2f})")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    logging.disable(logging.WARNING)  # Streamlit's, about running without its server
    candles = load()
    print(f"{len(candles)} stocks; costs {COST:.2f}% a round trip")
    for name, (minutes, tune, test) in FRAMES.items():
        every = all_trades(candles, minutes)
        unseen, folds = walk(every, tune, test)
        f = pd.DataFrame(folds)
        same = every[(every["start"] >= unseen["start"].min())]
        print(f"\n=== {name}: tuned on {tune} months, tested on the next {test}, {len(f)} times; unseen "
              f"{unseen['start'].min():%b %Y} - {unseen['start'].max():%b %Y}")
        print(f"  Average of the folds: tuned {f['tuned'].mean():+.2f}% -> unseen {f['unseen'].mean():+.2f}% a trade; "
              f"unseen above 0 in {(f['unseen'] > 0).sum()} of {len(f)}; rank of the pick {f['rank'].mean():.0f} (50 = chance)")
        print(line("Walk-forward (unseen)", unseen))
        print(line("All 24 settings, same months", same))
        for trigger in ("either", "rsi60", "both"):
            print(line(f"Trigger: {trigger}", same[same["setting"].isin(
                [k for k, g in enumerate(GRID) if g[0] == trigger])]))
        best = same.groupby("setting")["net"].mean().idxmax()
        print(line("Best in hindsight", same[same["setting"] == best]), "|", " · ".join(GRID[best]))
        years = unseen.groupby(unseen["start"].dt.year)["net"].agg(["mean", "size"])
        print("  By year:", ", ".join(f"{y} {r['mean']:+.2f}% ({r['size']:.0f})" for y, r in years.iterrows()))
        print("  Picked:", f["setting"].value_counts().head(4).to_dict())


if __name__ == "__main__":
    main()
