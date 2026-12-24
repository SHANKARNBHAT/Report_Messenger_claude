"""Option maths: Black-Scholes prices and Greeks, a strategy's payoff at expiry and before it, max profit / loss,
breakevens and the chance of ending in profit.

A leg is a dict: {"side": "SELL" / "BUY", "kind": "CE" / "PE", "strike": float, "qty": int (units, lots × lot size),
"price": float (premium per unit at entry), "iv": float (implied volatility in %, e.g. 14.2)}.
P&L is in rupees for the whole position."""

from __future__ import annotations

import math
from datetime import date, datetime, time

import numpy as np
from scipy.stats import norm

RATE = 0.065  # risk-free rate a year (about the Indian T-bill yield)
EXPIRY_TIME = time(15, 30)
YEAR_DAYS = 365.0


def years_left(expiry: str, now: datetime) -> float:
    """Time to expiry (15:30 IST on the expiry day) in years, at least a minute."""
    end = datetime.combine(date.fromisoformat(expiry), EXPIRY_TIME, tzinfo=now.tzinfo)
    return max((end - now).total_seconds(), 60) / (YEAR_DAYS * 86400)


def sign(leg: dict) -> int:
    return 1 if leg["side"] == "BUY" else -1


def bs_price(spot, strike, t, iv_pct, kind, rate=RATE):
    """Black-Scholes premium; spot may be an array."""
    spot = np.asarray(spot, dtype=float)
    sigma = max(iv_pct, 0.01) / 100
    if t <= 0:
        return np.maximum(spot - strike, 0) if kind == "CE" else np.maximum(strike - spot, 0)
    with np.errstate(divide="ignore", invalid="ignore"):
        d1 = (np.log(np.maximum(spot, 1e-9) / strike) + (rate + sigma ** 2 / 2) * t) / (sigma * math.sqrt(t))
    d2 = d1 - sigma * math.sqrt(t)
    if kind == "CE":
        return spot * norm.cdf(d1) - strike * math.exp(-rate * t) * norm.cdf(d2)
    return strike * math.exp(-rate * t) * norm.cdf(-d2) - spot * norm.cdf(-d1)


def greeks(spot: float, strike: float, t: float, iv_pct: float, kind: str, rate=RATE) -> dict:
    """Per unit, for a bought option: delta, gamma, theta (₹ a day), vega (₹ per 1 point of IV)."""
    sigma = max(iv_pct, 0.01) / 100
    t = max(t, 1e-6)
    d1 = (math.log(spot / strike) + (rate + sigma ** 2 / 2) * t) / (sigma * math.sqrt(t))
    d2 = d1 - sigma * math.sqrt(t)
    pdf = norm.pdf(d1)
    gamma = pdf / (spot * sigma * math.sqrt(t))
    vega = spot * pdf * math.sqrt(t) / 100
    if kind == "CE":
        delta = norm.cdf(d1)
        theta = -spot * pdf * sigma / (2 * math.sqrt(t)) - rate * strike * math.exp(-rate * t) * norm.cdf(d2)
    else:
        delta = norm.cdf(d1) - 1
        theta = -spot * pdf * sigma / (2 * math.sqrt(t)) + rate * strike * math.exp(-rate * t) * norm.cdf(-d2)
    return {"delta": delta, "gamma": gamma, "theta": theta / YEAR_DAYS, "vega": vega}


def position_greeks(legs: list[dict], spot: float, t: float) -> dict:
    """The whole position's Greeks in rupees: delta in units of the underlying (× qty), theta ₹/day, vega ₹/IV point."""
    total = {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}
    for leg in legs:
        g = greeks(spot, leg["strike"], t, leg["iv"], leg["kind"])
        for k in total:
            total[k] += sign(leg) * leg["qty"] * g[k]
    return total


def payoff_at_expiry(legs: list[dict], spots) -> np.ndarray:
    spots = np.asarray(spots, dtype=float)
    out = np.zeros_like(spots)
    for leg in legs:
        intrinsic = np.maximum(spots - leg["strike"], 0) if leg["kind"] == "CE" else np.maximum(leg["strike"] - spots, 0)
        out += sign(leg) * leg["qty"] * (intrinsic - leg["price"])
    return out


def payoff_before(legs: list[dict], spots, t: float, iv_shift: float = 0.0) -> np.ndarray:
    """P&L if the position were closed at these spots with `t` years left (each leg's IV, moved by iv_shift points)."""
    spots = np.asarray(spots, dtype=float)
    out = np.zeros_like(spots)
    for leg in legs:
        now = bs_price(spots, leg["strike"], t, leg["iv"] + iv_shift, leg["kind"])
        out += sign(leg) * leg["qty"] * (now - leg["price"])
    return out


def grid(legs: list[dict], spot: float, points: int = 801) -> np.ndarray:
    strikes = [leg["strike"] for leg in legs] or [spot]
    low, high = min(strikes + [spot]), max(strikes + [spot])
    pad = max(high - low, spot * 0.05)
    return np.linspace(max(low - 1.5 * pad, 0.01), high + 1.5 * pad, points)


def stats(legs: list[dict], spot: float, t: float, atm_iv: float) -> dict:
    """Net premium, max profit / loss (None = unlimited), breakevens and the chance of a profit at expiry."""
    xs = grid(legs, spot, 4001)
    pnl = payoff_at_expiry(legs, xs)
    call_slope = sum(sign(l) * l["qty"] for l in legs if l["kind"] == "CE")  # P&L per ₹1 rise far above all strikes
    at_zero = float(payoff_at_expiry(legs, [0.0])[0])
    max_profit = None if call_slope > 0 else float(max(pnl.max(), at_zero))
    max_loss = None if call_slope < 0 else float(min(pnl.min(), at_zero))
    breakevens = []
    for i in np.nonzero(np.diff(np.sign(pnl)))[0]:
        x0, x1, y0, y1 = xs[i], xs[i + 1], pnl[i], pnl[i + 1]
        breakevens.append(float(x0 - y0 * (x1 - x0) / (y1 - y0)) if y1 != y0 else float(x0))
    # chance of profit: the expiry price lognormal around the spot with the ATM IV
    sigma = max(atm_iv, 0.01) / 100 * math.sqrt(max(t, 1e-6))
    edges = np.concatenate([[0.0], (xs[1:] + xs[:-1]) / 2, [np.inf]])
    with np.errstate(divide="ignore"):
        z = (np.log(np.maximum(edges, 1e-12) / spot) + sigma ** 2 / 2) / sigma
    prob = np.diff(norm.cdf(z))
    pop = float(prob[pnl > 0].sum())
    credit = -sum(sign(l) * l["qty"] * l["price"] for l in legs)
    return {"credit": credit, "max_profit": max_profit, "max_loss": max_loss, "breakevens": breakevens, "pop": pop}
