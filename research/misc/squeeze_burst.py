import numpy as np, pandas as pd

d = pd.read_pickle("yahoo_daily8.pkl")
frames = []
for s, df in d.items():
    df = df.dropna().copy()
    if len(df) < 300:
        continue
    df.index = pd.to_datetime(df.index).tz_localize(None)
    o, h, l, c = df.Open, df.High, df.Low, df.Close
    r = np.log(c).diff()
    r = r.where(r.abs() < 0.25)            # drop split jumps
    rv20 = r.rolling(20, min_periods=18).std().shift(1) * np.sqrt(252)
    rv250 = r.rolling(250, min_periods=200).std().shift(1) * np.sqrt(252)
    box_hi = h.rolling(20).max().shift(1)
    box_lo = l.rolling(20).min().shift(1)
    pc = c.shift(1)
    inside = (pc <= box_hi) & (pc >= box_lo)
    gap = o / pc - 1
    up = (o > box_hi) & inside
    dn = (o < box_lo) & inside
    f = pd.DataFrame({
        "stock": s, "ratio": rv20 / rv250, "gap": gap,
        "dir": np.where(up, 1, np.where(dn, -1, 0)),
        "r0": c / o - 1,                       # open -> same-day close
        "r5": c.shift(-4) / o - 1,             # open -> close of day 5
        "r20": c.shift(-19) / o - 1,
        "back_in": ((c < box_hi) & up) | ((c > box_lo) & dn),   # closed back in box day 1
        "back5": None,
    }, index=df.index)
    # back inside the box at any close within 5 days
    lo5 = c[::-1].rolling(5, min_periods=1).min()[::-1]
    hi5 = c[::-1].rolling(5, min_periods=1).max()[::-1]
    f["back5"] = (up & (lo5 < box_hi)) | (dn & (hi5 > box_lo))
    f = f[(gap.abs() < 0.2) & rv250.gt(0.05) & rv20.gt(0.02)]
    frames.append(f)

a = pd.concat(frames).dropna(subset=["ratio", "r0"])
a["date"] = a.index
# market adjust: subtract that day's average across all stocks for each horizon
for k in ("r0", "r5", "r20"):
    a[k + "a"] = a[k] - a.groupby("date")[k].transform("mean")
a["pct"] = a.groupby("date")["ratio"].rank(pct=True)
a["sq"] = a.pct <= 0.2

b = a[a.dir != 0].copy()
for k in ("r0a", "r5a", "r20a"):
    b[k + "s"] = b[k] * b.dir          # signed: + = continued in burst direction
    b[k[:-1] + "abs"] = b[k[:-1]].abs()

rng = np.random.default_rng(0)
def ci(x, dates, n=1000):
    g = pd.Series(x.values, index=dates.values).groupby(level=0).agg(["sum", "count"])
    s, cnt = g["sum"].values, g["count"].values
    idx = rng.integers(0, len(g), (n, len(g)))
    m = s[idx].sum(1) / cnt[idx].sum(1)
    return np.percentile(m, [2.5, 97.5])

def show(name, x):
    x = x.dropna(subset=["r20as"])
    out = [f"{name:28s} n={len(x):5d}"]
    for k in ("r0as", "r5as", "r20as"):
        lo, hi = ci(x[k], x.date.dt.to_period("M"))
        out.append(f"{k[:-2]}: {x[k].mean()*100:+.2f}% [{lo*100:+.2f},{hi*100:+.2f}]")
    out.append(f"|20d| {x.r20abs.mean()*100:.1f}%  back day1 {x.back_in.mean()*100:.0f}%  back<=5d {x.back5.astype(bool).mean()*100:.0f}%  "
               f"win20 {(x.r20as>0).mean()*100:.0f}%")
    print("  ".join(out))

print("Market-adjusted, signed in burst direction (+ = kept going). CI = 95%, month-clustered.\n")
show("Squeezed bursts (all)", b[b.sq])
show("  up", b[b.sq & (b.dir == 1)])
show("  down", b[b.sq & (b.dir == -1)])
show("Not-squeezed bursts", b[~b.sq])
show("  up", b[~b.sq & (b.dir == 1)])
show("  down", b[~b.sq & (b.dir == -1)])
show("Squeezed, gap>=1%", b[b.sq & (b.gap.abs() >= 0.01)])
show("Squeezed, gap>=2%", b[b.sq & (b.gap.abs() >= 0.02)])
show("Not-sq, gap>=2%", b[~b.sq & (b.gap.abs() >= 0.02)])
base = a[a.sq].dropna(subset=["r20"])
print(f"\nAll squeezed stock-days, no burst filter: |20d move| {base.r20.abs().mean()*100:.1f}%  (n={len(base)})")
nb = a[~a.sq].dropna(subset=["r20"])
print(f"All non-squeezed stock-days: |20d move| {nb.r20.abs().mean()*100:.1f}%")
b.to_pickle("squeeze_bursts.pkl")
print("years", b.date.min().date(), b.date.max().date(), "squeezed bursts per month ~", round(b.sq.sum() / b.date.dt.to_period('M').nunique(), 1))
