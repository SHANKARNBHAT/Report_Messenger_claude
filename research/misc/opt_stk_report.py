"""Report for the three stocks' option level crosses: same table as opt_poc_report, per stock and together."""
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from opt_poc_report import table

ev = pd.concat([pd.read_pickle(f) for f in HERE.glob("opt_stk_events_*.pkl")])
ev = ev[ev["eod_bars"] > 0]
out = {"All 3 stocks": table(ev)}
for s in sorted(ev["symbol"].unique()):
    out[s] = table(ev[ev["symbol"] == s])
for side in ("CE", "PE"):
    out[f"All {side}"] = table(ev[ev["side"] == side])
out["Expiry week (7 days)"] = table(ev[ev["dte"] <= 7])
out["Earlier in month"] = table(ev[ev["dte"] > 7])
pd.set_option("display.width", 260)
pd.set_option("display.max_columns", 30)
for k, t in out.items():
    print("==", k)
    print(t.to_string(index=False))
if len(sys.argv) > 1:
    with pd.ExcelWriter(sys.argv[1]) as w:
        for k, t in out.items():
            t.to_excel(w, sheet_name=k[:31], index=False)
