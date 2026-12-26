"""Backfill Dhan's pair margin on hedged trades (and open hedged sells) on the data branch clone given as argv[1]."""
import json, sys, time
from pathlib import Path
sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import opt_sell, rsi_opt
dd = opt_sell.dd
root = Path(sys.argv[1])
chains = {}

def ids(name, expiry):
    key = (name, expiry)
    if key not in chains:
        u = rsi_opt.underlying(name)
        time.sleep(3.1)
        _, rows = dd.option_chain(expiry, u)
        chains[key] = {r["strike"]: r for r in rows}
    return chains[key]

def find(name, expiry, strike, side):
    rows = ids(name, expiry)
    row = rows.get(float(strike)) or next((r for s, r in rows.items() if abs(s - float(strike)) < 1e-6), None)
    return int(row[f"{side.lower()}_id"]) if row and row.get(f"{side.lower()}_id") else None

done = fail = 0
f = root / "trades" / "2026-12.json"
trades = json.loads(f.read_text(encoding="utf-8"))
for t in trades:
    if not str(t.get("system", "")).startswith("HEDGED") or t.get("margin_by") == "dhan":
        continue
    side = t["symbol"].split(" / ")[0].split()[-1]
    if "max_loss" not in t:
        t["max_loss"] = t.get("margin")
    try:
        sid = find(t["underlying"], t["expiry"], t["strike"], side)
        wid = find(t["underlying"], t["expiry"], t["wing_strike"], side)
    except Exception as e:
        print("chain fail", t["symbol"], e); fail += 1; continue
    m = opt_sell.pair_margin(sid, wid, t["qty"], t["sold_entry"], t["wing_entry"]) if sid and wid else None
    time.sleep(0.5)
    if m:
        t["margin"], t["margin_by"] = m, "dhan"; done += 1
        print(f"{t['symbol']:<38} max loss {t['max_loss']:>10,.0f}  Dhan {m:>10,.0f}  x{m / t['max_loss']:.1f}" if t["max_loss"] else t["symbol"], m)
    else:
        print("no margin", t["symbol"], sid, wid); fail += 1
f.write_text(json.dumps(trades, indent=1, ensure_ascii=False), encoding="utf-8")

a = root / "auto_trades.json"
acc = json.loads(a.read_text(encoding="utf-8"))
opened = 0
for p in acc.get("positions", []):
    h = p.get("hedge")
    if h and h.get("margin") is None and p.get("security_id") and h.get("security_id"):
        h["margin"] = opt_sell.pair_margin(int(p["security_id"]), int(h["security_id"]), p["qty"], p["entry"], h["entry"])
        opened += 1
if opened:
    a.write_text(json.dumps(acc, indent=1, ensure_ascii=False), encoding="utf-8")
print("done", done, "failed", fail, "open sells", opened)
