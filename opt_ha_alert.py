"""
ATM CE / PE Heikin Ashi alert, 15m / 30m / 1H / 2H / 3H / 4H: after each such candle completes, check the ATM call and put
of NIFTY, BANKNIFTY and every F&O stock whose daily ATR (14) is above MIN_ATR rupees (since 29 Nov 2026;
before, the ATR / strike ratio of the retired F&O ATR page), and alert on Telegram those whose
Heikin Ashi candle on that timeframe completed solid green (no lower wick) right after a red one.

  * Candles from 9:15 AM, as Chartink's: 15m ends 9:30 ... 3:15, 30m 9:45 ... 3:15, 1H ends 10:15 ... 3:15, 2H 11:15 / 1:15 / 3:15, 3H 12:15 / 3:15, 4H 1:15
    (the short 3:15-3:30 / 1:15-3:30 candles end at the close, too late, so they are not alerted).
  * The option: the nearest expiry (the next one on its expiry day), the strike nearest the price
    when scanned. Its 1H / 2H / 4H candles are made from Dhan's 15-minute ones, the HA chained over
    the last days. One download per contract serves every timeframe ending at that time.
  * A strong HA candle: solid green HA with a green normal candle, or an HA doji (a body within DOJI of
    its range and wicks at both ends, each over DOJI_WICK of the body) with a solid green normal candle
    (green, no lower wick: low within a tick of the open). Alerted right after a red HA candle or a
    green HA doji.
  * Never alerted when the normal candle is red, even if the HA one is solid green.
  * Alerts only: no trades. Each candle end is scanned once (account["opt_ha"]).

Run from auto_trader.py (scan) in market hours. Dhan allows one option chain request every 3 seconds,
so a scan of ~25 underlyings takes a minute or two.
"""

from __future__ import annotations

import json
import sqlite3
import time as _time
from datetime import date, datetime, time, timedelta
from pathlib import Path

import dhan_data as dd
import strike_steps

TIMEFRAMES = {"15m": 15, "30m": 30, "1H": 60, "2H": 120, "3H": 180, "4H": 240}  # label -> minutes
SESSION_OPEN = time(9, 15)
SESSION_CLOSE = time(15, 30)
LAST_ALERT = time(15, 15)  # candles ending later (at the close) are not alerted
DAYS = 14  # calendar days of 15-minute bars: enough 4H candles to chain the HA
CHAIN_PAUSE = 3.1  # seconds between option chain requests (Dhan: one every 3 seconds)
HERE = Path(__file__).parent
DOJI = 0.10  # an HA doji: body at most this share of its high-low range ...
DOJI_WICK = 0.10  # ... and both its upper and lower wicks longer than this share of the body
TICK = 0.05  # a "no lower wick" normal candle: low at most a tick under its open
MIN_ATR = 100  # stocks with a daily ATR (14) above this many rupees (the indices always) ...
MIN_ATR_STEPS = 3.5  # ... or above this many strike intervals (tradable: either one)
ATR_RULE = f"daily ATR (14) above ₹{MIN_ATR:g} or above {MIN_ATR_STEPS:g}× its strike interval"


def strike_steps_saved() -> dict[str, float]:
    """The F&O stocks' option strike intervals (strike_steps.json); {} when missing."""
    try:
        with open(HERE / "strike_steps.json", encoding="utf-8") as f:
            return json.load(f)["steps"]
    except (OSError, ValueError, KeyError):
        return {}


def tradable(atr: float | None, step: float | None, min_atr: float = MIN_ATR) -> bool:
    """A stock's options are worth trading: its daily ATR (14) above `min_atr` rupees, or above MIN_ATR_STEPS
    strike intervals."""
    if not atr:
        return False
    return atr > min_atr or bool(step) and atr / step > MIN_ATR_STEPS


