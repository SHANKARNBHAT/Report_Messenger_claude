"""Results drift: after quarterly results, do the biggest growers (or the biggest first-day jumps) keep beating the
average F&O stock for 1-3 months? Entry at the close of the reaction day (the news already in the price)."""
import json, pickle
from datetime import datetime, time
from pathlib import Path
import numpy as np
import pandas as pd

D = Path(__file__).parent
IST = "Asia/Kolkata"
eps = pd.DataFrame(json.loads((D / "eps.json").read_text()).values())
prices = pickle.load(open(D / "prices.pkl", "rb"))

# a wide table of closes, one column per stock
closes = {}
for sym, bars in prices.items():
    if bars:
        idx = pd.to_datetime([b[0] for b in bars], unit="s", utc=True).tz_convert(IST).normalize().tz_localize(None)
        s = pd.Series([b[4] for b in bars], index=idx)
        closes[sym] = s[~s.index.duplicated(keep="last")]
px = pd.DataFrame(closes).sort_index()
days = px.index
print(f"prices: {px.shape[1]} stocks, {days[0].date()} to {days[-1].date()}")

eps["at"] = pd.to_datetime(eps["at"], format="%d-%b-%Y %H:%M:%S")
eps["qd"] = pd.to_datetime(eps["q"], format="%d-%b-%Y")
eps["value"] = eps["eps"].where(eps["eps"].notna(), eps["pat"])
eps["kind"] = np.where(eps["eps"].notna(), "eps", "pat")
eps = eps.dropna(subset=["value"]).sort_values(["sym", "qd"])

# growth vs the same quarter a year before
prev = eps.assign(qd=eps["qd"] + pd.DateOffset(years=1))[["sym", "qd", "value", "kind"]].rename(columns={"value": "prev", "kind": "pkind"})
prev["qd"] = prev["qd"] + pd.offsets.MonthEnd(0)
eps["qd"] = eps["qd"] + pd.offsets.MonthEnd(0)
ev = eps.merge(prev, on=["sym", "qd"], how="left")
ev = ev[ev["kind"] == ev["pkind"]]
ev["growth"] = (ev["value"] - ev["prev"]) / ev["prev"].abs()
ev = ev[ev["prev"].abs() > 1e-9]
ev["growth"] = ev["growth"].clip(-3, 3)  # loss-to-profit swings etc. capped

def reaction_day(at):
    d = at.normalize()
    i = days.searchsorted(d)
    if i < len(days) and days[i] == d and at.time() < time(15, 30):
        return i
    return days.searchsorted(d + pd.Timedelta(days=1))

rows = []
avg = px.pct_change(fill_method=None)
for _, e in ev.iterrows():
    if e["sym"] not in px: continue
    s = px[e["sym"]]
    r = reaction_day(e["at"])
    if r < 1 or r >= len(days) or pd.isna(s.iloc[r]) or pd.isna(s.iloc[r - 1]): continue
    row = {"sym": e["sym"], "q": e["qd"].date(), "season": e["qd"].strftime("%Y-%m"), "at": e["at"], "growth": e["growth"],
           "react": s.iloc[r] / s.iloc[r - 1] - 1}
    others = px.iloc[r] , px.iloc[r - 1]
    row["react_x"] = row["react"] - np.nanmean(px.iloc[r].values / px.iloc[r - 1].values - 1)
    for h, name in ((21, "1m"), (42, "2m"), (63, "3m")):
        j = r + h
        if j >= len(days) or pd.isna(s.iloc[j]): continue
        ret = s.iloc[j] / s.iloc[r] - 1
        allr = px.iloc[j].values / px.iloc[r].values - 1
        row[name] = ret - np.nanmean(allr)
    rows.append(row)
R = pd.DataFrame(rows)
R.to_csv(D / "events.csv", index=False)
print(f"{len(R)} results with prices, {R['sym'].nunique()} stocks, seasons {R['season'].min()} to {R['season'].max()}\n")

# rank within each results season (quarter end) into 5 groups
for col, label in (("growth", "profit growth vs a year ago"), ("react_x", "first-day price reaction (vs the average stock)")):
    R[col + "_g"] = R.groupby("season")[col].transform(lambda x: pd.qcut(x.rank(method="first"), 5, labels=[1, 2, 3, 4, 5]))
    print(f"By {label}: 1 = weakest fifth, 5 = strongest fifth. Return after the reaction-day close, minus the average F&O stock")
    t = R.groupby(col + "_g", observed=True).agg(results=(col, "size"), median_value=(col, "median"),
        m1=("1m", "mean"), m2=("2m", "mean"), m3=("3m", "mean"), beat3=("3m", lambda x: (x > 0).mean()))
    for c in ("m1", "m2", "m3"): t[c] = (100 * t[c]).round(2).astype(str) + "%"
    t["beat3"] = (100 * t["beat3"]).round(0).astype(int).astype(str) + "%"
    t["median_value"] = (100 * t["median_value"]).round(1).astype(str) + "%"
    print(t.rename(columns={"median_value": "median", "m1": "1 month", "m2": "2 months", "m3": "3 months", "beat3": "beat avg (3m)"}).to_string(), "\n")

# the spread (top fifth minus bottom fifth) per year, for consistency
for col in ("growth", "react_x"):
    R["year"] = pd.to_datetime(R["at"]).dt.year
    top, bot = R[R[col + "_g"] == 5], R[R[col + "_g"] == 1]
    by = pd.DataFrame({"top 3m": top.groupby("year")["3m"].mean(), "bottom 3m": bot.groupby("year")["3m"].mean()})
    by["top - bottom"] = by["top 3m"] - by["bottom 3m"]
    print(f"{col}: by year (3 months, vs average stock)\n", (100 * by).round(2).to_string(), "\n")

both = R[(R["growth_g"] == 5) & (R["react_x_g"] == 5)]
weak = R[(R["growth_g"] == 1) & (R["react_x_g"] == 1)]
print(f"Strong growth AND strong first day: {len(both)} results, 3m {100*both['3m'].mean():+.2f}% vs avg, beat {100*(both['3m']>0).mean():.0f}%")
print(f"Weak growth AND weak first day:     {len(weak)} results, 3m {100*weak['3m'].mean():+.2f}% vs avg, beat {100*(weak['3m']>0).mean():.0f}%")
# random baseline: any result
print(f"All results:                        {len(R)} results, 3m {100*R['3m'].mean():+.2f}% vs avg, beat {100*(R['3m']>0).mean():.0f}%")
