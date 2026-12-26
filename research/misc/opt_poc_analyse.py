"""Does an option's premium move once it crosses its own month-to-date POC?  BANKNIFTY monthly CE/PE, 15m bars.
Contracts rebuilt from Dhan rolling-option bars (each bar's real strike). M POC as option_vp: 1st of the month up to
the previous candle, 50 rows, volume spread over each bar's range."""
import json, sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import volume_profile as vp

IST = __import__("dhan_data").IST
CACHE = Path(__file__).with_name("opt_poc_cache")
ROWS, TICK = 50, 0.05
START = None  # first month tested, e.g. "2026-01"
LINES = {"POC": ("POC", 1.0), "VAH": ("VAH", 1.0), "VAL": ("VAL", 1.0),
         "POC +10%": ("POC", 1.1), "POC -10%": ("POC", 0.9)}  # name -> (level, multiplier); the +-10% lines are made up


def last_weekday(y, m, wd):
    d = (date(y, m, 1) + pd.offsets.MonthEnd(0)).date()
    while d.weekday() != wd:
        d -= timedelta(days=1)
    return d


def expiry_of(day: date) -> date:
    """The current monthly BANKNIFTY expiry on `day`: last Thursday, last Tuesday from Sep 2025."""
    y, m = day.year, day.month
    for _ in range(2):
        e = last_weekday(y, m, 1 if (y, m) >= (2025, 9) else 3)
        if day <= e:
            return e
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    raise ValueError(day)


def load() -> pd.DataFrame:
    rows = []
    for f in CACHE.glob("*.json"):
        day, k, side = f.stem.split("_")
        d = json.loads(f.read_text())
        if not d or not d.get("timestamp"):
            continue
        for t, o, h, l, c, v, s, sp in zip(d["timestamp"], d["open"], d["high"], d["low"], d["close"], d["volume"],
                                           d["strike"], d["spot"]):
            rows.append((int(t), side, float(s), int(k), o, h, l, c, v or 0, sp))
    df = pd.DataFrame(rows, columns=["t", "side", "strike", "k", "open", "high", "low", "close", "volume", "spot"])
    df["dt"] = pd.to_datetime(df["t"], unit="s", utc=True).dt.tz_convert(IST)
    df["day"] = df["dt"].dt.date
    df["expiry"] = df["day"].map(expiry_of)
    df = df.drop_duplicates(["t", "side", "strike", "expiry"]).sort_values("t")
    return df


def poc(bars: pd.DataFrame):
    b = bars[bars["volume"] > 0]
    if b.empty:
        return None
    high, low, vol = b["high"].to_numpy(float), b["low"].to_numpy(float), b["volume"].to_numpy(float)
    step = max(round((high.max() - low.min()) / ROWS / TICK) * TICK, TICK)
    edges, bins = vp.profile(high, low, vol, step)
    i, bottom, top = vp.value_area(bins)
    return {"POC": float(edges[i] + edges[i + 1]) / 2, "VAH": float(edges[top + 1]), "VAL": float(edges[bottom])}


def events(df: pd.DataFrame) -> pd.DataFrame:
    out = []
    for (side, strike, expiry), g in df.groupby(["side", "strike", "expiry"]):
        g = g.reset_index(drop=True)
        g["month"] = g["dt"].dt.tz_localize(None).dt.to_period("M")
        g = g[g["day"] <= expiry]
        for month, m in g.groupby("month"):
            if START and month < pd.Period(START, "M"):
                continue  # a month whose profile would start part-way (the download starts on 22 Dec 2025)
            m = m.reset_index(drop=True)
            days = sorted(m["day"].unique())
            if len(days) < 3:
                continue
            # profile updated once per candle would be slow: update per day (start of day = up to yesterday),
            # plus the bars of today before the candle -> do it per candle but on numpy, fine for ~ few hundred bars
            for i in range(1, len(m)):
                if m.loc[i, "day"] < days[2]:  # at least 2 earlier days in the profile
                    continue
                prev, cur = m.loc[i - 1], m.loc[i]
                if cur["t"] - prev["t"] > 15 * 60 and prev["day"] == cur["day"]:
                    continue  # a gap: the contract left the ATM±8 window
                level0 = poc(m.iloc[:i])
                if level0 is None:
                    continue
                today = m[(m["day"] == cur["day"]) & (m.index > i)]
                c = cur["close"]
                eod = today[today["dt"].dt.time <= datetime.strptime("15:15", "%H:%M").time()]
                fwd2 = today.head(8)
                for name, (base, mult) in LINES.items():
                    level = level0[base] * mult
                    up = prev["close"] <= level < c
                    down = prev["close"] >= level > c
                    rec = None
                    if up or down:
                        rec = dict(kind=name, dir="above" if up else "below")
                    out.append(dict(side=side, strike=strike, expiry=expiry, t=cur["t"], day=cur["day"], k=cur["k"],
                                    close=c, level=level, line=name, cross=(rec or {}).get("dir", "none"),
                                    dte=(expiry - cur["day"]).days, eod_bars=len(eod),
                                    eod_ret=(eod["close"].iloc[-1] / c - 1) if len(eod) else np.nan,
                                    eod_max=(eod["high"].max() / c - 1) if len(eod) else np.nan,
                                    eod_min=(eod["low"].min() / c - 1) if len(eod) else np.nan,
                                    h2_ret=(fwd2["close"].iloc[-1] / c - 1) if len(fwd2) else np.nan,
                                    h2_max=(fwd2["high"].max() / c - 1) if len(fwd2) else np.nan,
                                    h2_min=(fwd2["low"].min() / c - 1) if len(fwd2) else np.nan))
                    if name != "POC" and not (up or down):
                        out.pop()  # baseline rows: keep only the POC line's (one per candle)
    return pd.DataFrame(out)


if __name__ == "__main__":
    df = load()
    print("bars", len(df), "days", df["day"].nunique(), df["day"].min(), df["day"].max())
    ev = events(df)
    ev.to_pickle(Path(__file__).with_name("opt_poc_events.pkl"))
    print(len(ev))
