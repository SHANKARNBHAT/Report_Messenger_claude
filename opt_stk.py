"""
OPT STK HA: OPT ATM HA's rule (opt_atm.py) on the F&O stocks picked on the Auto Options Buying page's Stocks tab
(account["stk_ha_stocks"]): their ATM CE and PE, each leg apart, both only bought.

  * Entry: a 15-minute Heikin Ashi candle of the option that completes solid green (no lower wick) right after a
    red one; bought at its close, 1 lot.
  * SL: the previous HA candle's low, moved up to each completed HA candle's low; out at the SL, else squared off
    at 3:15 PM. No new entries from 3 PM. One position at a time in each leg.
  * The expiry: the month's, or the next one when 5 days or fewer are left (rsi_cross.pick_expiry).

Pre open triggers (the page's VP RULES Bullish / Bearish, vp_triggers): a stock that breaks out on a timeframe
today (Bullish: above the lower profile's VAH or High; Bearish: below its VAL or Low; Daily: yesterday's candle)
has its ATM CE (Bullish) or PE (Bearish) bought by the same rule on that timeframe's HA candles of the option
(find_tf_entry; 15m: the rule above). 2H: squared off at 3:15 PM that day; 4H and Daily: held, trailed on each
completed HA candle's low, out at the SL or on the day before expiry (step_tf, on 15-minute bars).

replay_day: the same rule replayed over one session of a stock's opening-ATM CE and PE, every trade one after
another, for the page's results tab (the top gainers and losers).
"""

from __future__ import annotations

import time as _time
from datetime import date, datetime, time, timedelta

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


# --- Pre open VP RULES triggers, each traded on its own timeframe's option HA candles -------------------------
TF_MINUTES = {"15m": 15, "2H": 120, "4H": 240, "D": None}
TF_DAYS = {"15m": 5, "2H": 15, "4H": 30, "D": 60}  # days of 15-minute option bars: enough to chain the HA
HELD_TFS = ("4H", "D")  # held over days; 15m and 2H squared off at 3:15 PM
LAST_ENTRY = opt_atm.LAST_ENTRY
SQUARE_OFF = opt_atm.SQUARE_OFF


