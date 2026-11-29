"""
OPT RSI X: the stock's own RSI / SMA 14 cross on 2H, 4H or Daily, bought straight through its ATM option
(user's rules, 29 Nov 2026). Paper-traded by the Auto trader (auto_trader.enter_rsi_cross) beside OPT RSI,
to compare the two. No capital cap.

  * Who: NIFTY, BANKNIFTY and the F&O stocks with a daily ATR (14) above MIN_ATR rupees.
  * Bullish (buy the ATM CE), on a 2H, 4H or Daily candle of the stock:
      - the SMA (14) of the RSI (14) above 40, and
      - the previous candle closed at or below the price's SMA 14 and this candle is above it, or the
        previous candle's RSI was at or below 60 and this candle's is above 60.
    Checked at the candle's open (RSI and SMAs worked out as if it closed at its open): bought at once.
    Else at its close: bought then. A close at 3:15 PM or later (4H 1:15 PM candle, Daily) is bought at
    the next session's 9:15 AM open; a 2H one that late is dropped (it would be squared off at once).
  * Bearish (buy the ATM PE): the mirror image. SMA of the RSI below 60; the price crossing below its SMA
    14 or the RSI crossing below 40.
  * Gap: no CE on a day the stock opened above the previous day's high, no PE on a day it opened below
    the previous day's low.
  * Exit, 2H: SL the option's previous 2H HA candle low, trailed to each completed one's HA low, never
    down; out at it or at the 3:15 PM square-off of the day.
  * Exit, 4H and Daily: held as the futures RSI trades (Hold · trail, futures_simulator.replay), on the
    option's premium with the futures' percentages as they are (held_step): SL the option's previous 2H
    candle low or 1.5% below, whichever is lower; at a 3% target the SL trails 1.5% behind in 0.5% steps;
    the profit lock (at 1.5x the risk: entry plus charges, then 2.5x the option's daily ATR behind the
    best); out when a finished 30-minute candle of the option has its SMA 14 of RSI 14 below 40. And out
    at 3:15 PM on the contract's last day
    (the day before expiry for a stock option, physically settled; the expiry day for an index).
  * Expiry: stock options the current month while more than ROLL_DAYS days are left, else the next month;
    indices the nearest (the next one on expiry day).
  * One position at a time per underlying and side (CE / PE).

Stock candles from Chartink (all F&O stocks and the two indices in one request per timeframe; the RSI and
SMAs worked out here, matching Chartink's to 0.01). Option prices from Dhan.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import dhan_data as dd
import opt_ha_alert as oha

SYSTEM = "OPT RSI X"  # not "RSI ...": the RSI strategies' exits (auto_trader.settle) must not apply
NAME = "Stock RSI 60 / SMA 14 cross · ATM option, no gap"
COLUMNS = {"2H": "[0] 2 hour", "4H": "[0] 4 hour", "Daily": "daily"}  # Chartink's candle of each timeframe
FRAME_MINUTES = {"2H": 120, "4H": 240, "Daily": 375}  # the option's HA candles (Daily: one per session)
HELD = {"4H", "Daily"}  # held overnight; 2H out at 3:15 PM (all trail the option's HA low)
QUERY = ("select {0} Open as 'Open', {0} High as 'High', {0} Low as 'Low', {0} Close as 'Close' "
         "WHERE( {{33489}} ( daily close > 0 ) ) GROUP BY symbol ORDER BY 1 desc")
CANDLES = 200  # enough for the RSI's smoothing (Chartink answers up to about 220)
LIVE = 5  # a short request for the running candle (a long series can leave it out)
RSI_N, SMA_N = 14, 14
BULL = {"sma_rsi": 40, "rsi": 60}  # SMA of the RSI above 40; the RSI crossing above 60
BEAR = {"sma_rsi": 60, "rsi": 40}  # SMA of the RSI below 60; the RSI crossing below 40
MIN_ATR = oha.MIN_ATR
ROLL_DAYS = 5
SESSION_OPEN, SESSION_CLOSE = time(9, 15), time(15, 30)
LAST_ENTRY = time(15, 0)
SQUARE_OFF = time(15, 15)
LOOKBACK = timedelta(minutes=30)  # entry moments at most this long ago (a late run makes no stale entry)
HA_DAYS = {"2H": 10, "4H": 45, "Daily": 45}  # 4H / Daily: the whole hold, for held_step  # calendar days of the option's 15-minute bars for its HA candles
NO_VALUE = 1e300


# ---------------------------------------------------------------------------
# The stock's candles and indicators
# ---------------------------------------------------------------------------
def rsi(closes: list[float], n: int = RSI_N) -> list[float | None]:
    """Wilder's RSI of each close (None for the first n), as Chartink's."""
    out: list[float | None] = [None] * len(closes)
    gain = loss = 0.0
    for i in range(1, len(closes)):
        change = closes[i] - closes[i - 1]
        up, down = max(change, 0.0), max(-change, 0.0)
        if i <= n:
            gain, loss = gain + up / n, loss + down / n
            if i < n:
                continue
        else:
            gain, loss = (gain * (n - 1) + up) / n, (loss * (n - 1) + down) / n
        out[i] = 100.0 if loss == 0 else 100 - 100 / (1 + gain / loss)
    return out


def levels(closes: list[float]) -> dict | None:
    """The last close's RSI, SMA (14) of the RSI and SMA (14) of the price; None with too few closes."""
    if len(closes) < RSI_N + SMA_N + 1:
        return None
    r = rsi(closes)
    last = r[-SMA_N:]
    if any(v is None for v in last):
        return None
    return {"close": closes[-1], "rsi": r[-1], "sma_rsi": sum(last) / SMA_N, "sma": sum(closes[-SMA_N:]) / SMA_N}


