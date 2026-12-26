import sys, time
from datetime import datetime
sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import numpy as np
import dhan_data as dd
from desk import instruments, pricing
from desk.helpers import live_price
def run(name, expiry):
    u = instruments.underlying(name); lot = u["lot"]
    spot, rows = dd.option_chain(expiry, u); rows = {r["strike"]: r for r in rows}
    ks = sorted(rows); atm = min(ks, key=lambda k: abs(k - spot)); i = ks.index(atm); step = ks[i+1] - ks[i]
    iv = np.mean([rows[atm]["ce_iv"], rows[atm]["pe_iv"]]); t = pricing.years_left(expiry, datetime.now(dd.IST))
    def leg(side, kind, k, n=1):
        r = rows[k]; return {"side": side, "kind": kind, "strike": k, "qty": n * lot, "lots": n,
                             "price": live_price(r, kind, side), "iv": float(r[f"{kind.lower()}_iv"] or iv),
                             "security_id": r[f"{kind.lower()}_id"]}
    S = lambda n: atm + n * step
    plans = {
        "Buy ATM call": [leg("BUY", "CE", atm)],
        "Buy call 3 strikes OTM": [leg("BUY", "CE", S(3))],
        f"Bull call spread {step:g} wide": [leg("BUY", "CE", atm), leg("SELL", "CE", S(1))],
        f"Bull call spread {2*step:g} wide": [leg("BUY", "CE", atm), leg("SELL", "CE", S(2))],
        f"Bull call spread {4*step:g} wide": [leg("BUY", "CE", atm), leg("SELL", "CE", S(4))],
        f"Bull put spread {step:g} wide": [leg("SELL", "PE", S(-3)), leg("BUY", "PE", S(-4))],
        f"Bull put spread {2*step:g} wide": [leg("SELL", "PE", S(-3)), leg("BUY", "PE", S(-5))],
        f"Iron condor {step:g} wings": [leg("SELL", "CE", S(3)), leg("BUY", "CE", S(4)), leg("SELL", "PE", S(-3)), leg("BUY", "PE", S(-4))],
        f"Iron fly {2*step:g} wings": [leg("SELL", "CE", atm), leg("SELL", "PE", atm), leg("BUY", "CE", S(2)), leg("BUY", "PE", S(-2))],
        f"Call butterfly {step:g}": [leg("BUY", "CE", S(-1)), leg("SELL", "CE", atm, 2), leg("BUY", "CE", S(1))],
        "Long straddle": [leg("BUY", "CE", atm), leg("BUY", "PE", atm)],
    }
    print(f"\n{name} {expiry} spot {spot:,.0f} ATM {atm:g} lot {lot}")
    for p, legs in plans.items():
        s = pricing.stats(legs, spot, t, iv)
        time.sleep(1.1)
        try: m = dd.margin_multi(legs).get("totalMargin")
        except dd.DhanError as e: m = None
        premium = -sum((1 if l["side"] == "SELL" else -1) * l["price"] * l["qty"] for l in legs)
        need = max(float(m or 0), premium if premium > 0 else 0)
        ml = s["max_loss"]; mp = s["max_profit"]
        print(f"  {p:<26} Dhan margin ₹{float(m or 0):>9,.0f}  premium {'paid' if premium>0 else 'got'} ₹{abs(premium):>7,.0f}  "
              f"max loss {'unlimited' if ml is None else f'₹{-ml:,.0f}':>10}  max profit {'unlimited' if mp is None else f'₹{mp:,.0f}':>10}  POP {100*s['pop']:.0f}%")
run("NIFTY", "2026-12-29"); run("NIFTY", dd.expiries(dd.NIFTY)[1]); run("BANKNIFTY", "2026-12-29")