def group_tf(bars15: list[tuple], tf: str) -> list[dict]:
    """15-minute bars in `tf` candles, each day from 9:15 (Daily: by day): start, end (seconds), open, high, low,
    close, and the bars."""
    out: list[dict] = []
    for bar in bars15:
        t = datetime.fromtimestamp(bar[0], dd.IST)
        if not time(9, 15) <= t.time() < time(15, 30):
            continue
        minutes = TF_MINUTES[tf]
        key = (t.date(), 0 if minutes is None else (t.hour * 60 + t.minute - 555) // minutes)
        if not out or out[-1]["key"] != key:
            open_ = datetime.combine(t.date(), time(9, 15), dd.IST)
            close = datetime.combine(t.date(), time(15, 30), dd.IST)
            end = close if minutes is None else min(open_ + (key[1] + 1) * timedelta(minutes=minutes), close)
            out.append({"key": key, "start": bar[0], "end": int(end.timestamp()), "open": bar[1], "high": bar[2],
                        "low": bar[3], "close": bar[4], "bars": []})
        c = out[-1]
        c["high"], c["low"], c["close"] = max(c["high"], bar[2]), min(c["low"], bar[3]), bar[4]
        c["bars"].append(bar)
    return out


def find_tf_entry(bars15: list[tuple], tf: str, since: int, until: int) -> dict | None:
    """The first `tf` candle of the option that completed in (since, until] (intraday ones up to 3 PM) as a solid
    green HA candle right after a red one: the entry (its close; Daily: the price at the run, as it closes at 3:30),
    its time (seconds) and the SL (the previous HA candle's low). None when none did."""
    candles = [c for c in group_tf(bars15, tf) if c["end"] <= until]
    ha = opt_atm.heikin_ashi(candles)
    for k in range(1, len(candles)):
        c = candles[k]
        if not since < c["end"] <= until or not ha[k]["solid"] or ha[k - 1]["green"]:
            continue
        if tf != "D":
            if datetime.fromtimestamp(c["end"], dd.IST).time() > LAST_ENTRY:
                continue
            return {"entry": c["close"], "time": c["end"], "sl": ha[k - 1]["low"], "candle": c["start"]}
        after = [b for b in bars15 if b[0] >= c["end"] and b[0] + 15 * 60 <= until]
        if after:  # bought at the price of the run: the last finished 15-minute bar's close
            return {"entry": after[-1][4], "time": after[-1][0] + 15 * 60, "sl": ha[k - 1]["low"],
                    "candle": c["start"]}
    return None


def step_tf(position: dict, bars15: list[tuple], now: datetime) -> dict:
    """A position of a Pre open trigger on 2H / 4H / Daily option candles from its entry on, on 15-minute bars:
    out at the SL (the bar's open when it opened below), else squared off at 3:15 PM (2H: the entry day; 4H and
    Daily: the day before expiry); the SL trailed to each completed HA candle's low. As opt_atm.replay."""
    tf, entered = position["frame"], position["time"] // 1000
    last = rsi_cross.last_day(position["expiry"], "OPTSTK") if tf in HELD_TFS else \
        datetime.fromtimestamp(entered - 60, dd.IST).date()
    stop, high, low, ltp = position["sl"], position["entry"], position["entry"], position.get("ltp")
    candles = [c for c in group_tf(bars15, tf) if c["start"] < now.timestamp()]
    ha = opt_atm.heikin_ashi(candles)
    for c, h in zip(candles, ha):
        for bar in c["bars"]:
            if bar[0] + 15 * 60 <= entered or bar[0] + 15 * 60 > now.timestamp():
                continue  # before the entry, or not finished
            moment = datetime.fromtimestamp(bar[0], dd.IST)
            if moment.date() > last or (moment.date() == last and moment.time() >= SQUARE_OFF):
                return {"status": "closed", "exit": bar[1], "exit_time": bar[0] * 1000, "reason": "3:15 PM square-off"
                        if tf not in HELD_TFS else "Day before expiry", "high": high, "low": low}
            if bar[3] <= stop:
                price = min(bar[1], stop)
                return {"status": "closed", "exit": price, "exit_time": (bar[0] + 15 * 60) * 1000,
                        "reason": "SL" if stop <= position["sl"] else "Trailing SL",
                        "high": max(high, bar[2]), "low": min(low, price)}
            high, low, ltp = max(high, bar[2]), min(low, bar[3]), bar[4]
        if entered < c["end"] <= now.timestamp():  # a completed candle after the entry: trail to its HA low
            stop = max(stop, h["low"])
    if now.date() > last or (now.date() == last and now.time() >= SQUARE_OFF):
        return {"status": "closed", "exit": ltp or position["entry"], "exit_time": int(now.timestamp() * 1000),
                "reason": "3:15 PM square-off" if tf not in HELD_TFS else "Day before expiry", "high": high, "low": low}
    return {"status": "open", "stop": stop, "high": high, "low": low, "ltp": ltp}


def vp_triggers(now: datetime, note) -> list[dict]:
    """Today's Pre open VP RULES triggers of every stock on every timeframe (pre_open_page.vp_break): {"stock",
    "tf", "leg" (CE bullish, PE bearish), "time" (the crossing candle's end, seconds), "why"}. Daily: only a
    cross on the last finished daily candle; the others: today's."""
    import pandas as pd
    import pre_open as po
    import pre_open_page as pp
    try:
        profile = pp.profile_rows()
    except Exception as exc:  # the volume profile file
        note(f"{SYSTEM} Pre open: no volume profile levels ({exc})")
        return []
    ids = po.stock_ids()
    df = pd.DataFrame({"Stock": [s for s in ids if s in profile]})
    today = now.date()
    out = []
    for tf in TF_MINUTES:
        new = pp.todays_bars(df, tf, ids)
        if new is None:
            note(f"{SYSTEM} Pre open {tf}: no candles")
            continue
        for stock in df["Stock"]:
            for bull in (True, False):
                try:
                    got = pp.vp_break(stock, ids[stock], tf, profile[stock], now, new.get(stock, []),
                                      1 if tf == "D" else 30, bull)
                except dd.DhanError:
                    continue
                if not got:
                    continue
                end = pp.candle_end(got["_t"], tf)
                if tf != "D" and end.date() != today:
                    continue
                crossed = got.get("Crossed above") or got.get("Crossed below")
                why = (f"VP {'Bullish' if bull else 'Bearish'} {tf}: {got['Lower VP']} at "
                       f"{got.get('At VAL of') or got.get('At VAH of')} {'VAL' if bull else 'VAH'}, crossed "
                       f"{'above' if bull else 'below'} the {got['Lower VP']} {crossed} {got['Level']:g}"
                       if got.get("Rule") == pp.RULE_NEAR else
                       f"VP {'Bullish' if bull else 'Bearish'} {tf}: closed {'above' if bull else 'below'} the "
                       f"{crossed} {got['Level']:g}" if got.get("Rule") == pp.RULE_BIG else
                       f"VP {'Bullish' if bull else 'Bearish'} {tf}: new strong HA {'green' if bull else 'red'} "
                       f"{'between the' if bull else 'below the'} {crossed} (nearest {got['Level']:g})")
                out.append({"stock": stock, "tf": tf, "leg": "CE" if bull else "PE", "time": int(end.timestamp()),
                            "why": why})
    return out