def crossed(before: dict, now: dict, price: float, bullish: bool) -> str | None:
    """Why `now` (at `price`) is a trigger after `before` (the previous candle's close), else None."""
    if bullish:
        if now["sma_rsi"] <= BULL["sma_rsi"]:
            return None
        if before["close"] <= before["sma"] and price > now["sma"]:
            return "SMA 14"
        if before["rsi"] <= BULL["rsi"] < now["rsi"]:
            return "RSI 60"
    else:
        if now["sma_rsi"] >= BEAR["sma_rsi"]:
            return None
        if before["close"] >= before["sma"] and price < now["sma"]:
            return "SMA 14"
        if before["rsi"] >= BEAR["rsi"] > now["rsi"]:
            return "RSI 40"
    return None


def session_day(start: int) -> date:
    return datetime.fromtimestamp(start, dd.IST).date()


def bounds(frame: str, start: int) -> tuple[int, int]:
    """(open, close) moments in seconds of a candle that Chartink dates `start` (Daily: midnight)."""
    if frame == "Daily":
        day = session_day(start)
        return (int(datetime.combine(day, SESSION_OPEN, dd.IST).timestamp()),
                int(datetime.combine(day, SESSION_CLOSE, dd.IST).timestamp()))
    return start, oha.window_end(start, FRAME_MINUTES[frame])


def triggers(frame: str, rows: list[tuple], since: float, until: float) -> list[dict]:
    """The triggers on one stock's candles (start, open, high, low, close; oldest first, the running one
    last) whose entry moment is in (since, until]: {"frame", "bias", "when" ("open" / "close"),
    "rule", "moment" (s), "candle" (its start), "rsi", "sma_rsi"}."""
    out = []
    closes = [r[4] for r in rows]
    for k in range(RSI_N + SMA_N + 2, len(rows)):
        start, open_ = rows[k][0], rows[k][1]
        opens_at, closes_at = bounds(frame, start)
        if closes_at <= since - 86400 * 4 and opens_at <= since:  # long past: skip the maths
            continue
        before = levels(closes[:k])
        if before is None:
            continue
        at_open = levels(closes[:k] + [open_])
        done = closes_at <= until  # the candle has closed
        at_close = levels(closes[:k + 1]) if done else None
        for bullish in (True, False):
            bias = "Bullish" if bullish else "Bearish"
            rule = crossed(before, at_open, open_, bullish)
            moment, when, seen = opens_at, "open", at_open
            if rule and datetime.fromtimestamp(moment, dd.IST).time() > LAST_ENTRY:
                continue  # the 2H 3:15 PM candle: too late to buy
            if not rule and at_close:
                rule = crossed(before, at_close, rows[k][4], bullish)
                moment, when, seen = closes_at, "close", at_close
                if rule and datetime.fromtimestamp(moment, dd.IST).time() > LAST_ENTRY:
                    if frame not in HELD or k + 1 >= len(rows):
                        continue  # a 2H one is dropped; a held one waits for the next session's open
                    moment = int(datetime.combine(session_day(rows[k + 1][0]), SESSION_OPEN, dd.IST).timestamp())
            if rule and since < moment <= until:
                out.append({"frame": frame, "bias": bias, "when": when, "rule": rule, "moment": moment,
                            "candle": start, "rsi": round(seen["rsi"], 2), "sma_rsi": round(seen["sma_rsi"], 2)})
    return out


