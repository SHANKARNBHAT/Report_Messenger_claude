"""RSI 14 and SMA 14 of RSI on 2H and 4H candles at the start of each RSI Daily signal's entry day."""
import json, pickle, sys, time
from pathlib import Path
import pandas as pd
sys.path.insert(0, r"C:/Users/shank/Report_Messenger_claude")
import dhan_data as dd

D = Path(__file__).parent
ids = json.loads(Path(r"C:/Users/shank/Report_Messenger_claude/strike_steps.json").read_text(encoding="utf-8"))["ids"]
t = json.load(open(D / "2026-11.json", encoding="utf-8")) + json.load(open(D / "2026-12.json", encoding="utf-8"))
d = pd.DataFrame([x for x in t if x.get("system") == "RSI Weekly" and x.get("net") is not None])
d["entry_d"] = pd.to_datetime(d.entry_time, unit="ms", utc=True).dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
d["sig_time"] = d.first_seen.map(lambda f: (f or {}).get("time"))
d["pct"] = d.net / (d.entry * d.qty) * 100

cache = D / "bars15w.pkl"
bars = pickle.load(open(cache, "rb")) if cache.exists() else {}
for sym in sorted(set(d.symbol)):
    if sym in bars:
        continue
    got = []
    for a, b in (("2026-07-20 09:15:00", "2026-10-15 15:30:00"), ("2026-10-15 09:15:00", "2026-12-26 15:30:00")):
        for attempt in range(3):
            try:
                data = dd.post("/charts/intraday", {"securityId": str(ids[sym]), "exchangeSegment": "NSE_EQ",
                                                    "instrument": "EQUITY", "interval": "15", "oi": False,
                                                    "fromDate": a, "toDate": b})
                got += dd._bars(data); break
            except Exception as e:
                print(sym, e); time.sleep(3)
        time.sleep(0.3)
    bars[sym] = got
    print(sym, len(got))
pickle.dump(bars, open(cache, "wb"))


def frames(sym):
    b = pd.DataFrame(bars[sym], columns=["t", "o", "h", "l", "c", "v"][:len(bars[sym][0])])
    b["dt"] = pd.to_datetime(b.t, unit="s", utc=True).dt.tz_convert("Asia/Kolkata").dt.tz_localize(None)
    b = b.drop_duplicates("dt").sort_values("dt")
    clock = b.dt.dt.hour * 60 + b.dt.dt.minute
    out = {}
    for tf, minutes in (("2H", 120), ("4H", 240)):
        slot = ((clock - 555) // minutes).clip(upper=359 // minutes)
        key = b.dt.dt.normalize() + pd.to_timedelta(slot * minutes + 555, unit="m")
        c = b.groupby(key).c.last()
        diff = c.diff()
        up = diff.clip(lower=0).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
        dn = (-diff.clip(upper=0)).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
        rsi = 100 - 100 / (1 + up / dn)
        out[tf] = pd.DataFrame({"rsi": rsi, "sma": rsi.rolling(14).mean()})
    return out


F = {s: frames(s) for s in set(d.symbol) if bars.get(s)}
rows = []
for (sym, side, sig), g in d.groupby(["symbol", "side", "sig_time"]):
    day = g.entry_d.min().normalize()
    rec = {"Stock": sym, "Side": side, "Entry day": day.date(), "Entry": g.entry.iloc[0],
           "Net ₹ (3 styles)": round(g.net.sum()), "Avg % / trade": round(g.pct.mean(), 2),
           "Trail net ₹": round(g[g["style"] == "trail"].net.sum()) if (g["style"] == "trail").any() else None,
           "Won": g.net.sum() > 0}
    for tf in ("2H", "4H"):
        f = F.get(sym, {}).get(tf)
        prev = f[f.index < day + pd.Timedelta(minutes=555)].iloc[-1] if f is not None else None
        rec[f"{tf} RSI"] = round(prev.rsi, 1) if prev is not None else None
        rec[f"{tf} SMA RSI"] = round(prev.sma, 1) if prev is not None else None
    rows.append(rec)
r = pd.DataFrame(rows).sort_values(["Entry day", "Stock"])
r.to_pickle(D / "weekly_rsi.pkl")
print(r.to_string(index=False))
