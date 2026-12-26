"""BANKNIFTY 9:30 option table (ATM-10..+10, CE/PE, monthly expiry) -> PCR, OI walls, IV, skew; vs the rest of the day."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

IST = timezone(timedelta(hours=5, minutes=30))
HERE = Path(__file__).parent
rows = []
for f in (HERE / "opt_oi_cache").glob("*.json"):
    day, k, side = f.stem.split("_")
    d = json.loads(f.read_text())
    if not d or not d.get("timestamp"):
        continue
    for t, s, o, iv, sp, c, v in zip(d["timestamp"], d["strike"], d["oi"], d["iv"], d["spot"], d["close"], d["volume"]):
        rows.append((day, int(k), side, datetime.fromtimestamp(t, IST).strftime("%H:%M"), s, o, iv, sp, c, v))
df = pd.DataFrame(rows, columns=["day", "k", "side", "hm", "strike", "oi", "iv", "spot", "close", "volume"])
df.to_pickle(HERE / "oi_bars.pkl")

out = []
days = sorted(df["day"].unique())
prev_close_snap = None
for day in days:
    g = df[df["day"] == day]
    snap = g[g["hm"] == "09:15"]  # the 9:15 candle, complete at 9:30
    spots = g.drop_duplicates("hm").sort_values("hm")
    if len(snap) < 30 or len(spots) < 20:
        continue
    s930 = float(snap["spot"].iloc[0])
    after = spots[spots["hm"] >= "09:30"]
    close = float(spots["spot"].iloc[-1])
    hi, lo = float(after["spot"].max()), float(after["spot"].min())
    ce, pe = snap[snap.side == "CE"], snap[snap.side == "PE"]
    cw = ce.loc[ce["oi"].idxmax()]; pw = pe.loc[pe["oi"].idxmax()]
    atm_iv = snap[snap.k == 0]["iv"].mean()
    skew = pe[pe.k == -5]["iv"].mean() - ce[ce.k == 5]["iv"].mean()
    pcr = pe["oi"].sum() / ce["oi"].sum()
    last = g[g["hm"] == g["hm"].max()]
    rec = dict(day=day, spot=s930, close=close, ret=100 * (close / s930 - 1), rng=100 * (hi - lo) / s930,
               trend=abs(close - s930) / (hi - lo) if hi > lo else 0,
               pcr=pcr, call_wall=cw["strike"], put_wall=pw["strike"],
               cw_dist=100 * (cw["strike"] / s930 - 1), pw_dist=100 * (1 - pw["strike"] / s930),
               reached_cw=hi >= cw["strike"], reached_pw=lo <= pw["strike"],
               atm_iv=atm_iv, skew=skew, ce_oi=ce["oi"].sum(), pe_oi=pe["oi"].sum(),
               pcr_prev=prev_close_snap)
    out.append(rec)
    lce, lpe = last[last.side == "CE"], last[last.side == "PE"]
    prev_close_snap = lpe["oi"].sum() / lce["oi"].sum() if len(lce) and lce["oi"].sum() else None
t = pd.DataFrame(out)
t["prev_close"] = t["close"].shift(1)
t["gap"] = 100 * (t["spot"] / t["prev_close"] - 1)
t["pcr_chg"] = t["pcr"] - t["pcr_prev"]
t["iv_chg"] = t["atm_iv"] - t["atm_iv"].shift(1)
t["iv_vs20"] = t["atm_iv"] / t["atm_iv"].rolling(20).mean().shift(1)
t["walls_width"] = t["cw_dist"] + t["pw_dist"]
t.to_pickle(HERE / "oi_930.pkl")
print(len(t), t["day"].min(), t["day"].max())
print(t[["pcr", "cw_dist", "pw_dist", "atm_iv", "skew", "ret", "rng"]].describe().round(2))
