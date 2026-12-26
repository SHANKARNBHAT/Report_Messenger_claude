"""Every pair / triple of yes/no conditions at the day's open: win rate, net, and whether it holds in both halves."""
import itertools
from pathlib import Path
import pandas as pd
D = Path(__file__).parent
r = pd.read_pickle(D / "weekly_rsi.pkl").dropna(subset=["2H RSI", "Daily RSI", "2H close vs SMA20 %"]).sort_values("Entry day").reset_index(drop=True)
net = "Net ₹ (3 styles)"
cond = {}
for tf in ("2H", "4H", "Daily"):
    cond[f"{tf} RSI>SMA"] = r[f"{tf} RSI"] > r[f"{tf} SMA RSI"]
    cond[f"{tf} RSI<40"] = r[f"{tf} RSI"] < 40
    cond[f"{tf} RSI>60"] = r[f"{tf} RSI"] > 60
    cond[f"{tf} RSI 40-60"] = r[f"{tf} RSI"].between(40, 60)
    for n in (20, 50):
        cond[f"{tf} close>SMA{n}"] = r[f"{tf} close vs SMA{n} %"] > 0
for tf in ("2H", "4H", "Daily"):
    for n in (20, 50):
        cond[f"{tf} close<SMA{n}"] = ~cond[f"{tf} close>SMA{n}"]
    cond[f"{tf} RSI<SMA"] = ~cond[f"{tf} RSI>SMA"]
cond = pd.DataFrame(cond)
MIN = 8
out = []
for side in ("BUY", "SELL"):
    m = r.Side == side
    y, c = r[m], cond[m]
    half = y.index <= y.index[len(y) // 2 - 1]
    base = y.Won.mean()
    for k in (1, 2, 3):
        for combo in itertools.combinations(c.columns, k):
            # skip combos mixing the same reading's opposite or overlapping zones
            names = [x.rsplit(" ", 1)[0] + x.split(" ")[-1][:3] for x in combo]
            mask = c[list(combo)].all(axis=1).to_numpy()
            n = mask.sum()
            if n < MIN or n == len(y):
                continue
            g = y[mask]
            h1, h2 = y[mask & half], y[mask & ~half]
            out.append({"side": side, "conditions": " + ".join(combo), "k": k, "signals": n, "won": int(g.Won.sum()),
                        "win %": round(g.Won.mean() * 100), "net ₹": int(g[net].sum()), "avg ₹": int(g[net].mean()),
                        "1st half win %": round(h1.Won.mean() * 100) if len(h1) else None, "n1": len(h1),
                        "2nd half win %": round(h2.Won.mean() * 100) if len(h2) else None, "n2": len(h2),
                        "base win %": round(base * 100)})
o = pd.DataFrame(out)
o["holds"] = (o.n1 >= 3) & (o.n2 >= 3) & (o["1st half win %"] > o["base win %"]) & (o["2nd half win %"] > o["base win %"])
o = o.drop_duplicates(subset=["side", "signals", "won", "net ₹"])  # same group of signals under another name
o.to_pickle(D / "combos_w.pkl")
for side in ("BUY", "SELL"):
    s = o[o.side == side]
    print(f"\n===== {side}: base win {s['base win %'].iloc[0]}%, {len(s)} distinct combinations with {MIN}+ signals")
    print("Best that hold in both halves:")
    print(s[s.holds].sort_values(["win %", "signals"], ascending=False).head(15)[["conditions", "signals", "won", "win %", "net ₹", "1st half win %", "2nd half win %"]].to_string(index=False))
    print("Worst (to avoid), holding in both halves:")
    w = s[(s.n1 >= 3) & (s.n2 >= 3) & (s["1st half win %"] < s["base win %"]) & (s["2nd half win %"] < s["base win %"])]
    print(w.sort_values(["win %", "signals"], ascending=[True, False]).head(10)[["conditions", "signals", "won", "win %", "net ₹", "1st half win %", "2nd half win %"]].to_string(index=False))
    print("Single conditions:")
    print(s[s.k == 1].sort_values("win %", ascending=False)[["conditions", "signals", "won", "win %", "net ₹", "1st half win %", "2nd half win %"]].to_string(index=False))
