import json, sys, time
from pathlib import Path
import pandas as pd
sys.path.insert(0, r"C:/Users/shank/Report_Messenger_claude")
import dhan_data as dd
D = Path(__file__).parent
ids = json.loads(Path(r"C:/Users/shank/Report_Messenger_claude/strike_steps.json").read_text(encoding="utf-8"))["ids"]
r = pd.read_pickle(D / "weekly_rsi.pkl")
daily = {}
for sym in sorted(set(r.Stock)):
    if sym not in ids:
        continue
    bars = dd.daily_candles(int(ids[sym]), days=420)
    b = pd.DataFrame(bars).iloc[:, [0, 4]]; b.columns = ["t", "c"]
    b.index = pd.to_datetime(b.t, unit="s", utc=True).dt.tz_convert("Asia/Kolkata").dt.normalize().dt.tz_localize(None)
    c = b.c[~b.index.duplicated(keep="last")]
    diff = c.diff()
    up = diff.clip(lower=0).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    dn = (-diff.clip(upper=0)).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    rsi = 100 - 100 / (1 + up / dn)
    daily[sym] = pd.DataFrame({"rsi": rsi, "sma": rsi.rolling(14).mean()})
    time.sleep(0.25)
def at_open(row, col):
    f = daily.get(row.Stock)
    if f is None: return None
    prev = f[f.index < pd.Timestamp(row["Entry day"])]
    return round(prev[col].iloc[-1], 1) if len(prev) else None
r["Daily RSI"] = r.apply(lambda x: at_open(x, "rsi"), axis=1)
r["Daily SMA RSI"] = r.apply(lambda x: at_open(x, "sma"), axis=1)
r.to_pickle(D / "weekly_rsi.pkl")
for c in ("2H", "4H", "Daily"):
    r[f"{c} RSI above SMA"] = (r[f"{c} RSI"] > r[f"{c} SMA RSI"]).where(r[f"{c} RSI"].notna())
cols = ["Stock", "Side", "Entry day", "Entry", "Net ₹ (3 styles)", "Avg % / trade", "Trail net ₹", "Won",
        "2H RSI", "2H SMA RSI", "4H RSI", "4H SMA RSI", "Daily RSI", "Daily SMA RSI",
        "2H RSI above SMA", "4H RSI above SMA", "Daily RSI above SMA"]
r[cols].to_excel(r"C:/Users/shank/Desktop/RSI Weekly signals - lower TF readings at open 26 Dec 2026.xlsx", index=False)
x = r.dropna(subset=["Daily RSI"])
def s(g): return pd.Series({"n": len(g), "won": int(g.Won.sum()), "win%": round(g.Won.mean() * 100), "net": int(g["Net ₹ (3 styles)"].sum())})
for side in ("BUY", "SELL"):
    y = x[x.Side == side]; print("=====", side, len(y))
    print("winners:", y[y.Won][["Daily RSI", "Daily SMA RSI"]].mean().round(1).to_dict(), " losers:", y[~y.Won][["Daily RSI", "Daily SMA RSI"]].mean().round(1).to_dict())
    for col in ("Daily RSI", "Daily SMA RSI"):
        print(col); print(y.groupby(pd.cut(y[col], [0, 40, 50, 60, 70, 100]), observed=True).apply(s, include_groups=False).to_string())
    print("Daily RSI above SMA"); print(y.groupby("Daily RSI above SMA").apply(s, include_groups=False).to_string())
print(r[["Stock", "Side", "Entry day", "Won", "Daily RSI", "Daily SMA RSI"]].head(12).to_string(index=False))
