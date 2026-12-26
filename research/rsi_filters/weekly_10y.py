"""Weekly RSI signals (trigger_marks.weekly_strategy, first week of each run) on ~11 years of Dhan daily candles,
entered at the next week's first open; result after 10 and 20 trading days (after costs, and vs the average F&O stock
over the same days), split by the Daily readings at entry (the day before's close): Daily RSI 14, its SMA 14, close
vs SMA 20 / 50. Is there a Daily -> Weekly link like the 4H -> Daily one?"""
from __future__ import annotations

import itertools
import json
import pickle
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, r"C:/Users/shank/Report_Messenger_claude")
import dhan_data as dd
import trigger_marks as tm
import walk_forward as wf

HERE = Path(__file__).parent
ids = json.loads(Path(r"C:/Users/shank/Report_Messenger_claude/strike_steps.json").read_text(encoding="utf-8"))["ids"]
cache = HERE / "daily11y.pkl"
bars = pickle.load(open(cache, "rb")) if cache.exists() else {}
for sym, sid in ids.items():
    if sym not in bars:
        for attempt in range(3):
            try:
                bars[sym] = dd.daily_candles(int(sid), days=4000); break
            except Exception as e:
                print(sym, e); time.sleep(3)
        time.sleep(0.25)
pickle.dump(bars, open(cache, "wb"))

frames, closes, opens = {}, {}, {}
for sym, b in bars.items():
    if not b or len(b) < 1100:
        continue
    f = tm.to_frame(b)
    f.index = pd.to_datetime(f["t"], unit="s", utc=True).dt.tz_convert(tm.IST).dt.normalize().dt.tz_localize(None)
    f = f[~f.index.duplicated(keep="last")]
    gap = (f["o"] / f["c"].shift()).fillna(1.0)
    later = gap.where(gap < 1 - wf.SPLIT_GAP, 1.0)[::-1].cumprod()[::-1].shift(-1, fill_value=1.0)  # unadjusted splits
    f[["o", "h", "l", "c"]] = f[["o", "h", "l", "c"]].mul(later, axis=0)
    frames[sym] = f
    closes[sym], opens[sym] = f["c"], f["o"]
C = pd.DataFrame(closes).sort_index()
O = pd.DataFrame(opens).sort_index().reindex(C.index)
days = C.index

rows = []
for sym, f in frames.items():
    weeks, wk_of_day = tm.weekly(f.reset_index(drop=True))
    rsi = tm.rsi(f["c"])
    d = pd.DataFrame({"rsi": rsi, "srsi": rsi.rolling(14).mean(),
                      "v20": (f["c"] / f["c"].rolling(20).mean() - 1) * 100,
                      "v50": (f["c"] / f["c"].rolling(50).mean() - 1) * 100}, index=f.index)
    wk = wk_of_day.to_numpy()
    for long in (True, False):
        hits = tm.first_of_runs(tm.weekly_strategy(weeks, long))
        for w in np.flatnonzero(hits.to_numpy()):
            nxt = np.flatnonzero(wk == w + 1)
            if not len(nxt):
                continue
            e = nxt[0]  # the next week's first day
            entry_day = f.index[e]
            pos = days.get_loc(entry_day)
            rec = {"stock": sym, "long": long, "entry day": entry_day, **d.iloc[e - 1].add_prefix("D ").to_dict()}
            entry = f["o"].iloc[e]
            for n in (10, 20):
                if pos + n >= len(days):
                    rec[f"net {n}d"] = rec[f"beat {n}d"] = np.nan
                    continue
                exit_ = C[sym].iloc[pos + n - 1]
                mine = (exit_ / entry - 1) * 100 * (1 if long else -1) - wf.COST
                market = np.nanmean(C.iloc[pos + n - 1] / O.iloc[pos] - 1) * 100 * (1 if long else -1)
                rec[f"net {n}d"], rec[f"beat {n}d"] = mine, mine - market
            rows.append(rec)
t = pd.DataFrame(rows).dropna(subset=["D srsi", "net 10d"]).sort_values("entry day").reset_index(drop=True)
t.to_pickle(HERE / "weekly_trades.pkl")
print(f"{len(t)} Weekly RSI signals, {t['stock'].nunique()} stocks, {t['entry day'].min():%b %Y} - "
      f"{t['entry day'].max():%b %Y} (buys {t['long'].sum()}, sells {(~t['long']).sum()}); costs {wf.COST:.2f}%")

cond = {"Daily RSI>SMA": t["D rsi"] > t["D srsi"], "Daily RSI<SMA": t["D rsi"] < t["D srsi"],
        "Daily RSI<40": t["D rsi"] < 40, "Daily RSI 40-60": t["D rsi"].between(40, 60),
        "Daily RSI 60-70": t["D rsi"].between(60, 70), "Daily RSI>70": t["D rsi"] > 70,
        "Daily SMA RSI<50": t["D srsi"] < 50, "Daily SMA RSI 50-60": t["D srsi"].between(50, 60),
        "Daily SMA RSI>60": t["D srsi"] > 60,
        "Daily close>SMA20": t["D v20"] > 0, "Daily close<SMA20": t["D v20"] < 0,
        "Daily close>SMA50": t["D v50"] > 0, "Daily close<SMA50": t["D v50"] < 0,
        "Daily close >8% above SMA20": t["D v20"] > 8, "Daily close >8% below SMA20": t["D v20"] < -8}
cond = pd.DataFrame(cond)


def line(g):
    y = g.groupby(g["entry day"].dt.year)["beat 20d"].mean()
    return {"signals": len(g), "win % (20d)": round((g["net 20d"] > 0).mean() * 100),
            "net 10d %": round(g["net 10d"].mean(), 2), "net 20d %": round(g["net 20d"].mean(), 2),
            "beat 20d %": round(g["beat 20d"].mean(), 2), "years beating": f"{(y > 0).sum()}/{len(y)}"}


out = []
for long in (True, False):
    m = t["long"] == long
    side = "BUY" if long else "SELL"
    out.append({"side": side, "conditions": "ALL", **line(t[m])})
    for k in (1, 2):
        for combo in itertools.combinations(cond.columns, k):
            mask = m & cond[list(combo)].all(axis=1)
            if mask.sum() >= 40 and mask.sum() < m.sum():
                out.append({"side": side, "conditions": " + ".join(combo), **line(t[mask])})
o = pd.DataFrame(out).drop_duplicates(subset=["side", "signals", "net 20d %"])
o.to_pickle(HERE / "weekly_rules.pkl")
pd.set_option("display.width", 250)
for side in ("BUY", "SELL"):
    s = o[o.side == side]
    print(f"\n===== {side}")
    print(s.iloc[:1].to_string(index=False))
    print("Single conditions:")
    print(s[~s.conditions.str.contains(r"\+") & (s.conditions != "ALL")].sort_values("beat 20d %", ascending=False).to_string(index=False))
    print("Best pairs by beat (40+ signals):")
    print(s[s.conditions.str.contains(r"\+")].sort_values("beat 20d %", ascending=False).head(8).to_string(index=False))
    print("Worst pairs:")
    print(s[s.conditions.str.contains(r"\+")].sort_values("beat 20d %").head(5).to_string(index=False))