def gapped(daily: list[tuple], day: date, bullish: bool) -> bool | None:
    """Whether the stock opened past the previous day's high (bullish) or low (bearish) on `day`; None if
    its daily candles don't show both days."""
    by_day = {session_day(r[0]): r for r in daily}
    today = by_day.get(day)
    earlier = [d for d in by_day if d < day]
    if today is None or not earlier:
        return None
    prev = by_day[max(earlier)]
    return today[1] > prev[2] if bullish else today[1] < prev[3]


def chartink_rows(payload: dict) -> dict[str, list[tuple]]:
    starts = [t // 1000 for t in (payload.get("metaData") or [{}])[0].get("tradeTimes") or []]
    found = {}
    for group in payload.get("groupData") or []:
        columns = {alias: values for result in group.get("results") or [] for alias, values in result.items()}
        rows = zip(starts, *(columns.get(c) or [] for c in ("open", "high", "low", "close")))
        found[group.get("name")] = [r for r in rows if all(v is not None and v < NO_VALUE for v in r)]
    return found


def fetch_candles() -> dict[str, dict[str, list[tuple]]]:
    """frame -> symbol -> its candles (start s, open, high, low, close), oldest first, the running one last,
    for the F&O stocks, NIFTY and BANKNIFTY. A frame Chartink didn't answer is left out."""
    import requests

    import chartink_dashboard as cd
    out: dict[str, dict[str, list[tuple]]] = {}
    with requests.Session() as session:
        session.headers.update(cd.CHARTINK_HEADERS)
        url, token, _, raw = cd.open_dashboard(session, cd.HA_DASHBOARD)
        for frame, column in COLUMNS.items():
            widget = {"query": QUERY.format(column), "id": raw[0].get("id")}

            def ask(sizes):
                for size in sizes:
                    try:
                        payload = cd.widget_payload(session, url, token, widget, cd.PRICE_WIDGET_ROWS, size)
                    except (requests.RequestException, ValueError):
                        continue
                    if isinstance(payload, dict) and payload.get("groupData"):
                        return chartink_rows(payload)
                return None

            history, live = ask((CANDLES, CANDLES - 30, 150)), ask((LIVE, LIVE + 1))
            if history is None:
                continue
            merged = {}
            for symbol in set(history) | set(live or {}):
                rows = {r[0]: r for r in history.get(symbol, [])}
                rows.update({r[0]: r for r in (live or {}).get(symbol, [])})
                merged[symbol] = [rows[s] for s in sorted(rows)]
            out[frame] = merged
    return out


# ---------------------------------------------------------------------------
# The option
# ---------------------------------------------------------------------------
def pick_expiry(expiries: list[str], today: date, instrument: str) -> str:
    """A stock option: the first expiry more than ROLL_DAYS days away. An index: the nearest (the next on
    its expiry day)."""
    if instrument != "OPTSTK":
        return oha.nearest_expiry(expiries, today)
    later = [e for e in expiries if (date.fromisoformat(e) - today).days > ROLL_DAYS]
    return later[0] if later else expiries[-1]


def last_day(expiry: str, instrument: str) -> date:
    """The last day a position is held: the day before expiry (a weekday) for a stock option, else expiry."""
    day = date.fromisoformat(expiry)
    if instrument == "OPTSTK":
        day -= timedelta(days=1)
        while day.weekday() >= 5:
            day -= timedelta(days=1)
    return day


def price_at(bars: list[tuple], moment: int) -> tuple[float, int] | None:
    """The option's price at `moment`: the open of its first 1-minute bar from then (within 15 minutes:
    a thin stock option may not trade in the first minutes). (price, that bar's start)."""
    bar = next((b for b in bars if moment <= b[0] < moment + 900), None)
    return (bar[1], bar[0]) if bar else None


def ha_lows(bars15: list[tuple], frame: str, now: float) -> list[tuple[int, float]]:
    """(end s, HA low) of each completed HA candle of the option on `frame`, oldest first (15-minute bars)."""
    candles = oha.resample(bars15, FRAME_MINUTES[frame], now)
    ha = oha.heikin_ashi(candles)
    out = []
    for c, h in zip(candles, ha):
        end = oha.window_end(c["start"], FRAME_MINUTES[frame])
        if end <= now:
            out.append((end, h["low"]))
    return out


def initial_sl(bars15: list[tuple], frame: str, moment: int) -> float | None:
    """The option's previous HA candle low on `frame` at `moment` (the last one completed by then)."""
    done = [low for end, low in ha_lows(bars15, frame, moment) if end <= moment]
    return done[-1] if done else None


# ---------------------------------------------------------------------------
# 4H / Daily: the futures RSI trades' Hold · trail exit (futures_simulator.replay), on the option's premium
# (user's choice, 29 Nov 2026: the futures' percentages taken literally on the premium)
# ---------------------------------------------------------------------------
RSI30_EXIT = 40  # out when a finished 30-minute candle of the option has its SMA 14 of RSI 14 below this


def candles_of(bars15: list[tuple], minutes: int, now: float) -> list[dict]:
    return oha.resample(bars15, minutes, now)


def held_sl(bars15: list[tuple], moment: int, entry: float) -> float:
    """The futures' first SL (auto_trader.entry_sl, RSI): the low of the option's previous 2H candle, or
    AUTO_SL_PCT below the entry, whichever is lower; AUTO_SL_PCT when that candle is unknown or above it."""
    import futures_simulator as fs
    percent = entry * (1 - fs.AUTO_SL_PCT / 100)
    done = [c for c in candles_of(bars15, 120, moment) if oha.window_end(c["start"], 120) <= moment]
    level = done[-1]["low"] if done else None
    if level is None or level >= entry:
        return percent
    return min(level, percent)


def option_atr(bars15: list[tuple], moment: int, n: int = 14) -> float | None:
    """The option's daily ATR (Wilder, n) from its daily candles completed by `moment`; with fewer than
    n + 1 of them, the average true range of those there are (at least 5), else None."""
    days = [c for c in candles_of(bars15, FRAME_MINUTES["Daily"], moment)
            if oha.window_end(c["start"], FRAME_MINUTES["Daily"]) <= moment]
    ranges = [max(c["high"], p["close"]) - min(c["low"], p["close"]) for p, c in zip(days, days[1:])]
    if len(ranges) < 5:
        return None
    if len(ranges) <= n:
        return sum(ranges) / len(ranges)
    atr = sum(ranges[:n]) / n
    for r in ranges[n:]:
        atr = (atr * (n - 1) + r) / n
    return atr


def held_exits(entry: float, qty: int, sl: float, bars15: list[tuple], moment: int) -> dict:
    """The futures Hold · trail position fields of a new 4H / Daily trade, on its option: the target
    AUTO_TP_PCT up, the trail past it (auto_trader.auto_run) and the profit lock on the option's daily ATR."""
    import futures_simulator as fs
    import opt_atm
    tick = lambda p: round(round(p * 20) / 20, 2)  # noqa: E731
    atr = option_atr(bars15, moment)
    value = entry * qty
    return {"tp": tick(entry * (1 + fs.AUTO_TP_PCT / 100)),
            "run": {"trail": tick(entry * fs.AUTO_TRAIL_PCT / 100), "step": tick(entry * fs.AUTO_STEP_PCT / 100)},
            "protect": {"atr": round(atr, 2), "cost": round(opt_atm.charges(value, value) / qty + 0.05, 2),
                        "since": moment * 1000} if atr else None}


def rsi30_exit(bars15: list[tuple], entered: int, until: float) -> dict | None:
    """The first finished 30-minute candle of the option ending after the entry, by `until`, whose SMA 14
    of RSI 14 is below RSI30_EXIT: {"exit", "exit_time" (ms), "reason"}, else None."""
    candles = candles_of(bars15, 30, until)
    closes = [c["close"] for c in candles]
    r = rsi(closes)
    for k in range(RSI_N + SMA_N, len(candles)):
        end = oha.window_end(candles[k]["start"], 30)
        if end <= entered or end > until or any(v is None for v in r[k - SMA_N + 1:k + 1]):
            continue
        value = sum(r[k - SMA_N + 1:k + 1]) / SMA_N
        if value < RSI30_EXIT:
            return {"exit": closes[k], "exit_time": end * 1000, "reason": f"30m RSI SMA {value:.1f} < {RSI30_EXIT}"}
    return None


def held_step(position: dict, bars: list[tuple], bars15: list[tuple], now: datetime) -> dict:
    """A 4H / Daily position replayed from its entry as a futures Hold · trail one (futures_simulator.replay:
    SL, target then trail, profit lock) on the option's bars (15-minute ones, the 1-minute ones where there
    are), with the 30-minute RSI exit, and out at 3:15 PM of its last day (last_day)."""
    import futures_simulator as fs
    entered = position["time"] // 1000
    end = datetime.combine(last_day(position["expiry"], position.get("instrument", "OPTSTK")), SQUARE_OFF, dd.IST)
    cutoff = min(end.timestamp(), now.timestamp())
    fine = [b[:5] for b in bars if b[0] >= entered and b[0] + 60 <= cutoff]
    first_fine = fine[0][0] if fine else float("inf")
    coarse = [b[:5] for b in bars15 if b[0] >= entered and b[0] + 900 <= min(first_fine, cutoff)]
    every = coarse + fine
    result = fs.replay({**position, "style": "trail", "sl": position["sl"], "tp": position.get("tp")},
                       every, now, None, settle=False)
    rsi_out = rsi30_exit(bars15, entered, cutoff)
    ltp = every[-1][4] if every else position.get("ltp")
    if rsi_out and (result["status"] != "closed" or rsi_out["exit_time"] < result["exit_time"]):
        return {"status": "closed", **rsi_out, "high": result.get("high", position["entry"]),
                "low": min(result.get("low", position["entry"]), rsi_out["exit"])}
    if result["status"] == "closed":
        return {k: result[k] for k in ("status", "exit", "exit_time", "reason", "high", "low")}
    if now >= end:
        return {"status": "closed", "exit": ltp or position["entry"], "exit_time": int(end.timestamp() * 1000),
                "reason": "Last day before expiry", "high": result["high"], "low": result["low"]}
    return {"status": "open", "stop": result["stop"], "high": result["high"], "low": result["low"], "ltp": ltp,
            "checked": int(now.timestamp()), "passed": result.get("passed", False)}


def step(position: dict, bars: list[tuple], bars15: list[tuple] | None, now: datetime) -> dict:
    """Carry a position on: {"status": "open", "stop", "high", "low", "ltp", "checked"} or {"status":
    "closed", "exit", "exit_time" (ms), "reason", "high", "low"}. 4H / Daily: held_step. 2H: from
    position["checked"] (s) over the option's 1-minute bars, the SL trailed to each completed 2H HA
    candle's low (bars15: the option's 15-minute bars), out at it or at 3:15 PM of the entry day."""
    frame = position["frame"]
    held = frame in HELD
    if held and position.get("tp") is not None:  # opened since the futures-style exit (29 Nov 2026)
        return held_step(position, bars, bars15 or [], now)
    entered = position["time"] // 1000
    end_day = last_day(position["expiry"], position.get("instrument", "OPTSTK")) if held else \
        datetime.fromtimestamp(entered, dd.IST).date()
    stop = position.get("stop")
    high, low, ltp = position.get("high", position["entry"]), position.get("low", position["entry"]), position.get("ltp")
    checked = max(position.get("checked", entered), entered)
    lows = ha_lows(bars15 or [], frame, now.timestamp())
    lows = [(end, low_) for end, low_ in lows if end > entered]
    for bar in bars:
        if bar[0] < checked or bar[0] + 60 > now.timestamp():
            continue
        moment = datetime.fromtimestamp(bar[0], dd.IST)
        if moment.date() > end_day or (moment.date() == end_day and moment.time() >= SQUARE_OFF):
            reason = "3:15 PM square-off" if not held else "Last day before expiry"
            return {"status": "closed", "exit": bar[1], "exit_time": bar[0] * 1000, "reason": reason,
                    "high": high, "low": low}
        if stop is not None:
            stop = max([stop] + [low_ for end, low_ in lows if end <= bar[0]])
            if bar[3] <= stop:
                price = min(bar[1], stop)
                return {"status": "closed", "exit": price, "exit_time": (bar[0] + 60) * 1000,
                        "reason": "SL" if stop <= position["sl"] else "Trailing SL",
                        "high": max(high, bar[2]), "low": min(low, price)}
        high, low, ltp = max(high, bar[2]), min(low, bar[3]), bar[4]
        checked = bar[0] + 60
    if stop is not None:
        stop = max([stop] + [low_ for end, low_ in lows if end <= now.timestamp()])
    if now.date() > end_day or (now.date() == end_day and now.time() >= SQUARE_OFF):  # no bar after (yet)
        return {"status": "closed", "exit": ltp or position["entry"], "exit_time": int(now.timestamp() * 1000),
                "reason": "3:15 PM square-off" if not held else "Last day before expiry", "high": high, "low": low}
    return {"status": "open", "stop": stop, "high": high, "low": low, "ltp": ltp, "checked": checked}


def days_left(expiry: str | None, entered_ms: int | None) -> int | None:
    """Calendar days from the entry to the option's expiry."""
    if not expiry or not entered_ms:
        return None
    return (date.fromisoformat(expiry) - datetime.fromtimestamp(entered_ms / 1000, dd.IST).date()).days
