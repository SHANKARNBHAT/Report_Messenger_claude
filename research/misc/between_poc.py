"""Do F&O stocks whose price sits between the current-year POC (last 252 days) and the previous-year POC (the 252
before) go sideways the next month, more than their own recent volatility says?  Monthly samples, ~8 years."""
import json, sys, math
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import volume_profile as vp

HERE = Path(__file__).parent
DATA = HERE / "yahoo_daily8.pkl"


def download():
    import truststore; truststore.inject_into_ssl()
    import yfinance as yf
    syms = sorted(json.load(open(r"C:\Users\shank\Report_Messenger_claude\strike_steps.json", encoding="utf-8"))["steps"])
    raw = yf.download([s + ".NS" for s in syms], period="8y", interval="1d", group_by="ticker", auto_adjust=True,
                      threads=True, progress=False)
    out = {}
    for s in syms:
        try:
            d = raw[s + ".NS"].dropna()
        except KeyError:
            continue
        if len(d) > 600:
            out[s] = d[["Open", "High", "Low", "Close", "Volume"]]
    pd.to_pickle(out, DATA)
    return out


def poc(d: pd.DataFrame) -> float | None:
    d = d[d["Volume"] > 0]
    if len(d) < 200:
        return None
    step = float(d["Close"].iloc[-1]) * 0.0025
    edges, bins = vp.profile(d["High"].to_numpy(float), d["Low"].to_numpy(float), d["Volume"].to_numpy(float), step)
    i, _, _ = vp.value_area(bins)
    return float(edges[i] + edges[i + 1]) / 2


def samples(data: dict) -> pd.DataFrame:
    rows = []
    for s, d in data.items():
        d = d.copy()
        lr = np.log(d["Close"]).diff()
        ends = d.groupby(d.index.to_period("M")).tail(1).index  # month ends
        pos = {t: i for i, t in enumerate(d.index)}
        for t in ends:
            i = pos[t]
            if i < 504 or i + 21 >= len(d):
                continue
            cur, prev = poc(d.iloc[i - 251:i + 1]), poc(d.iloc[i - 503:i - 251])
            if not cur or not prev:
                continue
            c = float(d["Close"].iloc[i])
            past = lr.iloc[i - 19:i + 1].std() * math.sqrt(252)
            fut_d = d.iloc[i + 1:i + 22]
            fut = lr.iloc[i + 1:i + 22].std() * math.sqrt(252)
            lo, hi = min(cur, prev), max(cur, prev)
            tp = (d["High"] + d["Low"] + d["Close"]) / 3 * d["Volume"]
            a200 = tp.iloc[i - 199:i + 1].sum() / d["Volume"].iloc[i - 199:i + 1].sum()
            a400 = tp.iloc[i - 399:i + 1].sum() / d["Volume"].iloc[i - 399:i + 1].sum()
            alo, ahi = min(a200, a400), max(a200, a400)
            rows.append(dict(sym=s, t=t, close=c, cur=cur, prev=prev, gap=100 * (hi - lo) / c,
                             between=lo < c < hi, past_rv=past, fut_rv=fut, rv_ratio=fut / past if past else np.nan,
                             range21=100 * (fut_d["High"].max() - fut_d["Low"].min()) / c,
                             ret21=100 * (float(fut_d["Close"].iloc[-1]) / c - 1),
                             stayed=lo <= fut_d["Low"].min() and fut_d["High"].max() <= hi,
                             a_between=alo < c < ahi, a_gap=100 * (ahi - alo) / c,
                             a_stayed=alo <= fut_d["Low"].min() and fut_d["High"].max() <= ahi))
    return pd.DataFrame(rows)


if __name__ == "__main__":
    data = pd.read_pickle(DATA) if DATA.exists() else download()
    print("stocks", len(data))
    ev = samples(data)
    ev.to_pickle(HERE / "between_poc.pkl")
    print(len(ev), ev["t"].min(), ev["t"].max(), "between share", round(ev["between"].mean(), 3))
