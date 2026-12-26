"""5-year test of the open-time filters found on the RSI Daily paper trades (26 Dec 2026).

RSI Daily replayed by walk_forward_auto (current settings: live signal, SL / target / trail, 30m RSI exit, expiry),
each trade tagged with the 2H / 4H / Daily RSI 14, SMA 14 of RSI and close vs SMA 20 / 50 at the entry day's open
(the last finished candle of the day before). Then the rules, buys and sells apart, net % after costs and vs the
average stock ("beat"), by year.
"""
from __future__ import annotations

import logging
import math
from itertools import product
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, r"C:/Users/shank/Report_Messenger_claude")
import trigger_marks as tm
import walk_forward as wf
import walk_forward_auto as wfa

HERE = Path(__file__).parent
K = wfa.CURRENT
_, SL, (TP, TRAIL), RSI_EXIT = wfa.GRID[K]


def ind(close: pd.Series) -> pd.DataFrame:
    r = tm.rsi(close)
    return pd.DataFrame({"rsi": r, "srsi": r.rolling(14).mean(),
                         "v20": (close / close.rolling(20).mean() - 1) * 100,
                         "v50": (close / close.rolling(50).mean() - 1) * 100})


def features(f: pd.DataFrame) -> pd.DataFrame:
    """Per day index: the readings at that day's open."""
    out = []
    for tf, m in (("2H", 120), ("4H", 240)):
        key = f["day"] * 100 + np.minimum((f["clock"] - 555) // m, 359 // m)
        g = f.groupby(key).agg(c=("c", "last"), day=("day", "first"))
        x = ind(g["c"]).groupby(g["day"].to_numpy()).last().shift()  # end of the day before
        out.append(x.add_prefix(f"{tf} "))
    d = f.groupby("day")["c"].last()
    out.append(ind(d).shift().add_prefix("D "))
    return pd.concat(out, axis=1)


def risk(b, e, long, sl):
    """The SL's distance from the entry, % (leave's stop: the last 2H candle's low / high, or sl % if further)."""
    entry = b["o"][e]
    if long:
        stop = min(entry * (1 - sl / 100), b["low2h"][e])
        return 100 * (entry - stop) / entry
    stop = max(entry * (1 + sl / 100), b["high2h"][e])
    return 100 * (stop - entry) / entry


def one(job):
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
    tr = pd.concat([daily["h"] - daily["l"], (daily["h"] - before).abs(), (daily["l"] - before).abs()], axis=1).max(axis=1)
    atr = tr.rolling(14).mean().shift()
    gapped = ((daily["o"] - before).abs() > atr).to_numpy()[day]
    two = pd.factorize(f["day"] * 100 + np.minimum((f["clock"] - 555) // 120, 2))[0]
    g2 = f.groupby(two).agg(h=("h", "max"), l=("l", "min")).shift()
    half = pd.factorize(f["day"] * 100 + (f["clock"] - 555) // 30)[0]
    end30 = np.r_[half[1:] != half[:-1], True]
    value = tm.rsi(f["c"][end30]).rolling(14).mean()
    unique = list(dict.fromkeys(days))
    ends = wfa.expiries(unique)
    last_bar = {d: i for i, (d, m) in enumerate(zip(days, clock)) if m < 915}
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
    feat = features(f)
    t, out = f["t"].to_numpy(), []
    bull, bear, finished = wfa.running(f, "D", 1440)
    for long, hits in ((True, bull), (False, bear)):
        free, done_day = 0, -1
        for i in np.flatnonzero(hits).tolist():
            e = i + 1
            if (e >= len(f) or e < free or day[e] == done_day or clock[e] >= 900 or gapped[e]
                    or math.isnan(b["atr"][e]) or day[e] != day[i]):
                continue
            x, entry, price, why = wfa.leave(b, e, long, SL, TP, TRAIL, RSI_EXIT)
            out.append(("now", long, t[e], t[min(x + 1, len(f) - 1)], 100 * (price / entry - 1) * (1 if long else -1), why,
                        risk(b, e, long, SL), *feat.loc[day[e]].tolist()))
            free, done_day = x + 1, day[e]
    # Refined: after the Daily signal (that day or the next 2), the first finished 2H / 4H candle with RSI past its
    # SMA and the close past its SMA 20; in at the next candle's open, SL at the last 2H candle's low (high), no minimum.
    for tf, m in (("2H", 120), ("4H", 240)):
        key = (f["day"] * 100 + np.minimum((f["clock"] - 555) // m, 359 // m)).to_numpy()
        endbar = np.flatnonzero(np.r_[key[1:] != key[:-1], True])
        c = f["c"].to_numpy()[endbar]
        x_ = ind(pd.Series(c))
        up = ((x_["rsi"] > x_["srsi"]) & (x_["v20"] > 0)).to_numpy()
        dn = ((x_["rsi"] < x_["srsi"]) & (x_["v20"] < 0)).to_numpy()
        for long, hits, ok in ((True, bull, up), (False, bear, dn)):
            free, done_day = 0, -1
            for i in np.flatnonzero(hits).tolist():
                if day[i] == done_day or i < free:
                    continue
                k = np.searchsorted(endbar, i)
                while k < len(endbar) and day[endbar[k]] <= day[i] + 2 and not ok[k]:
                    k += 1
                if k >= len(endbar) or day[endbar[k]] > day[i] + 2:
                    done_day = day[i]
                    continue
                e = endbar[k] + 1
                if e >= len(f) or clock[e] >= 900 or e < free or math.isnan(b["atr"][e]):
                    done_day = day[i]
                    continue
                x, entry, price, why = wfa.leave(b, e, long, 0.0001, TP, TRAIL, RSI_EXIT)
                out.append((f"{tf} trigger", long, t[e], t[min(x + 1, len(f) - 1)],
                            100 * (price / entry - 1) * (1 if long else -1), why, risk(b, e, long, 0.0001),
                            *feat.loc[day[i]].tolist()))
                free, done_day = x + 1, day[i]
    return stock, pd.Series(f["o"].to_numpy(), index=t), out, list(feat.columns)


def every_trade() -> pd.DataFrame:
    rows, opens, cols = [], {}, None
    with ProcessPoolExecutor(6) as pool:
        for res in pool.map(one, wf.load(15).items()):
            if res[1] is None:
                continue
            stock, series, got, cols = res
            opens[stock] = series
            rows += [(stock, *r) for r in got]
    out = pd.DataFrame(rows, columns=["stock", "entry", "long", "start", "end", "gross", "why", "risk", *cols])
    prices = pd.DataFrame(opens).sort_index().ffill()
    place = pd.Series(range(len(prices)), index=prices.index)
    values = prices.to_numpy(dtype=np.float32)
    a, z = out["start"].map(place).to_numpy(), out["end"].map(place).to_numpy()
    market = np.concatenate([100 * (np.nanmean(values[z[i:i + 5000]] / values[a[i:i + 5000]], axis=1) - 1)
                             for i in range(0, len(out), 5000)])
    out["net"] = out["gross"] - wf.COST
    out["beat"] = out["net"] - market * np.where(out["long"], 1, -1)
    for k in ("start", "end"):
        out[k] = pd.to_datetime(out[k], unit="s", utc=True).dt.tz_convert(tm.IST).dt.tz_localize(None)
    return out


RULES = {  # name: (long?, mask)
    "BUY all": (True, lambda x: x["D rsi"].notna()),
    "BUY avoid: 4H RSI 40-60 + 4H close>SMA50 + 4H RSI<SMA": (True, lambda x: x["4H rsi"].between(40, 60) & (x["4H v50"] > 0) & (x["4H rsi"] < x["4H srsi"])),
    "BUY without the avoid pattern": (True, lambda x: ~(x["4H rsi"].between(40, 60) & (x["4H v50"] > 0) & (x["4H rsi"] < x["4H srsi"]))),
    "BUY good: 4H RSI>SMA + Daily RSI 40-60": (True, lambda x: (x["4H rsi"] > x["4H srsi"]) & x["D rsi"].between(40, 60)),
    "BUY good: 4H close<SMA50 + Daily close>SMA50": (True, lambda x: (x["4H v50"] < 0) & (x["D v50"] > 0)),
    "BUY good: 4H RSI>SMA + 4H close>SMA20": (True, lambda x: (x["4H rsi"] > x["4H srsi"]) & (x["4H v20"] > 0)),
    "BUY 4H RSI>SMA": (True, lambda x: x["4H rsi"] > x["4H srsi"]),
    "BUY 4H RSI<SMA": (True, lambda x: x["4H rsi"] < x["4H srsi"]),
    "SELL all": (False, lambda x: x["D rsi"].notna()),
    "SELL good: 4H RSI 40-60 + 2H RSI<SMA": (False, lambda x: x["4H rsi"].between(40, 60) & (x["2H rsi"] < x["2H srsi"])),
    "SELL good: Daily close>SMA20 + 2H RSI<SMA": (False, lambda x: (x["D v20"] > 0) & (x["2H rsi"] < x["2H srsi"])),
    "SELL avoid: 2H close<SMA50 + 4H close<SMA50": (False, lambda x: (x["2H v50"] < 0) & (x["4H v50"] < 0)),
    "SELL avoid: any of 2H/4H/Daily RSI < 40": (False, lambda x: (x["2H rsi"] < 40) | (x["4H rsi"] < 40) | (x["D rsi"] < 40)),
    "SELL without either avoid pattern": (False, lambda x: ~((x["2H v50"] < 0) & (x["4H v50"] < 0)) & ~((x["2H rsi"] < 40) | (x["4H rsi"] < 40) | (x["D rsi"] < 40))),
}


def report(t: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (name, (long, rule)), style in product(RULES.items(), ("now", "2H trigger", "4H trigger")):
        g = t[(t["entry"] == style) & (t["long"] == long) & rule(t).fillna(False)]
        if g.empty:
            continue
        y = g.groupby(g["start"].dt.year)["beat"].mean()
        rows.append({"rule": name, "entry": style, "trades": len(g), "SL %": round(g["risk"].median(), 2),
                     "net per 1% risk": round((g["net"] / g["risk"].clip(lower=0.3)).mean(), 3), "win %": round((g["net"] > 0).mean() * 100),
                     "net % / trade": round(g["net"].mean(), 2), "beat avg stock %": round(g["beat"].mean(), 2),
                     "years beating": f"{(y > 0).sum()}/{len(y)}",
                     **{str(k): round(v, 2) for k, v in y.items()}})
    return pd.DataFrame(rows)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    logging.disable(logging.WARNING)
    cache = HERE / "trades5y.pkl"
    t = pd.read_pickle(cache) if cache.exists() else every_trade()
    t.to_pickle(cache)
    print(f"{(t['entry'] == 'now').sum()} RSI Daily trades, {t['stock'].nunique()} stocks, {t['start'].min():%b %Y} - {t['start'].max():%b %Y}; "
          f"costs {wf.COST:.2f}% a trade. 'beat' = net minus the average F&O stock over the same time (by year below).")
    r = report(t)
    pd.set_option("display.width", 250)
    print(r.to_string(index=False))
    r.to_pickle(HERE / "rules5y.pkl")
