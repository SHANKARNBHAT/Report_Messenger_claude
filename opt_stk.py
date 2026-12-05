"""
OPT STK HA: OPT ATM HA's rule (opt_atm.py) on the F&O stocks picked on the Auto Options Buying page's Stocks tab
(account["stk_ha_stocks"]): their ATM CE and PE, each leg apart, both only bought.

  * Entry: a 15-minute Heikin Ashi candle of the option that completes solid green (no lower wick) right after a
    red one; bought at its close, 1 lot.
  * SL: the previous HA candle's low, moved up to each completed HA candle's low; out at the SL, else squared off
    at 3:15 PM. No new entries from 3 PM. One position at a time in each leg.
  * The expiry: the month's, or the next one when 5 days or fewer are left (rsi_cross.pick_expiry).

replay_day: the same rule replayed over one session of a stock's opening-ATM CE and PE, every trade one after
another, for the page's results tab (the top gainers and losers).
"""

from __future__ import annotations

import time as _time
from datetime import date, datetime, time

import dhan_data as dd
import opt_atm
import opt_ha_alert as oha
import rsi_cross

SYSTEM = "OPT STK HA"
NAME = "Stock ATM CE/PE · first solid green HA after red"
LEGS = opt_atm.LEGS


def stocks() -> list[dict]:
    """The F&O stocks the strategy can trade: the Option chain page's (oha.tradable), without the indices."""
    return [u for u in oha.underlyings() if u["name"] not in dd.INDICES]


def expiry_of(u: dict, today: date, cache: dict) -> str:
    """The stock option expiry to trade (rsi_cross.pick_expiry); the stocks' list asked once (`cache`)."""
    if "stock" not in cache:
        cache["stock"] = rsi_cross.pick_expiry(oha.expiries(u), today, "OPTSTK")
    return cache["stock"]


def retry(call, *args, **kwargs):
    """A Dhan data call, again after a pause when Dhan says too many requests."""
    for attempt in range(4):
        try:
            return call(*args, **kwargs)
        except dd.DhanError as exc:
            if "429" not in str(exc) or attempt == 3:
                raise
            _time.sleep(1 + attempt)


def session_open(u: dict, day: date | None = None) -> tuple[date, float] | None:
    """(the session, its opening price) of the stock: `day`'s, else its last session's; None without candles."""
    bars = retry(dd.underlying_candles, u, minutes=15, days=6)
    days = sorted({datetime.fromtimestamp(b[0], dd.IST).date() for b in bars})
    if not days:
        return None
    day = day if day in days else days[-1]
    first = next(b for b in bars if datetime.fromtimestamp(b[0], dd.IST).date() == day)
    return day, first[1]


def replay_day(bars: list[tuple], day: date, now: datetime) -> list[dict]:
    """Every OPT STK HA trade of one leg on `day`, one after another, from the option's 1-minute bars (the HA
    chained from the days before): entry, sl, exit, reason, times (seconds); the last one may be "open"."""
    start = int(datetime.combine(day, time(9, 15), dd.IST).timestamp())
    close_at = datetime.combine(day, time(15, 30), dd.IST)
    until = min(now, close_at)
    mine = [b for b in bars if b[0] < close_at.timestamp()]
    since, out = start - 1, []
    while True:
        found = opt_atm.find_entry(mine, since, int(until.timestamp()))
        if not found:
            return out
        result = opt_atm.replay({"time": found["time"] * 1000, "sl": found["sl"], "entry": found["entry"]}, mine, until)
        trade = {"entry": found["entry"], "sl": round(found["sl"], 2), "in": found["time"]}
        if result["status"] == "closed":
            trade.update(exit=round(result["exit"], 2), out=result["exit_time"] // 1000, reason=result["reason"])
            out.append(trade)
            since = max(trade["out"], found["time"])
        else:
            trade.update(exit=result["ltp"] or found["entry"], out=None, reason="open")
            out.append(trade)
            return out


def stock_result(u: dict, expiry: str, lot: int, now: datetime, day: date | None = None) -> dict:
    """One stock's replay_day on its session's opening-ATM CE and PE: {"day", "open", "strike", "CE": trades,
    "PE": trades, "lot"}. Raises dd.DhanError / IndexError when the data isn't there."""
    opened = session_open(u, day)
    if not opened:
        raise IndexError("no candles")
    day, price = opened
    spot, rows = oha.chain(u, expiry)
    rows = [r for r in rows if r.get("ce_id") or r.get("pe_id")]
    if not rows:
        raise IndexError("no options in the chain")
    row = min(rows, key=lambda r: abs(r["strike"] - price))
    out = {"day": day, "open": price, "strike": row["strike"], "lot": lot, "spot": spot}
    for leg in LEGS:
        sid = row.get(f"{leg.lower()}_id")
        out[leg] = replay_day(retry(opt_atm.bars_of, sid, "OPTSTK"), day, now) if sid else []
    return out
