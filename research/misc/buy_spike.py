"""BANKNIFTY option BUYS (Dec 2026): as traded (stop) vs no stop held to 3:15 vs debit spreads held to 3:15."""
import json, pickle, sys, time
from datetime import datetime
from pathlib import Path
sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import dhan_data as dd, opt_atm, fill_cost
import pandas as pd
S = Path(r"C:\Users\shank\AppData\Local\Temp\claude\s\253871168277\scratchpad")
t = json.load(open(S / "t12b.json", encoding="utf-8"))
buys = [r for r in t if r.get("underlying") == "BANKNIFTY" and r.get("side") == "BUY" and r.get("expiry") == "2026-12-29"]
_, rows = dd.option_chain("2026-12-29", dd.BANKNIFTY)
ids = {(r["strike"], k): r[f"{k.lower()}_id"] for r in rows for k in ("CE", "PE") if r.get(f"{k.lower()}_id")}
cache = S / "bn_bars.pkl"; bars = pickle.load(open(cache, "rb"))
def get(sid):
    if sid not in bars:
        time.sleep(0.4); bars[sid] = dd.candles(int(sid), minutes=1, days=27, instrument="OPTIDX")
        pickle.dump(bars, open(cache, "wb"))
    return bars[sid]
def at(b, ts):
    done = [x for x in b if x[0] + 60 <= ts]; return done[-1][4] if done else None
res = []
for r in buys:
    side = r["symbol"].split()[-1]; sid = ids.get((r["strike"], side))
    if not sid: continue
    t0 = r["entry_time"] // 1000; day = datetime.fromtimestamp(t0, dd.IST).date()
    sq = int(datetime(day.year, day.month, day.day, 15, 15, tzinfo=dd.IST).timestamp())
    b = get(sid); x_sq = at(b, sq); q, e = r["qty"], r["entry"]
    if x_sq is None: continue
    same_day = datetime.fromtimestamp(r["exit_time"] // 1000, dd.IST).date() == day
    row = {"day": str(day), "sym": r["symbol"], "sys": r["system"], "reason": r["reason"], "same_day": same_day,
           "as_traded": r["net"], "premium": e * q,
           "hold": (x_sq - e) * q - opt_atm.charges(e * q, x_sq * q) - fill_cost.cost("BANKNIFTY", [e, x_sq], q)}
    for n in (3, 5, 8):
        wid = ids.get((r["strike"] + 100 * n * (1 if side == "CE" else -1), side))
        if not wid: continue
        wb = get(wid); w0, w_sq = at(wb, t0), at(wb, sq)
        if None in (w0, w_sq): continue
        debit = e - w0
        row[f"spread{n}"] = (debit and ((x_sq - w_sq) - debit) * q) - opt_atm.charges(e * q, x_sq * q) - \
            opt_atm.charges(w_sq * q, w0 * q) - fill_cost.cost("BANKNIFTY", [e, x_sq, w0, w_sq], q)
        row[f"cost{n}"] = debit * q
    res.append(row)
d = pd.DataFrame(res)
print(len(d), "buys;", (~d.same_day).sum(), "held past the day as traded;", d.reason.str.contains("SL|low|Stop").sum(), "stopped")
stopped = d[d.reason.str.contains("SL|low|Stop")]
print(f"stopped: back above the entry by 3:15 in {(stopped.hold > 0).sum()} / {len(stopped)}")
print(f"{'as traded (stop)':<22} net ₹{d.as_traded.sum():>8,.0f}  won {100*(d.as_traded>0).mean():3.0f}%  worst ₹{d.as_traded.min():>7,.0f}  money needed avg ₹{d.premium.mean():,.0f}")
print(f"{'no stop, to 3:15':<22} net ₹{d.hold.sum():>8,.0f}  won {100*(d.hold>0).mean():3.0f}%  worst ₹{d.hold.min():>7,.0f}  money needed avg ₹{d.premium.mean():,.0f}")
for n in (3, 5, 8):
    c = d[f"spread{n}"].dropna()
    print(f"{f'debit spread {n} strikes':<22} net ₹{c.sum():>8,.0f}  won {100*(c>0).mean():3.0f}%  worst ₹{c.min():>7,.0f}  money needed avg ₹{d[f'cost{n}'].mean():,.0f}")
print(d.groupby("sys")[["as_traded", "hold", "spread3", "spread5"]].sum().round())
