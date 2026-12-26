"""BANKNIFTY sells (Dec 2026): naked with SL (actual) vs hedged with SL vs hedged without SL held to 3:15 PM."""
import json, pickle, sys, time
from datetime import datetime
from pathlib import Path
sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import dhan_data as dd, opt_atm, fill_cost, opt_sell
S = Path(r"C:\Users\shank\AppData\Local\Temp\claude\s\253871168277\scratchpad")
t = json.load(open(S / "t12b.json", encoding="utf-8"))
sells = [r for r in t if r.get("underlying") == "BANKNIFTY" and r["system"] in ("SELL ATM HA", "SELL RSI", "SELL RSI X")]
twins = {r["id"][:-2]: r for r in t if r["id"].endswith("-H")}
_, rows = dd.option_chain("2026-12-29", dd.BANKNIFTY)
ids = {(r["strike"], k): r[f"{k.lower()}_id"] for r in rows for k in ("CE", "PE") if r.get(f"{k.lower()}_id")}
cache = S / "bn_bars.pkl"
bars = pickle.load(open(cache, "rb")) if cache.exists() else {}
def get(sid):
    if sid not in bars:
        time.sleep(0.4)
        bars[sid] = dd.candles(int(sid), minutes=1, days=27, instrument="OPTIDX")
        pickle.dump(bars, open(cache, "wb"))
    return bars[sid]
def at(b, ts):
    done = [x for x in b if x[0] + 60 <= ts]
    return done[-1][4] if done else None
def cost(qty, prices):
    s_in, s_out, w_in, w_out = prices
    return opt_atm.charges(s_out * qty, s_in * qty) + opt_atm.charges(w_in * qty, w_out * qty) + \
        fill_cost.cost("BANKNIFTY", prices, qty)
out = []
for r in sells:
    side = r["symbol"].split()[-1]
    wing = r["strike"] + 500 * (1 if side == "CE" else -1)
    sid, wid = ids.get((r["strike"], side)), ids.get((wing, side))
    if not sid or not wid:
        print("no id", r["symbol"]); continue
    sb, wb = get(sid), get(wid)
    t0, t1 = r["entry_time"] // 1000, r["exit_time"] // 1000
    day = datetime.fromtimestamp(t0, dd.IST).date()
    sq = int(datetime(day.year, day.month, day.day, 15, 15, tzinfo=dd.IST).timestamp())
    w0, w1, w_sq, s_sq = at(wb, t0), at(wb, t1), at(wb, sq), at(sb, sq)
    if None in (w0, w1, w_sq, s_sq):
        print("no bars", r["symbol"], day); continue
    q, e, x = r["qty"], r["entry"], r["exit"]
    credit = e - w0
    hedged_sl = (credit - (x - w1)) * q - cost(q, [e, x, w0, w1])
    hedged_hold = (credit - (s_sq - w_sq)) * q - cost(q, [e, s_sq, w0, w_sq])
    naked_hold = (e - s_sq) * q - opt_atm.charges(s_sq * q, e * q) - fill_cost.cost("BANKNIFTY", [e, s_sq], q)
    # the pair's worst moment while held to 3:15 (what you sit through without a stop)
    worst = min(((credit - (sx[4] - (at(wb, sx[0] + 60) or w0))) * q for sx in sb if t0 <= sx[0] and sx[0] + 60 <= sq), default=0)
    stopped = "SL" in str(r["reason"])
    out.append(dict(day=str(day), sym=r["symbol"], sys=r["system"], reason=r["reason"], stopped=stopped,
                    naked_sl=r["net"], hedged_sl=round(hedged_sl), hedged_hold=round(hedged_hold), naked_hold=round(naked_hold),
                    came_back=stopped and s_sq < x, would_win=stopped and s_sq < e, worst_hold=round(worst),
                    max_loss=round(opt_sell.max_loss(500, q, credit))))
json.dump(out, open(S / "spike_out.json", "w"), indent=1)
import pandas as pd
d = pd.DataFrame(out)
print(len(d), "sells;", d.stopped.sum(), "stopped out")
st = d[d.stopped]
print(f"stopped: option lower at 3:15 than the stop price {st.came_back.sum()} / {len(st)};  below the entry (would have won) {st.would_win.sum()} / {len(st)}")
for c in ("naked_sl", "hedged_sl", "hedged_hold", "naked_hold"):
    print(f"{c:<12} net ₹{d[c].sum():>9,.0f}  won {100*(d[c]>0).mean():4.0f}%  worst ₹{d[c].min():>8,.0f}  avg ₹{d[c].mean():>6,.0f}")
print("hedged hold: worst moment sat through ₹", d.worst_hold.min(), " max loss cap per trade ₹", d.max_loss.max())
print(d.groupby("sys")[["naked_sl", "hedged_sl", "hedged_hold", "naked_hold"]].sum().round())
print(st[["day", "sym", "naked_sl", "hedged_sl", "hedged_hold", "would_win", "worst_hold"]].to_string())
