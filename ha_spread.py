"""
ATR SPREAD: the user's hedged trade for a small account (24 Dec 2026), on paper.

Same entries as OPT ATM HA (the 15-minute Heikin Ashi entry on NIFTY and BANKNIFTY), traded as a credit spread
with a fixed worst case instead of a bought option with a stop:
  * a bullish entry (OPT ATM HA buys the CE) -> SELL a PE below the price and BUY a PE further down,
    a bearish entry (it buys the PE)         -> SELL a CE above the price and BUY a CE further up;
  * the sold strike: at least ATR_SHARE x the index's daily ATR (14 days) from the ATM, so an 800-point daily range
    puts it 360 points out (the user's "at least 300-400 points"); the bought one PROTECT strikes further out;
  * no stop loss: the bought option caps the loss (the strikes' gap less the credit), so a spike can't shake the
    trade out; both legs closed at 3:15 PM the same day;
  * 1 lot, one pair at a time per index; Dhan's margin for the pair (multi-leg calculator) and its max loss are kept.

The pair is one position (system SYSTEM) while open and one trade when closed: entry = the net credit, exit = the
net paid to close, both legs' charges and bid-ask spread, its id ends in "-H" like the other hedged trades.
"""

from __future__ import annotations

from datetime import datetime, time

import fill_cost
import opt_atm
import opt_sell

dd = opt_atm.dd
SYSTEM = "ATR SPREAD"
ATR_SHARE = 0.45  # the sold strike: at least this share of the daily ATR from the ATM
ATR_DAYS = 14
PROTECT = 2  # the bought option: this many strikes beyond the sold one
SQUARE_OFF = time(15, 15)
_atr: dict[str, float] = {}  # per run


def daily_atr(underlying: dict) -> float | None:
    """The index's average true range over the last ATR_DAYS completed days (simple average)."""
    name = underlying["name"]
    if name not in _atr:
        bars = dd.daily_candles(underlying["id"], days=ATR_DAYS * 2 + 10, instrument="INDEX", segment="IDX_I")
        today = datetime.now(dd.IST).date()
        bars = [b for b in bars if datetime.fromtimestamp(b[0], dd.IST).date() < today]
        ranges = [max(b[2], prev[4]) - min(b[3], prev[4]) for prev, b in zip(bars, bars[1:])][-ATR_DAYS:]
        if len(ranges) < ATR_DAYS // 2:
            return None
        _atr[name] = sum(ranges) / len(ranges)
    return _atr[name]


def strikes_for(rows: list[dict], spot: float, side: str, atr: float) -> tuple[dict, dict] | None:
    """(sold row, bought row) from the option chain: the first listed strike at least ATR_SHARE x ATR from the ATM
    on the out-of-the-money side, and the one PROTECT strikes further out."""
    key = f"{side.lower()}_id"
    listed = sorted((r for r in rows if r.get(key)), key=lambda r: r["strike"])
    if not listed:
        return None
    atm = min(listed, key=lambda r: abs(r["strike"] - spot))["strike"]
    want = ATR_SHARE * atr
    out = [r for r in listed if (r["strike"] - atm if side == "CE" else atm - r["strike"]) >= want]
    out = out if side == "CE" else out[::-1]  # nearest first
    if len(out) <= PROTECT:
        return None
    return out[0], out[PROTECT]


