"""
Strategy scorecard: is a strategy's result real, or luck? For each strategy's closed trades:

  * Avg per trade and its 95% range: the trading days are resampled (bootstrap, BOOT times), so a day of many
    trades that all went the same way counts as the one bet it was.
  * Verdict, by rules fixed in advance (so strategies don't pile up):
      ✅ Proven      at least MIN_TRADES trades and the whole range above 0
      ❌ Losing      at least MIN_TRADES trades and the whole range below 0
      ➖ No edge yet at least MIN_TRADES trades and the range still spans 0
      🧪 Testing     fewer than MIN_TRADES trades (the count shown)
    BACKTESTS adds what the walk-forward tests found, where they cover the strategy.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

MIN_TRADES = 100
BOOT = 2000
# What longer backtests found (see the memory notes / walk_forward_auto.py), shown beside the paper verdict.
BACKTESTS = {
    "RSI": "5y walk-forward: no edge over the average stock",
    "RSI 4H": "5y walk-forward: no edge over the average stock",
    "RSI Daily": "5y walk-forward: no edge over the average stock",
}


def day_range(net: pd.Series, days: pd.Series, seed: int = 0) -> tuple[float, float]:
    """95% range of the average net per trade, the trading days resampled."""
    per_day = pd.DataFrame({"net": net.values, "day": days.values}).groupby("day")["net"].agg(["sum", "count"])
    if len(per_day) < 2:
        return float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, len(per_day), (BOOT, len(per_day)))
    means = per_day["sum"].values[pick].sum(1) / per_day["count"].values[pick].sum(1)
    low, high = np.percentile(means, [2.5, 97.5])
    return float(low), float(high)


def verdict(n: int, low: float, high: float) -> str:
    if n < MIN_TRADES or np.isnan(low):
        return f"🧪 Testing · {n}/{MIN_TRADES} trades"
    if low > 0:
        return "✅ Proven"
    if high < 0:
        return "❌ Losing"
    return "➖ No edge yet"


def drawdown(net: pd.Series) -> float:
    running = net.cumsum()
    return float((running - running.cummax().clip(lower=0)).min())


def table(trades: pd.DataFrame, by: str = "Strategy") -> pd.DataFrame:
    """One row per `by` value: trades, days, net, avg per trade and its range, win rate, worst trade, max drawdown,
    verdict and backtest note. `trades` needs net, exit_time and Date."""
    rows = []
    for name, group in trades.groupby(by, sort=False):
        group = group.sort_values("exit_time")
        n = len(group)
        low, high = day_range(group["net"], group["Date"])
        rows.append({
            by: name,
            "Verdict": verdict(n, low, high),
            "Trades": n,
            "Days": group["Date"].nunique(),
            "Net ₹": round(float(group["net"].sum())),
            "Avg per trade ₹": round(float(group["net"].mean())),
            "Range low ₹": None if np.isnan(low) else round(low),
            "Range high ₹": None if np.isnan(high) else round(high),
            "Win %": round(100 * float((group["net"] > 0).mean()), 1),
            "Worst trade ₹": round(float(group["net"].min())),
            "Max drawdown ₹": round(drawdown(group["net"])),
            "Spread paid ₹": round(float(group["spread_cost"].sum())) if "spread_cost" in group else 0,
            "Backtest": BACKTESTS.get(group["system"].iloc[0] if "system" in group else name, ""),
        })
    out = pd.DataFrame(rows)
    return out.sort_values(["Trades"], ascending=False, ignore_index=True) if not out.empty else out


def equity(trades: pd.DataFrame, by: str = "Strategy") -> pd.DataFrame:
    """Running net by day, one column per `by` value (for a line chart)."""
    daily = trades.groupby(["Date", by])["net"].sum().unstack(by).fillna(0).sort_index()
    return daily.cumsum()


# Market context buckets (market_context.py, on trades from 23 Dec 2026): field -> (label, edges, bucket names)
CONTEXT = {
    "vix": ("India VIX", [12, 15, 20], ["under 12", "12–15", "15–20", "20+"]),
    "nifty_sma20": ("NIFTY vs its 20-day average %", [-2, 0, 2], ["below −2%", "−2% to 0", "0 to +2%", "above +2%"]),
    "dte": ("Days to expiry", [2, 5, 11], ["0–1", "2–4", "5–10", "11+"]),
    "range_pct": ("Expected NIFTY range %", [1, 1.5, 2], ["under 1%", "1–1.5%", "1.5–2%", "2%+"]),
}


def by_context(trades: pd.DataFrame, field: str) -> pd.DataFrame:
    """Trades, net, avg per trade and win % in each bucket of a context field; empty without context."""
    if "context" not in trades:
        return pd.DataFrame()
    label, edges, names = CONTEXT[field]
    values = trades["context"].map(lambda c: c.get(field) if isinstance(c, dict) else None)
    keep = values.notna()
    if not keep.any():
        return pd.DataFrame()
    bucket = pd.cut(values[keep].astype(float), [-np.inf, *edges, np.inf], labels=names, right=False)
    g = trades[keep].assign(**{label: bucket}).groupby(label, observed=True)["net"]
    return pd.DataFrame({"Trades": g.size(), "Net ₹": g.sum().round(), "Avg per trade ₹": g.mean().round(),
                         "Win %": g.apply(lambda n: round(100 * (n > 0).mean(), 1))})


def show_context(trades: pd.DataFrame, key: str) -> None:
    """A picker of the context fields and its table (Streamlit)."""
    import streamlit as st

    field = st.segmented_control("Market context", list(CONTEXT), format_func=lambda f: CONTEXT[f][0],
                                 default="vix", key=key) or "vix"
    table = by_context(trades, field)
    if table.empty:
        st.caption("No trades with market context yet: it's recorded on trades entered from 23 Dec 2026.")
    else:
        st.dataframe(table, width="stretch")
        st.caption("Context at entry (within one 15-minute run of it). Small buckets mean little: wait for 30+ trades a "
                   "bucket before reading anything into them.")
