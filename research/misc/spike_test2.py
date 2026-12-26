"""Hedged BANKNIFTY sells held to 3:15 with wings 3 / 5 / 8 / 12 strikes out, no stop; and with a disaster stop
(out when the pair has lost half of its max loss)."""
import json, pickle, sys, time
from datetime import datetime
from pathlib import Path
sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import dhan_data as dd, opt_atm, fill_cost
import pandas as pd
S = Path(r"C:\Users\shank\AppData\Local\Temp\claude\s\253871168277\scratchpad")
t = json.load(open(S / "t12b.json", encoding="utf-8"))
sells = [r for r in t if r.get("underlying") == "BANKNIFTY" and r["system"] in ("SELL ATM HA", "SELL RSI", "SELL RSI X")]
_, rows = dd.option_chain("2026-12-29", dd.BANKNIFTY)
ids = {(r["strike"], k): r[f"{k.lower()}_id"] for r in rows for k in ("CE", "PE") if r.get(f"{k.lower()}_id")}
cache = S / "bn_bars.pkl"
bars = pickle.load(open(cache, "rb"))
def get(sid):
    if sid not in bars:
        time.sleep(0.4)
        bars[sid] = dd.candles(int(sid), minutes=1, days=27, instrument="OPTIDX")
        pickle.dump(bars, open(cache, "wb"))
    return bars[sid]
def series(b, t0, sq):
    return {x[0]: x[4] for x in b if t0 <= x[0] and x[0] + 60 <= sq}
def at(b, ts):
    done = [x for x in b if x[0] + 60 <= ts]
    return done[-1][4] if done else None
def cost(q, p):
    return opt_atm.charges(p[1] * q, p[0] * q) + opt_atm.charges(p[2] * q, p[3] * q) + fill_cost.cost("BANKNIFTY", p, q)
res = []
for r in sells:
    side = r["symbol"].split()[-1]
    sid = ids.get((r["strike"], side))
    t0 = r["entry_time"] // 1000
    day = datetime.fromtimestamp(t0, dd.IST).date()
    sq = int(datetime(day.year, day.month, day.day, 15, 15, tzinfo=dd.IST).timestamp())
    sb = get(sid); ss = series(sb, t0, sq); s_sq = at(sb, sq)
    q, e = r["qty"], r["entry"]
    row = {"day": str(day), "sym": r["symbol"], "naked_sl": r["net"]}
    for n in (3, 5, 8, 12):
        wid = ids.get((r["strike"] + 100 * n * (1 if side == "CE" else -1), side))
        if not wid: continue
        wb = get(wid); w0, w_sq = at(wb, t0), at(wb, sq)
        if None in (w0, w_sq, s_sq): continue
        credit = e - w0
        maxloss = (100 * n - credit) * q
        row[f"hold{n}"] = (credit - (s_sq - w_sq)) * q - cost(q, [e, s_sq, w0, w_sq])
        # disaster stop: out at the first minute the pair has lost half its max loss
        ws = series(wb, t0, sq); out = None
        for ts in sorted(ss):
            w = ws.get(ts)
            if w is not None and (credit - (ss[ts] - w)) * q <= -0.5 * maxloss:
                out = (ss[ts], w); break
        sx, wx = out or (s_sq, w_sq)
        row[f"disaster{n}"] = (credit - (sx - wx)) * q - cost(q, [e, sx, w0, wx])
        row[f"cap{n}"] = maxloss
        row[f"wingcost{n}"] = w0 * q
    res.append(row)
d = pd.DataFrame(res)
print(f"{len(d)} sells.  Naked with the stop (as now): net ₹{d.naked_sl.sum():,.0f}, worst ₹{d.naked_sl.min():,.0f}")
for n in (3, 5, 8, 12):
    for kind in ("hold", "disaster"):
        c = d[f"{kind}{n}"].dropna()
        print(f"wing {n:>2} strikes ({100*n} pts) {kind:<8}: net ₹{c.sum():>8,.0f}  won {100*(c>0).mean():3.0f}%  worst ₹{c.min():>7,.0f}"
              f"  | max loss cap avg ₹{d[f'cap{n}'].mean():,.0f}, wing costs avg ₹{d[f'wingcost{n}'].mean():,.0f}")
