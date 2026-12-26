import sys, time
from datetime import datetime
sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import numpy as np
import dhan_data as dd
from desk import instruments, pricing
from desk.helpers import live_price
out = []
def run(name, expiry):
    u = instruments.underlying(name); lot = u["lot"]
    spot, rows = dd.option_chain(expiry, u); rows = {r["strike"]: r for r in rows if r.get("ce_id") and r.get("pe_id")}
    ks = sorted(rows); atm = min(ks, key=lambda k: abs(k - spot)); i = ks.index(atm)
    iv = float(np.mean([rows[atm]["ce_iv"], rows[atm]["pe_iv"]])); t = pricing.years_left(expiry, datetime.now(dd.IST))
    def leg(side, kind, n, lots=1):
        k = ks[i + n]; r = rows[k]
        return {"side": side, "kind": kind, "strike": k, "qty": lots * lot, "lots": lots, "price": live_price(r, kind, side),
                "iv": float(r[f"{kind.lower()}_iv"] or iv), "security_id": r[f"{kind.lower()}_id"]}
    plans = []
    for away in (2, 4):
        for w in (1, 2, 3):
            plans.append((f"Sell call {away} strikes up, buy {w} further", [leg("SELL", "CE", away), leg("BUY", "CE", away + w)]))
            plans.append((f"Sell put {away} strikes down, buy {w} further", [leg("SELL", "PE", -away), leg("BUY", "PE", -away - w)]))
        for w in (1, 2):
            plans.append((f"Both sides {away} out, protection {w} further",
                          [leg("SELL", "CE", away), leg("BUY", "CE", away + w), leg("SELL", "PE", -away), leg("BUY", "PE", -away - w)]))
    for w in (1, 2):
        plans.append((f"Buy call ATM, sell {w} up", [leg("BUY", "CE", 0), leg("SELL", "CE", w)]))
        plans.append((f"Buy put ATM, sell {w} down", [leg("BUY", "PE", 0), leg("SELL", "PE", -w)]))
    step = ks[i + 1] - ks[i]
    for p, legs in plans:
        s = pricing.stats(legs, spot, t, iv); time.sleep(1.1)
        try: m = float(dd.margin_multi(legs).get("totalMargin") or 0)
        except dd.DhanError: m = None
        out.append(dict(u=name, exp=expiry, plan=p, strikes=" / ".join(f"{l['side'][0]}{l['strike']:g}{l['kind']}" for l in legs),
                        margin=m, max_loss=-s["max_loss"] if s["max_loss"] is not None else None, max_profit=s["max_profit"], pop=s["pop"]))
    print(name, expiry, f"spot {spot:,.0f} step {step:g} lot {lot}", flush=True)
run("NIFTY", "2026-12-29"); run("NIFTY", "2027-01-05"); run("BANKNIFTY", "2026-12-29"); run("BANKNIFTY", "2027-01-25")
import pandas as pd
d = pd.DataFrame(out); d.to_csv(r"C:\Users\shank\AppData\Local\Temp\claude\s\253871168277\scratchpad\budget.csv", index=False)
pd.set_option("display.width", 250)
print(d.assign(margin=d.margin.round(), max_loss=d.max_loss.round(), max_profit=d.max_profit.round(), pop=(100*d.pop).round()).to_string())
