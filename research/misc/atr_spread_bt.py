import json, pickle, sys, time
from datetime import datetime, timedelta
from pathlib import Path
sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import dhan_data as dd, opt_atm, opt_sell, ha_spread
import pandas as pd
S = Path(r"C:\Users\shank\AppData\Local\Temp\claude\s\253871168277\scratchpad")
t = json.load(open(S / "t12b.json", encoding="utf-8"))
buys = [r for r in t if r["system"] == "OPT ATM HA" and r.get("underlying") == "BANKNIFTY" and r.get("expiry") == "2026-12-29"]
_, rows = dd.option_chain("2026-12-29", dd.BANKNIFTY)
ids = {(r["strike"], k): r[f"{k.lower()}_id"] for r in rows for k in ("CE", "PE") if r.get(f"{k.lower()}_id")}
strikes = sorted({r["strike"] for r in rows})
daily = dd.daily_candles(25, days=70, instrument="INDEX", segment="IDX_I")
def atr_on(day):
    b = [x for x in daily if datetime.fromtimestamp(x[0], dd.IST).date() < day]
    rng = [max(x[2], p[4]) - min(x[3], p[4]) for p, x in zip(b, b[1:])][-14:]
    return sum(rng) / len(rng)
cache = S / "bn_bars.pkl"; bars = pickle.load(open(cache, "rb"))
def get(sid):
    if sid not in bars:
        time.sleep(0.4); bars[sid] = dd.candles(int(sid), minutes=1, days=27, instrument="OPTIDX"); pickle.dump(bars, open(cache, "wb"))
    return bars[sid]
import itertools
SESS = sorted({datetime.fromtimestamp(x[0], dd.IST).date() for x in daily})
res_all = {}
for HOLD in (0, 1, 2, 3):
  open_until = {}
  out = []
  for r in sorted(buys, key=lambda r: r["entry_time"]):
      buy_side = r["symbol"].split()[-1]; side = opt_sell.OPPOSITE[buy_side]
      t0 = r["entry_time"] // 1000; day = datetime.fromtimestamp(t0, dd.IST).date()
      if open_until.get("BN", 0) > t0:  # one pair at a time
          continue
      atm = r["strike"] - (r.get("otm") or 0) * 100 * (1 if buy_side == "CE" else -1)
      atr = atr_on(day)
      fake = [{"strike": k, f"{side.lower()}_id": ids.get((k, side))} for k in strikes]
      sold, bought = ha_spread.strikes_for(fake, atm, side, atr)
      sb, bb = get(sold[f"{side.lower()}_id"]), get(bought[f"{side.lower()}_id"])
      later = [s for s in SESS if s >= day]
      if len(later) <= HOLD: continue
      ed = later[HOLD]
      sq = int(datetime(ed.year, ed.month, ed.day, 15, 15, tzinfo=dd.IST).timestamp())
      s0, b0, s1, b1 = (opt_sell.price_at(sb, t0), opt_sell.price_at(bb, t0), opt_sell.price_at(sb, sq), opt_sell.price_at(bb, sq))
      if None in (s0, b0, s1, b1) or not b0 < s0: continue
      p = {"id": r["id"] + "-ATR-H", "symbol": "x", "lots": 1, "qty": r["qty"], "entry": s0 - b0, "time": r["entry_time"], "source": "",
           "timeframes": [], "style": "atr_spread", "strategies": [], "sold_entry": s0, "underlying": "BANKNIFTY",
           "hedge": {"strike": bought["strike"], "entry": b0, "margin": None}, "max_loss": opt_sell.max_loss(abs(bought["strike"] - sold["strike"]), r["qty"], s0 - b0)}
      tr = ha_spread.trade_of(p, s1, b1, sq * 1000, "3:15")
      open_until["BN"] = sq
      worst = min(((s0 - b0) - ((x[4]) - (opt_sell.price_at(bb, x[0] + 60) or b0))) * r["qty"] for x in sb if t0 <= x[0] < sq)
      out.append(dict(day=str(day), atr=round(atr), sold=f"{sold['strike']:g}{side}", dist=abs(sold["strike"] - atm), bought=f"{bought['strike']:g}",
                      credit=round(s0 - b0, 2), net=tr["net"], max_loss=round(p["max_loss"]), worst_seen=round(worst), buy_net=r["net"]))
  d = pd.DataFrame(out)
  print(f"hold {HOLD} day(s): {len(d)} pairs, net ₹{d.net.sum():,.0f}, won {(d.net>0).sum()}/{len(d)}, avg ₹{d.net.mean():,.0f}, worst ₹{d.net.min():,.0f}, worst moment ₹{d.worst_seen.min():,.0f}, cap ₹{d.max_loss.max():,.0f}")
