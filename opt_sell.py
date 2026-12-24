"""
Option SELLING, on paper, beside the option buying (Auto Options selling page).

Same signals, same view, the other option sold: whenever OPT ATM HA, OPT RSI or OPT RSI X buys an option, the
Auto trader also SELLS (writes) the opposite one, naked, 1 lot:
  * a bullish signal (the buyer buys the CE)  -> sell the PE,
  * a bearish signal (the buyer buys the PE)  -> sell the CE,
same underlying, expiry and quantity. The strike: the opposite side's "strikes out" strike
(dhan_data.leg_strike: BANKNIFTY 2 out -> ATM 63200: the buyer's CE 63400, the seller's PE 63000, out of the money).
  * Entry: the sold option's price at the buyer's entry (the close of the minute before it).
  * SL: the sold option's Heikin Ashi high of the 15-minute candle completed at the entry (the higher of it and the
    one before), trailed DOWN to each later completed candle's HA high (the buyer's trail, upside down).
  * Out at the SL (or the minute's open, when it opened above it), else bought back at 3:15 PM the same day:
    every sell is intraday (no naked position carried overnight), OPT RSI X's 4H / Daily ones too.
  * Margin: Dhan's margin calculator for the sell, at the entry (dhan_data.margin), kept with the trade.

HEDGED (from 23 Dec 2026, the user's call): beside each sell, the same side's option HEDGE_STEPS strikes further out of
the money is BOUGHT (the wing: a credit spread, the loss capped at the strikes' gap less the premium taken in), at its
price at the sell's entry, and sold at the minute the sell is bought back. The pair is kept as one more trade, its
system HEDGED[sell system]: entry = the net premium taken in, exit = the net paid to close, both legs' charges. Its
"margin" is what Dhan blocks for the two legs together (its multi-leg calculator, at the entry: span + exposure, less
the hedge benefit; pair_margin); "max_loss" is the most the pair can lose (gap x qty - credit). Until 24 Dec 2026
"margin" was that max loss, about 4x below what a broker blocks (exposure margin comes on top). The naked sell stays
as it was, so the two can be compared.
"""

from __future__ import annotations

from datetime import datetime

import opt_atm
import rsi_cross
import rsi_opt

dd = opt_atm.dd
SYSTEMS = {opt_atm.SYSTEM: "SELL ATM HA", rsi_opt.SYSTEM: "SELL RSI", rsi_cross.SYSTEM: "SELL RSI X"}
BUY_OF = {sell: buy for buy, sell in SYSTEMS.items()}
HEDGED = {"SELL ATM HA": "HEDGED ATM HA", "SELL RSI": "HEDGED RSI", "SELL RSI X": "HEDGED RSI X"}
SELL_OF = {hedged: sell for sell, hedged in HEDGED.items()}
HEDGE_STEPS = 5  # the wing: this many strikes further out of the money than the sold option
OPPOSITE = {"CE": "PE", "PE": "CE"}
MINUTES = opt_atm.MINUTES
SQUARE_OFF = opt_atm.SQUARE_OFF


def short_entry(bars: list[tuple], at: int) -> dict | None:
    """The sell at `at` (seconds, the buyer's entry: a candle end) on the sold option's 1-minute bars:
    {"entry": the close of the minute before, "sl": the HA high of the candle completed then (or of the one before,
    the higher), "candle"}; None without bars or with the SL not above the entry."""
    before = [b for b in bars if b[0] + 60 <= at]
    if not before:
        return None
    entry = before[-1][4]
    candles = opt_atm.group(before)
    ha = opt_atm.heikin_ashi(candles)
    done = [h for c, h in zip(candles, ha) if c["start"] + MINUTES * 60 <= at]
    if not done:
        return None
    sl = max(h["high"] for h in done[-2:])
    if not sl > entry:
        return None
    return {"entry": entry, "sl": sl, "candle": candles[-1]["start"]}


def replay(position: dict, bars: list[tuple], now: datetime) -> dict:
    """A short option position from its entry on: SL trailed down to each completed candle's HA high; bought back
    at the SL or the 3:15 PM square-off. As opt_atm.replay: {"status": "open", "stop", "high", "low", "ltp"} or
    {"status": "closed", "exit", "exit_time" (ms), "reason", "high", "low"}."""
    entered = position["time"] // 1000
    day = datetime.fromtimestamp(entered - 60, dd.IST).date()
    stop, high, low, ltp = position["sl"], position["entry"], position["entry"], position.get("ltp")
    every = opt_atm.group([b for b in bars if b[0] + 60 <= now.timestamp()])
    ha = opt_atm.heikin_ashi(every)
    for c, h in zip(every, ha):
        if c["start"] + MINUTES * 60 <= entered:
            continue
        for bar in c["bars"]:
            if bar[0] + 60 <= entered:
                continue
            moment = datetime.fromtimestamp(bar[0], dd.IST)
            if moment.time() >= SQUARE_OFF or moment.date() > day:
                return {"status": "closed", "exit": bar[1], "exit_time": bar[0] * 1000,
                        "reason": "3:15 PM square-off", "high": high, "low": low}
            if bar[2] >= stop:
                price = max(bar[1], stop)
                return {"status": "closed", "exit": price, "exit_time": (bar[0] + 60) * 1000,
                        "reason": "SL" if stop >= position["sl"] else "Trailing SL",
                        "high": max(high, price), "low": min(low, bar[3])}
            high, low, ltp = max(high, bar[2]), min(low, bar[3]), bar[4]
        if c["start"] + MINUTES * 60 <= now.timestamp():  # completed: trail down to its HA high
            stop = min(stop, h["high"])
    if now.time() >= SQUARE_OFF and now.date() == day or now.date() > day:
        return {"status": "closed", "exit": ltp or position["entry"], "exit_time": int(now.timestamp() * 1000),
                "reason": "3:15 PM square-off", "high": high, "low": low}
    return {"status": "open", "stop": stop, "high": high, "low": low, "ltp": ltp}


