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
