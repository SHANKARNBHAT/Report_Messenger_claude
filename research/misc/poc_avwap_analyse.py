"""Results of poc_avwap_bt.py's features: the signal against all stock-days and against 'below both POCs' days."""
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path(__file__).parent
H = 21
BIG = 0.10

df = pd.read_pickle(OUT / "features.pkl").sort_values(["sym", "date"])
df = df.dropna(subset=["poc1", "poc2", "av200", "av400", "ret", "maxup", "maxdn"]).copy()
# the market's move on the same days: the average stock's 21-day return, for the excess
df["mkt"] = df.groupby("date")["ret"].transform("mean")
df["excess"] = df["ret"] - df["mkt"]
g = df.groupby("sym")
for n in (200, 400):
    prev_c, prev_a = g["close"].shift(), g[f"av{n}"].shift()
    df[f"x{n}"] = (df["close"] > df[f"av{n}"]) & (prev_c <= prev_a)
df["below"] = (df["close"] < df["poc1"]) & (df["close"] < df["poc2"])
df["xany"] = df["x200"] | df["x400"]
df["year"] = df["date"].dt.year


def cooldown(mask: pd.Series) -> pd.Series:
    """Only the first signal of a stock in any 21 trading days (no overlapping months)."""
    keep = pd.Series(False, index=mask.index)
    for sym, idx in df[mask].groupby("sym").groups.items():
        pos = df.index.get_indexer(idx)
        last = -10**9
        for p, i in zip(pos, idx):
            if p - last >= H:
                keep[i] = True
                last = p
    return keep


df = df.reset_index(drop=True)


def stats(sub: pd.DataFrame) -> dict:
    return {"cases": len(sub),
            "up 10%+ (touched)": (sub["maxup"] >= BIG).mean() * 100,
            "down 10%+ (touched)": (sub["maxdn"] <= -BIG).mean() * 100,
            "big move either way": ((sub["maxup"] >= BIG) | (sub["maxdn"] <= -BIG)).mean() * 100,
            "up after 1 month": (sub["ret"] > 0).mean() * 100,
            "avg return": sub["ret"].mean() * 100,
            "avg vs market": sub["excess"].mean() * 100,
            "avg best (high)": sub["maxup"].mean() * 100,
            "avg worst (low)": sub["maxdn"].mean() * 100}


groups = {
    "All stock-days": df.index == df.index,
    "Below 1Y & 2Y POC (any day)": df["below"],
    "Cross above AVWAP 200 (anywhere)": cooldown(df["x200"]),
    "Cross above AVWAP 400 (anywhere)": cooldown(df["x400"]),
    "SIGNAL: below both POCs + cross AVWAP 200": cooldown(df["below"] & df["x200"]),
    "SIGNAL: below both POCs + cross AVWAP 400": cooldown(df["below"] & df["x400"]),
    "SIGNAL: below both POCs + cross either": cooldown(df["below"] & df["xany"]),
}
rows = {k: stats(df[m]) for k, m in groups.items()}
table = pd.DataFrame(rows).T
pd.set_option("display.width", 250)
pd.set_option("display.max_columns", 20)
print(f"{df['sym'].nunique()} stocks, {df['date'].min():%b %Y} to {df['date'].max():%b %Y}")
print(table.round(1).to_string())

sig = df[groups["SIGNAL: below both POCs + cross either"]]
base = df[df["below"]]
by_year = pd.DataFrame({
    "signals": sig.groupby("year").size(),
    "signal big up %": sig.groupby("year")["maxup"].apply(lambda s: (s >= BIG).mean() * 100),
    "below-POC big up %": base.groupby("year")["maxup"].apply(lambda s: (s >= BIG).mean() * 100),
    "all big up %": df.groupby("year")["maxup"].apply(lambda s: (s >= BIG).mean() * 100),
    "signal vs mkt %": sig.groupby("year")["excess"].mean() * 100,
    "below-POC vs mkt %": base.groupby("year")["excess"].mean() * 100,
})
print(by_year.round(1).to_string())

# bootstrap 95% range of the signal's minus the below-POC days' big-up rate
rng = np.random.default_rng(0)
s_up = (sig["maxup"] >= BIG).to_numpy()
b_rate = (base["maxup"] >= BIG).mean()
boot = [rng.choice(s_up, len(s_up)).mean() - b_rate for _ in range(2000)]
print(f"signal big-up minus below-POC days: {100 * (s_up.mean() - b_rate):+.1f} pts, "
      f"95% {100 * np.percentile(boot, 2.5):+.1f} to {100 * np.percentile(boot, 97.5):+.1f}")
s_ex = sig["excess"].to_numpy()
boot = [rng.choice(s_ex, len(s_ex)).mean() for _ in range(2000)]
print(f"signal vs market: {100 * s_ex.mean():+.2f}%, 95% {100 * np.percentile(boot, 2.5):+.2f} to "
      f"{100 * np.percentile(boot, 97.5):+.2f}")
with pd.ExcelWriter(OUT / "poc_avwap_backtest.xlsx") as xw:
    table.round(2).to_excel(xw, sheet_name="Summary")
    by_year.round(2).to_excel(xw, sheet_name="By year")
    sig[["date", "sym", "close", "poc1", "poc2", "av200", "av400", "x200", "x400", "maxup", "maxdn", "ret",
         "excess"]].to_excel(xw, sheet_name="Signals", index=False)
