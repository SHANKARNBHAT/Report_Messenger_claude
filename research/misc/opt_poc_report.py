"""Summary of opt_poc_events.pkl: after a cross of POC / VAH / VAL (and the made-up POC +-10% lines), how the premium moved,
next to every candle. CIs: bootstrap over trading days (crosses on one day move together)."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).parent
rng = np.random.default_rng(1)


def ci(frame: pd.DataFrame, col: str, n=2000):
    days = frame.groupby("day")[col].agg(["sum", "count"]).dropna()
    if len(days) < 5:
        return np.nan, np.nan
    s, c = days["sum"].to_numpy(), days["count"].to_numpy()
    idx = rng.integers(0, len(days), (n, len(days)))
    means = s[idx].sum(1) / c[idx].sum(1)
    return np.percentile(means, 2.5), np.percentile(means, 97.5)


def row(g: pd.DataFrame, name: str) -> dict:
    g = g.dropna(subset=["eod_ret"])
    lo, hi = ci(g, "eod_ret")
    return {"Signal": name, "Crosses": len(g), "Days": g["day"].nunique(),
            "2h: avg %": 100 * g["h2_ret"].mean(), "2h: up 20% %": 100 * (g["h2_max"] >= 0.2).mean(),
            "2h: down 20% %": 100 * (g["h2_min"] <= -0.2).mean(),
            "EOD: avg %": 100 * g["eod_ret"].mean(), "EOD avg 95% low": 100 * lo, "EOD avg 95% high": 100 * hi,
            "EOD: higher %": 100 * (g["eod_ret"] > 0).mean(),
            "EOD: touched +20% %": 100 * (g["eod_max"] >= 0.2).mean(),
            "EOD: touched -20% %": 100 * (g["eod_min"] <= -0.2).mean()}


def table(ev: pd.DataFrame) -> pd.DataFrame:
    rows = [row(ev[ev["line"] == "POC"], "Every candle (baseline)")]
    for line in ("POC", "VAH", "VAL", "POC +10%", "POC -10%"):
        for d in ("above", "below"):
            g = ev[(ev["line"] == line) & (ev["cross"] == d)]
            rows.append(row(g, f"Cross {d} {line}" + (" (made-up)" if "%" in line else "")))
    return pd.DataFrame(rows).round(1)


if __name__ == "__main__":
    ev = pd.read_pickle(HERE / "opt_poc_events.pkl")
    ev = ev[ev["eod_bars"] > 0]
    out = {"All": table(ev)}
    for side in ("CE", "PE"):
        out[side] = table(ev[ev["side"] == side])
    out["Last week of expiry"] = table(ev[ev["dte"] <= 7])
    out["Earlier in month"] = table(ev[ev["dte"] > 7])
    pd.set_option("display.width", 250)
    for k, t in out.items():
        print("==", k)
        print(t.to_string(index=False))
    if len(sys.argv) > 1:
        with pd.ExcelWriter(sys.argv[1]) as w:
            for k, t in out.items():
                t.to_excel(w, sheet_name=k[:31], index=False)
