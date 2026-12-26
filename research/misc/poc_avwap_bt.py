"""Backtest: close below the 1Y AND 2Y POC and crossing above the AVWAP 200d / 400d -> a big move the next month?

F&O stocks, Yahoo daily candles (split adjusted), up to 10 years. On each day t, from data up to t only:
  1Y / 2Y POC: volume_profile.levels over the 12 / 24 months to t (each day's volume spread over its range)
  AVWAP n: sum(typical * volume) / sum(volume) over the n trading days to t (typical = (h + l + c) / 3)
  cross above: close_t > AVWAP_t and close_{t-1} <= AVWAP_{t-1}
Outcome over the next 21 trading days from the close of t: highest high, lowest low, the close on day 21.
"""
import sys, pickle, time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

APP = r"C:\Users\shank\Report_Messenger_claude"
sys.path.insert(0, APP)
OUT = Path(__file__).parent
CACHE = OUT / "yahoo_daily.pkl"
H = 21  # trading days ahead ("that month")
POC_EVERY = 1


def fetch():
    import volume_profile as vp
    if CACHE.exists():
        return pickle.loads(CACHE.read_bytes())
    data = {}
    for s in vp.symbols():
        try:
            b = vp.yahoo_bars(s, "1d", range="10y")
            b.index = b.index.tz_localize(None).normalize()
            b = b[~b.index.duplicated(keep="last")]
            if len(b) > 600:
                data[s] = b
        except Exception as e:
            print("skip", s, e)
        time.sleep(0.2)
    CACHE.write_bytes(pickle.dumps(data))
    return data


def features(args):
    sym, b = args
    import volume_profile as vp
    b = b[b["volume"] > 0].copy()
    if len(b) < 600:
        return None
    h, l, c, v = (b[k].to_numpy(float) for k in ("high", "low", "close", "volume"))
    tp = (h + l + c) / 3
    pv = pd.Series(tp * v)
    vol = pd.Series(v)
    out = pd.DataFrame(index=b.index)
    out["close"] = c
    for n in (200, 400):
        out[f"av{n}"] = (pv.rolling(n).sum() / vol.rolling(n).sum()).to_numpy()
    idx = b.index
    p1, p2 = np.full(len(b), np.nan), np.full(len(b), np.nan)
    first_ok = idx[0] + pd.DateOffset(months=24)
    for i in range(len(b)):
        t = idx[i]
        if t < first_ok:
            continue
        for months, arr in ((12, p1), (24, p2)):
            lo = idx.searchsorted(t - pd.DateOffset(months=months) + pd.Timedelta(days=1))
            got = vp.levels(b.iloc[lo:i + 1])
            arr[i] = got["POC"] if got else np.nan
    out["poc1"], out["poc2"] = p1, p2
    # forward 21 days
    hs, ls = pd.Series(h), pd.Series(l)
    out["maxup"] = (hs[::-1].rolling(H).max()[::-1].shift(-1).to_numpy() / c - 1)
    out["maxdn"] = (ls[::-1].rolling(H).min()[::-1].shift(-1).to_numpy() / c - 1)
    out["ret"] = pd.Series(c).shift(-H).to_numpy() / c - 1
    out["sym"] = sym
    return out


def main():
    data = fetch()
    print(len(data), "stocks")
    t0 = time.time()
    with ProcessPoolExecutor() as ex:
        frames = [f for f in ex.map(features, data.items(), chunksize=2) if f is not None]
    print(f"features {time.time() - t0:.0f}s")
    df = pd.concat(frames).reset_index(names="date")
    df.to_pickle(OUT / "features.pkl")


if __name__ == "__main__":
    main()