def open_pair(account: dict, buy: dict, note) -> None:
    """Beside a new OPT ATM HA buy of NIFTY / BANKNIFTY: the spread on the opposite side, priced at the buy's entry."""
    name = buy.get("underlying")
    underlying = opt_atm.UNDERLYINGS.get(name)
    if not underlying or any(p.get("system") == SYSTEM and p.get("underlying") == name for p in account["positions"]):
        return
    side = opt_sell.OPPOSITE[buy["leg"].split()[-1]]
    try:
        atr = daily_atr(underlying)
        if not atr:
            note(f"{SYSTEM} {name}: no daily ATR")
            return
        import time as clock

        clock.sleep(3)  # Dhan allows one option chain request every 3 seconds
        spot, rows = dd.option_chain(buy["expiry"], underlying)
        found = strikes_for(rows, spot, side, atr)
        if not found:
            note(f"{SYSTEM} {name} {side}: no strikes {ATR_SHARE * atr:,.0f} points out")
            return
        sold, bought = found
        at = buy["time"] // 1000
        sold_id, bought_id = int(sold[f"{side.lower()}_id"]), int(bought[f"{side.lower()}_id"])
        sold_price = opt_sell.price_at(opt_atm.bars_of(sold_id), at)
        bought_price = opt_sell.price_at(opt_atm.bars_of(bought_id), at)
    except dd.DhanError as exc:
        note(f"{SYSTEM} {name}: {exc}")
        return
    if not sold_price or bought_price is None or not bought_price < sold_price:
        note(f"{SYSTEM} {name} {side}: no prices for {sold['strike']:g} / {bought['strike']:g}")
        return
    qty = buy["qty"]
    gap = abs(bought["strike"] - sold["strike"])
    credit = sold_price - bought_price
    position = {
        "id": f"{buy['id']}-ATR-H", "symbol": opt_atm.symbol(name, buy["expiry"], sold["strike"], side) + f" / {bought['strike']:g}",
        "side": "SELL", "lots": buy["lots"], "qty": qty, "entry": round(credit, 2), "sl": None, "tp": None,
        "tsl": {"on": False}, "run": None, "style": "atr_spread", "system": SYSTEM, "stop": None, "time": buy["time"],
        "status": "open", "passed": False, "high": None, "low": None, "ltp": None, "nifty": buy.get("nifty"),
        "source": f"Auto {SYSTEM}", "timeframes": buy.get("timeframes", []),
        "strategies": [f"beside {buy['symbol']} ({buy['system']}): sold {ATR_SHARE:g} x ATR {atr:,.0f} out"],
        "agrees": "—", "sma_rsi": None, "first_seen": None, "leg": f"{name} {side}|ATR", "underlying": name,
        "instrument": "OPTIDX", "security_id": sold_id, "expiry": buy["expiry"], "strike": sold["strike"],
        "mirror_of": buy["id"], "atr": round(atr, 1), "spot": spot, "sold_entry": sold_price,
        "hedge": {"strike": bought["strike"], "security_id": bought_id, "entry": bought_price,
                  "margin": opt_sell.pair_margin(sold_id, bought_id, qty, sold_price, bought_price)},
        "max_loss": opt_sell.max_loss(gap, qty, credit),
    }
    account["positions"].append(position)
    margin = position["hedge"]["margin"]
    note(f"{position['symbol']}: {SYSTEM} sold {sold['strike']:g} {side} at {sold_price}, bought {bought['strike']:g} at "
         f"{bought_price} (ATR {atr:,.0f}), credit {credit:.2f}, max loss ₹{position['max_loss']:,.0f}"
         + (f", margin ₹{margin:,.0f}" if margin else ""))


def settle(account: dict, now: datetime, record, note) -> None:
    """Open pairs: the latest prices, and both legs closed at 3:15 PM (record(trade, exit_ms) keeps the trade)."""
    for p in [p for p in account["positions"] if p.get("system") == SYSTEM]:
        day = datetime.fromtimestamp(p["time"] / 1000, dd.IST).date()
        try:
            sold_bars, bought_bars = opt_atm.bars_of(p["security_id"]), opt_atm.bars_of(p["hedge"]["security_id"])
        except dd.DhanError as exc:
            note(f"{p['symbol']}: no bars ({exc})")
            continue
        close_at = int(datetime.combine(day, SQUARE_OFF, dd.IST).timestamp())
        done = now.date() > day or now.time() >= SQUARE_OFF
        at = close_at if done else int(now.timestamp())
        sold_now, bought_now = opt_sell.price_at(sold_bars, at), opt_sell.price_at(bought_bars, at)
        if sold_now is None or bought_now is None:
            continue
        net_now = sold_now - bought_now
        p.update(ltp=round(net_now, 2), high=max(p.get("high") or net_now, net_now), low=min(p.get("low") or net_now, net_now),
                 sold_ltp=sold_now, hedge_ltp=bought_now)
        if done:
            record(trade_of(p, sold_now, bought_now, close_at * 1000, "3:15 PM square-off"), close_at * 1000)
            account["positions"].remove(p)
            note(f"{p['symbol']}: {SYSTEM} closed at 3:15 PM, net to close {net_now:.2f}")


def trade_of(p: dict, sold_exit: float, bought_exit: float, exit_ms: int, reason: str) -> dict:
    hedge, qty = p["hedge"], p["qty"]
    credit, debit = p["entry"], sold_exit - bought_exit
    gross = (credit - debit) * qty
    cost = opt_atm.charges(sold_exit * qty, p["sold_entry"] * qty) + opt_atm.charges(hedge["entry"] * qty, bought_exit * qty)
    spread = fill_cost.cost(p["underlying"], [p["sold_entry"], sold_exit, hedge["entry"], bought_exit], qty)
    return {
        "id": p["id"], "symbol": p["symbol"], "side": "SELL", "lots": p["lots"], "qty": qty, "entry": credit,
        "exit": round(debit, 2), "entry_time": p["time"], "exit_time": exit_ms, "reason": reason, "source": p["source"],
        "timeframes": p["timeframes"], "system": SYSTEM, "style": p["style"], "passed": False, "carried": False,
        "sl": None, "tp": None, "strategies": p["strategies"], "gross": round(gross, 2), "charges": round(cost, 2),
        "net": round(gross - cost - spread, 2), "spread_cost": spread, "margin": hedge.get("margin"),
        "max_loss": p["max_loss"], "wing_strike": hedge["strike"], "wing_entry": hedge["entry"],
        "wing_exit": round(bought_exit, 2), "sold_entry": p["sold_entry"], "sold_exit": round(sold_exit, 2),
        "high": p.get("high"), "low": p.get("low"),
        **{k: p[k] for k in ("underlying", "expiry", "strike", "mirror_of", "leg", "atr", "spot") if p.get(k) is not None},
    }
