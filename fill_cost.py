"""
Fill cost: the bid-ask spread a real option order pays, which the paper trades (filled at the last or trigger price)
leave out. A buy really fills near the ask and a sell near the bid, so each side of a round trip costs about half the
spread: HALF_SPREAD of the premium.

  * Index options (NIFTY, BANKNIFTY ...): about 0.1% a side (tight spreads, a little slippage on fast moves).
  * Stock options: about 0.75% a side (their ATM spreads are often 1-2% of the premium; the sellers' list,
    sell_candidates.py, measures them per stock).

New trades carry it as "spread_cost", taken out of "net" (auto_trader.close, opt_sell.hedged_trade). Trades from before
23 Dec 2026 get the same estimate when they are read (with_spread), so all results compare like with like.
"""

from __future__ import annotations

INDICES = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "SENSEX", "BANKEX"}
HALF_SPREAD_INDEX = 0.001
HALF_SPREAD_STOCK = 0.0075


def half_spread(underlying: str | None) -> float:
    return HALF_SPREAD_INDEX if str(underlying or "").upper() in INDICES else HALF_SPREAD_STOCK


def cost(underlying: str | None, prices: list[float], qty: float) -> float:
    """₹ lost to the spread over the fills at `prices` (each leg's entry and exit) of `qty` units."""
    return round(half_spread(underlying) * sum(abs(p or 0) for p in prices) * qty, 2)


def of_trade(trade: dict) -> float | None:
    """A recorded option trade's spread cost (None for a stock / futures trade): both legs of a hedged one."""
    if trade.get("strike") is None:
        return None
    qty = trade.get("qty") or 0
    if trade.get("wing_entry") is not None:
        prices = [trade.get("sold_entry"), trade.get("sold_exit"), trade.get("wing_entry"), trade.get("wing_exit")]
    else:
        prices = [trade.get("entry"), trade.get("exit")]
    return cost(trade.get("underlying"), prices, qty)


def with_spread(trades: list[dict]) -> list[dict]:
    """The trades, the older option ones (no "spread_cost" yet) with the estimate taken out of their net."""
    out = []
    for trade in trades:
        if "spread_cost" not in trade:
            spread = of_trade(trade)
            if spread is not None:
                trade = {**trade, "spread_cost": spread, "net": round((trade.get("net") or 0) - spread, 2)}
        out.append(trade)
    return out