def window_start(ts: int, minutes: int) -> int:
    """Start (seconds) of the `minutes` candle a time is in, from 9:15 AM IST."""
    moment = datetime.fromtimestamp(ts, dd.IST)
    session = datetime.combine(moment.date(), SESSION_OPEN, dd.IST)
    step = timedelta(minutes=minutes)
    return int((session + (moment - session) // step * step).timestamp())


def window_end(start: int, minutes: int) -> int:
    moment = datetime.fromtimestamp(start, dd.IST)
    close = datetime.combine(moment.date(), SESSION_CLOSE, dd.IST)
    return int(min(moment + timedelta(minutes=minutes), close).timestamp())


def ends_on(day: date, minutes: int) -> list[datetime]:
    """The alerted candle ends of a timeframe on a day (9:15 AM + n candles, up to 3:15 PM)."""
    out, moment = [], datetime.combine(day, SESSION_OPEN, dd.IST) + timedelta(minutes=minutes)
    while moment.time() <= LAST_ALERT:
        out.append(moment)
        moment += timedelta(minutes=minutes)
    return out


def last_end(now: datetime) -> tuple[int, list[str]] | None:
    """(the latest candle end today, as seconds; the timeframes ending then), or None before 10:15 AM."""
    ends: dict[datetime, list[str]] = {}
    for name, minutes in TIMEFRAMES.items():
        for end in ends_on(now.date(), minutes):
            if end <= now:
                ends.setdefault(end, []).append(name)
    if not ends:
        return None
    end = max(ends)
    return int(end.timestamp()), ends[end]


def day_ends(day: date, upto: datetime) -> list[tuple[int, list[str]]]:
    """Every candle end of a day up to `upto`, oldest first, with the timeframes ending then (the replay)."""
    ends: dict[datetime, list[str]] = {}
    for name, minutes in TIMEFRAMES.items():
        for end in ends_on(day, minutes):
            if end <= upto:
                ends.setdefault(end, []).append(name)
    return [(int(e.timestamp()), ends[e]) for e in sorted(ends)]


def resample(bars: list[tuple], minutes: int, now: float) -> list[dict]:
    """Finished 15-minute bars (start, open, high, low, close, volume) in `minutes` candles, oldest first."""
    out: list[dict] = []
    for bar in bars:
        clock = datetime.fromtimestamp(bar[0], dd.IST).time()
        if not SESSION_OPEN <= clock < SESSION_CLOSE or bar[0] + 900 > now:
            continue
        start = window_start(bar[0], minutes)
        if not out or out[-1]["start"] != start:
            out.append({"start": start, "open": bar[1], "high": bar[2], "low": bar[3], "close": bar[4]})
        c = out[-1]
        c["high"], c["low"], c["close"] = max(c["high"], bar[2]), min(c["low"], bar[3]), bar[4]
    return out


def heikin_ashi(candles: list[dict]) -> list[dict]:
    out: list[dict] = []
    for c in candles:
        ha_close = (c["open"] + c["high"] + c["low"] + c["close"]) / 4
        ha_open = (c["open"] + c["close"]) / 2 if not out else (out[-1]["open"] + out[-1]["close"]) / 2
        ha_low = min(c["low"], ha_open, ha_close)
        ha_high = max(c["high"], ha_open, ha_close)
        green = ha_close > ha_open
        body = abs(ha_close - ha_open)
        upper, lower = ha_high - max(ha_open, ha_close), min(ha_open, ha_close) - ha_low
        out.append({"open": ha_open, "close": ha_close, "low": ha_low, "green": green,
                    "solid": green and ha_low >= ha_open,
                    # A doji: a small body (at most DOJI of the range) with wicks at both ends, each more than
                    # DOJI_WICK of the body: indecision.
                    "doji": ha_high > ha_low and body <= DOJI * (ha_high - ha_low)
                            and upper > DOJI_WICK * body and lower > DOJI_WICK * body})
    return out


def turned(bars: list[tuple], minutes: int, end: int, now: float) -> dict | None:
    """The `minutes` candle ending at `end`, if it is a strong HA candle right after a red HA candle or a
    green HA doji. Strong: a solid green HA candle with a green normal candle (kind "HA solid green"), or
    an HA doji with a solid green normal candle (kind "HA doji"). A red normal candle is never alerted.
    After a green HA doji the kind is "After green doji"."""
    candles = resample(bars, minutes, now)
    ha = heikin_ashi(candles)
    for k in range(1, len(candles)):
        c = candles[k]
        if window_end(c["start"], minutes) != end:
            continue
        before = ha[k - 1]
        normal_green = c["close"] > c["open"]
        normal_solid = normal_green and c["low"] >= c["open"] - TICK
        strong = ("HA solid green" if ha[k]["solid"] and normal_green
                  else "HA doji" if ha[k]["doji"] and normal_solid else None)
        if not before["green"]:
            kind = strong
        else:
            kind = "After green doji" if before["doji"] and strong else None
        if kind:
            return {**c, "kind": kind, "ha_open": ha[k]["open"], "ha_close": ha[k]["close"]}
    return None


def underlyings(min_atr: float = MIN_ATR) -> list[dict]:
    """NIFTY, BANKNIFTY, then the F&O stocks with a daily ATR (14) above `min_atr` rupees or above MIN_ATR_STEPS
    strike intervals (tradable), biggest ATR first (each with its ATR and ATR / strike ratio)."""
    out = [{**u, "ratio": None, "atr": None} for u in dd.INDICES.values()]
    with open(HERE / "strike_steps.json", encoding="utf-8") as f:
        saved = json.load(f)
    steps, ids = saved["steps"], saved["ids"]
    rows = strike_steps.db_rows(strike_steps.LATEST_ATR.format("symbol, atr_14"))
    stocks = []
    for symbol, atr in rows:
        symbol = symbol.removesuffix(".NS")
        if symbol in steps and symbol in ids and tradable(atr, steps[symbol], min_atr):
            stocks.append({**dd.stock(symbol, ids[symbol], steps[symbol]), "ratio": atr / steps[symbol], "atr": atr})
    return out + sorted(stocks, key=lambda u: -u["atr"])


def nearest_expiry(expiries: list[str], today: date) -> str:
    """The nearest expiry; the next one on its expiry day (the contract ends that afternoon)."""
    later = [e for e in expiries if e > today.isoformat()]
    return later[0] if later else expiries[-1]


def chain(underlying: dict, expiry: str) -> tuple[float, list[dict]]:
    """dd.option_chain after the 3-second pause, once more after a longer one if Dhan says too many requests."""
    for wait in (CHAIN_PAUSE, 10):
        _time.sleep(wait)
        try:
            return dd.option_chain(expiry, underlying)
        except dd.DhanError as exc:
            if "429" not in str(exc) or wait == 10:
                raise
    raise AssertionError


def expiries(underlying: dict) -> list[str]:
    _time.sleep(CHAIN_PAUSE)  # the expiry list counts as an option chain request
    return dd.expiries(underlying)


def atm_options(underlying: dict, expiry: str, otm: bool = False) -> tuple[float, float, dict[str, dict]]:
    """(spot, the strike nearest the price, side "CE" / "PE" -> {"id", "ltp", "strike"} of the ones listed).
    `otm`: each side's strike dd.OTM_STEPS out of the money (BANKNIFTY for the strategies), else the ATM."""
    spot, rows = chain(underlying, expiry)
    rows = [r for r in rows if r.get("ce_id") or r.get("pe_id")]
    if not rows:
        raise IndexError("no options in the chain")
    row = min(rows, key=lambda r: abs(r["strike"] - spot))
    legs = {}
    for side in ("ce", "pe"):
        want = dd.leg_strike(row["strike"], side, underlying) if otm else row["strike"]
        pick = min(rows, key=lambda r: abs(r["strike"] - want))
        if pick.get(f"{side}_id"):
            legs[side.upper()] = {"id": int(pick[f"{side}_id"]), "ltp": pick.get(f"{side}_ltp"), "strike": pick["strike"]}
    return spot, row["strike"], legs


def label(name: str, expiry: str, strike: float, side: str) -> str:
    return f"{name} {datetime.fromisoformat(expiry):%d%b}".upper() + f" {strike:g} {side}"


def scan(now: datetime, min_atr: float, lots: dict[str, int], note, skip: set[str] = frozenset(),
         ends: list[tuple[int, list[str]]] | None = None) -> tuple[int, list[str], list[dict], list[str], int] | None:
    """(the candle end, the timeframes ending then, the hits, the names checked, how many underlyings
    in all) for the latest completed candle end, leaving out `skip` (checked already); None before
    the first one today. Each hit: timeframe, name, option, expiry, strike, spot, ltp, lot, atr, ratio and
    the candle. A name Dhan failed for is not in the checked ones, so the next run tries it again.
    `ends`: candle ends to check instead (day_ends, the replay; the ATM strike is then the one now)."""
    latest = last_end(now)
    if latest is None:
        return None
    end, frames = latest
    ends = ends or [latest]
    found, checked = [], []
    every = underlyings(min_atr)
    stock_expiry = None
    for u in [u for u in every if u["name"] not in skip]:
        try:
            if u["instrument"] == "OPTSTK":
                if stock_expiry is None:  # every stock option shares the monthly expiry
                    stock_expiry = nearest_expiry(expiries(u), now.date())
                expiry = stock_expiry
            else:
                expiry = nearest_expiry(expiries(u), now.date())
            spot, strike, legs = atm_options(u, expiry)
            bars = {side: dd.candles(leg["id"], minutes=15, days=DAYS, instrument=u["instrument"])
                    for side, leg in legs.items()}
        except (dd.DhanError, IndexError, ValueError, KeyError) as exc:
            note(f"HA CE/PE alert: {u['name']}: {exc}")
            if "renewed somewhere else" in str(exc) or "token" in str(exc).lower():
                break  # no token now: the rest next run
            continue
        checked.append(u["name"])
        for side, leg in legs.items():
            for at, at_frames in ends:
                for frame in at_frames:
                    hit = turned(bars[side], TIMEFRAMES[frame], at, now.timestamp())
                    if hit:
                        found.append({"timeframe": frame, "side": side, "name": u["name"], "end": at,
                                      "option": label(u["name"], expiry, strike, side), "expiry": expiry,
                                      "strike": strike, "spot": spot, "ltp": leg["ltp"], "lot": lots.get(u["name"]),
                                      "ratio": u["ratio"], "atr": u["atr"], "candle": hit})
    return end, frames, found, checked, len(every)
