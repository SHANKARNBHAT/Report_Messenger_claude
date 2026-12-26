"""opt_poc_analyse on one stock: python opt_stk_analyse.py SYMBOL -> opt_stk_events_<SYMBOL>.pkl and the raw bars
(with iv / oi) as opt_stk_bars_<SYMBOL>.csv for the Desktop."""
import json, sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import opt_poc_analyse as a

symbol = sys.argv[1]
a.CACHE = HERE / "opt_stk_cache" / symbol
df = a.load()
print(symbol, "bars", len(df), "days", df["day"].nunique(), df["day"].min(), df["day"].max(), flush=True)

rows = []  # the raw bars with iv / oi for reuse
for f in a.CACHE.glob("*.json"):
    day, k, side = f.stem.split("_")
    d = json.loads(f.read_text())
    if d.get("timestamp"):
        n = len(d["timestamp"])
        rows.append(pd.DataFrame({"timestamp": d["timestamp"], "side": side, "atm_offset": int(k),
                                  **{c: (d.get(c) or [None] * n) for c in
                                     ("strike", "spot", "open", "high", "low", "close", "volume", "oi", "iv")}}))
raw = pd.concat(rows).drop_duplicates(["timestamp", "side", "strike"]).sort_values(["timestamp", "side", "strike"])
raw.insert(0, "time_ist", pd.to_datetime(raw["timestamp"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata").dt.strftime("%Y-%m-%d %H:%M"))
raw.to_csv(HERE / f"opt_stk_bars_{symbol}.csv", index=False)

ev = a.events(df)
ev["symbol"] = symbol
ev.to_pickle(HERE / f"opt_stk_events_{symbol}.pkl")
print(symbol, "events", len(ev), "DONE", flush=True)
