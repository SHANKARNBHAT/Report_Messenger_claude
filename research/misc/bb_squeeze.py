import numpy as np, pandas as pd

d = pd.read_pickle("yahoo_daily8.pkl")
frames = []
for s, df in d.items():
    df = df.dropna().copy()
    if len(df) < 300:
        continue
    df.index = pd.to_datetime(df.index).tz_localize(None)
    o, h, l, c = df.Open, df.High, df.Low, df.Close
    jump = (np.log(c).diff().abs() > 0.25)
    ma = c.rolling(20).mean(); sd = c.rolling(20).std(ddof=0)
    up_b, lo_b = ma + 2 * sd, ma - 2 * sd
    width = (4 * sd / ma)
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(20).mean()
    kc_up, kc_lo = ma + 1.5 * atr, ma - 1.5 * atr
    # all conditions known at yesterday's close
    sq_w = (width <= width.rolling(125).min() * 1.0001).shift(1).astype("boolean")       # narrowest in 6 months
    sq_w_recent = sq_w.rolling(5, min_periods=1).max().astype(bool)                       # ...within the last 5 days
    sq_k = ((up_b < kc_up) & (lo_b > kc_lo)).shift(1).astype("boolean")                   # TTM: BB inside Keltner
    sq_k_recent = sq_k.rolling(5, min_periods=1).max().astype(bool)
    U, L, pc = up_b.shift(1), lo_b.shift(1), c.shift(1)
    inside = (pc <= U) & (pc >= L)
    # trigger A: open outside yesterday's band (pre-open)
    dir_o = np.where((o > U) & inside, 1, np.where((o < L) & inside, -1, 0))
    # trigger B: close outside today's band (entry next open)
    inside_c = (pc <= U) & (pc >= L)
    dir_c = np.where((c > up_b) & inside_c, 1, np.where((c < lo_b) & inside_c, -1, 0))
    no = o.shift(-1)
    bad = jump.rolling(25, min_periods=1).max().shift(-20).fillna(0).astype(bool) | jump.rolling(25, min_periods=1).max().astype(bool)
    f = pd.DataFrame({
        "stock": s, "sq_w": sq_w_recent, "sq_k": sq_k_recent, "dir_o": dir_o, "dir_c": dir_c,
        # A: from open
        "a0": c / o - 1, "a5": c.shift(-4) / o - 1, "a20": c.shift(-19) / o - 1,
        # B: from next open
        "b5": c.shift(-5) / no - 1, "b20": c.shift(-20) / no - 1,
        "midA": ((c.shift(-4) - ma.shift(-4)) * np.sign(dir_o) < 0),   # back past the middle band by day 5
    }, index=df.index)
    f = f[~bad & width.notna()]
    frames.append(f.iloc[130:])

a = pd.concat(frames)
a["date"] = a.index
for k in ("a0", "a5", "a20", "b5", "b20"):
    a[k] = a[k] - a.groupby("date")[k].transform("mean")   # market-adjusted
rng = np.random.default_rng(0)

def ci(x, m, n=1000):
    g = pd.DataFrame({"x": x.values, "m": m.values}).groupby("m")["x"].agg(["sum", "count"])
    i = rng.integers(0, len(g), (n, len(g)))
    v = g["sum"].values[i].sum(1) / g["count"].values[i].sum(1)
    return np.percentile(v, [2.5, 97.5]) * 100

def show(name, x, dcol, keys):
    x = x[x[dcol] != 0].dropna(subset=[keys[-1]])
    m = x.date.dt.to_period("M"); sgn = x[dcol]
    out = [f"{name:34s} n={len(x):5d}"]
    for k in keys:
        lo, hi = ci(x[k] * sgn, m)
        out.append(f"{k}: {(x[k]*sgn).mean()*100:+.2f} [{lo:+.2f},{hi:+.2f}]")
    out.append(f"|20d| {x[keys[-1]].abs().mean()*100:.1f}  win {((x[keys[-1]]*sgn)>0).mean()*100:.0f}%")
    print("  ".join(out))

print("A: OPEN outside yesterday's band (pre-open burst); returns from the open, market-adj, signed\n")
for nm, mask in [("BB width 6-month low (last 5d)", a.sq_w), ("TTM: BB inside Keltner (last 5d)", a.sq_k),
                 ("both", a.sq_w & a.sq_k), ("no squeeze", ~a.sq_w & ~a.sq_k)]:
    show(nm, a[mask], "dir_o", ["a0", "a5", "a20"])
    for dv, t in ((1, "  up"), (-1, "  down")):
        show(t, a[mask & (a.dir_o == dv)], "dir_o", ["a0", "a5", "a20"])
print("\nB: CLOSE outside the band, bought next open; market-adj, signed\n")
for nm, mask in [("BB width 6-month low (last 5d)", a.sq_w), ("TTM: BB inside Keltner (last 5d)", a.sq_k),
                 ("both", a.sq_w & a.sq_k), ("no squeeze", ~a.sq_w & ~a.sq_k)]:
    show(nm, a[mask], "dir_c", ["b5", "b20"])
    for dv, t in ((1, "  up"), (-1, "  down")):
        show(t, a[mask & (a.dir_c == dv)], "dir_c", ["b5", "b20"])
print("\nmonths:", a.date.dt.to_period('M').nunique())
