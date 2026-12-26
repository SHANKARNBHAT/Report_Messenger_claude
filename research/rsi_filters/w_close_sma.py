import json, pickle, sys, time
from pathlib import Path
import pandas as pd
sys.path.insert(0, r"C:/Users/shank/Report_Messenger_claude")
import dhan_data as dd
D = Path(__file__).parent
ids = json.loads(Path(r"C:/Users/shank/Report_Messenger_claude/strike_steps.json").read_text(encoding="utf-8"))["ids"]
r = pd.read_pickle(D / "weekly_rsi.pkl")
bars15 = pickle.load(open(D / "bars15w.pkl", "rb"))
dcache = D / "daily.pkl"
daily = pickle.load(open(dcache, "rb")) if dcache.exists() else {}
for sym in sorted(set(r.Stock)):
    if sym in ids and sym not in daily:
        daily[sym] = dd.daily_candles(int(ids[sym]), days=420); time.sleep(0.25)
pickle.dump(daily, open(dcache, "wb"))

def closes(sym):
    out = {}
    if bars15.get(sym):
        b = pd.DataFrame(bars15[sym]).iloc[:, [0, 4]]; b.columns = ["t", "c"]
        b["dt"] = pd.to_datetime(b.t, unit="s", utc=True).dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
        b = b.drop_duplicates("dt").sort_values("dt")
        clock = b.dt.dt.hour * 60 + b.dt.dt.minute
        for tf, m in (("2H", 120), ("4H", 240)):
            slot = ((clock - 555) // m).clip(upper=359 // m)
            out[tf] = b.groupby(b.dt.dt.normalize() + pd.to_timedelta(slot * m + 555, unit="m")).c.last()
    if daily.get(sym):
        b = pd.DataFrame(daily[sym]).iloc[:, [0, 4]]; b.columns = ["t", "c"]
        b.index = pd.to_datetime(b.t, unit="s", utc=True).dt.tz_convert("Asia/Kolkata").dt.normalize().dt.tz_localize(None)
        out["Daily"] = b.c[~b.index.duplicated(keep="last")]
    return out
C = {s: closes(s) for s in set(r.Stock)}
for tf in ("2H", "4H", "Daily"):
    for n in (20, 50):
        vals = []
        for _, x in r.iterrows():
            c = C[x.Stock].get(tf)
            if c is None: vals.append(None); continue
            cut = pd.Timestamp(x["Entry day"]) + (pd.Timedelta(minutes=555) if tf != "Daily" else pd.Timedelta(0))
            c = c[c.index < cut]
            sma = c.rolling(n).mean()
            vals.append(round((c.iloc[-1] / sma.iloc[-1] - 1) * 100, 2) if len(c) >= n else None)
        r[f"{tf} close vs SMA{n} %"] = vals
r.to_pickle(D / "weekly_rsi.pkl")
for c in ("2H", "4H", "Daily"):
    r[f"{c} RSI above SMA"] = (r[f"{c} RSI"] > r[f"{c} SMA RSI"]).where(r[f"{c} RSI"].notna())
r.to_excel(r"C:/Users/shank/Desktop/RSI Weekly signals - lower TF readings at open 26 Dec 2026.xlsx", index=False)

def s(g): return pd.Series({"n": len(g), "won": int(g.Won.sum()), "win%": round(g.Won.mean() * 100), "net": int(g["Net ₹ (3 styles)"].sum())})
x = r.dropna(subset=["2H close vs SMA20 %"])
for side in ("BUY", "SELL"):
    y = x[x.Side == side]; print("\n=====", side, len(y))
    cols = [c for c in r.columns if "close vs" in c]
    print("winners avg:", y[y.Won][cols].mean().round(2).to_dict()); print("losers  avg:", y[~y.Won][cols].mean().round(2).to_dict())
    for c in cols:
        above = y[c] > 0
        print(f"{c:24} above: {s(y[above]).to_dict()}   below: {s(y[~above]).to_dict()}")
    # combined: 4H RSI > SMA and 2H close above SMA20 etc
    a = (y["4H RSI"] > y["4H SMA RSI"])
    for c in ("2H close vs SMA20 %", "4H close vs SMA20 %"):
        both = a & (y[c] > 0)
        print(f"4H RSI>SMA AND {c}>0: {s(y[both]).to_dict()}  rest: {s(y[~both]).to_dict()}")