def margin_of(security_id: int, qty: int, price: float) -> float | None:
    """The margin Dhan blocks to sell `qty` of the option (span + exposure), or None when it can't say."""
    try:
        got = dd.margin(security_id, qty, price, side="SELL")
    except dd.DhanError:
        return None
    for key in ("totalMargin", "total_margin"):
        if got.get(key):
            return round(float(got[key]), 2)
    parts = [got.get(k) for k in ("spanMargin", "exposureMargin")]
    return round(sum(float(p) for p in parts if p), 2) if any(parts) else None


def pair_margin(sell_id: int, wing_id: int, qty: int, sell_price: float, wing_price: float) -> float | None:
    """What Dhan blocks for the sell and its wing held together (dhan_data.margin_multi), or None when it can't say."""
    try:
        got = dd.margin_multi([{"security_id": sell_id, "side": "SELL", "qty": qty, "price": sell_price},
                               {"security_id": wing_id, "side": "BUY", "qty": qty, "price": wing_price}])
    except dd.DhanError:
        return None
    total = got.get("totalMargin") or got.get("total_margin")
    return round(float(total), 2) if total else None


def max_loss(gap: float, qty: int, credit: float) -> float:
    """The most a credit spread can lose: the strikes' gap less the premium taken in, times the quantity."""
    return round(max(gap * qty - credit * qty, 0), 2)


def wing_strike(sold: float, side: str, step: float) -> float:
    """The hedge's strike: HEDGE_STEPS strikes further out of the money than the sold one (CE above, PE below)."""
    return sold + HEDGE_STEPS * step * (1 if side == "CE" else -1)


def find_wing(underlying: dict, expiry: str, sold: float, side: str) -> tuple[float, int] | None:
    """(strike, security id) of the wing in the option chain, the listed strike nearest wing_strike beyond the sold
    one; None when the chain has none out there."""
    import time

    time.sleep(3)  # Dhan allows one option chain request every 3 seconds
    _, rows = dd.option_chain(expiry, underlying)
    want = wing_strike(sold, side, underlying["step"])
    beyond = [r for r in rows if r.get(f"{side.lower()}_id") and (r["strike"] > sold if side == "CE" else r["strike"] < sold)]
    if not beyond:
        return None
    row = min(beyond, key=lambda r: abs(r["strike"] - want))
    return row["strike"], int(row[f"{side.lower()}_id"])


def price_at(bars: list[tuple], at: int) -> float | None:
    """The option's price at `at` (seconds): the close of the last minute that ended by then."""
    done = [b for b in bars if b[0] + 60 <= at]
    return done[-1][4] if done else None


def hedged_trade(sell: dict, exit_price: float, exit_ms: int, reason: str, wing_exit: float, charges) -> dict:
    """The sell and its wing as one trade (see HEDGED); `charges`: opt_atm.charges."""
    hedge, qty = sell["hedge"], sell["qty"]
    credit, debit = sell["entry"] - hedge["entry"], exit_price - wing_exit
    gross = (credit - debit) * qty
    cost = charges(exit_price * qty, sell["entry"] * qty) + charges(hedge["entry"] * qty, wing_exit * qty)
    import fill_cost  # both legs pay the bid-ask spread on the way in and out

    spread = fill_cost.cost(sell.get("underlying"), [sell["entry"], exit_price, hedge["entry"], wing_exit], qty)
    gap = abs(hedge["strike"] - sell["strike"])
    return {
        "id": f"{sell['id']}-H", "symbol": f"{sell['symbol']} / {hedge['strike']:g}", "side": "SELL",
        "lots": sell["lots"], "qty": qty, "entry": round(credit, 2), "exit": round(debit, 2),
        "entry_time": sell["time"], "exit_time": exit_ms, "reason": reason, "source": sell["source"],
        "timeframes": sell.get("timeframes", []), "system": HEDGED[sell["system"]], "style": "opt_sell",
        "passed": False, "carried": False, "sl": sell["sl"], "tp": None, "strategies": sell.get("strategies", []),
        "gross": round(gross, 2), "charges": round(cost, 2), "net": round(gross - cost - spread, 2),
        "spread_cost": spread, "margin": hedge.get("margin"), "max_loss": max_loss(gap, qty, credit),
        "wing_strike": hedge["strike"], "wing_entry": hedge["entry"], "wing_exit": round(wing_exit, 2),
        "sold_entry": sell["entry"], "sold_exit": round(exit_price, 2),
        **{k: sell[k] for k in ("underlying", "expiry", "strike", "otm", "frame", "mirror_of", "leg", "context")
           if sell.get(k) is not None},
    }
