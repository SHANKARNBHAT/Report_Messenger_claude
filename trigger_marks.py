"""
The Technical Triggers dashboard's RSI strategy rules (Chartink dashboard 501779), worked out on every candle
of a stock so its chart can mark where each would have triggered: a small green ▲ under the candle (bullish),
a red ▼ over it (bearish), TradingView style (pre_open_page.show_chart).

Chartink only says which stocks match now, so the rules are written out here, corrected where the dashboard's
scans look mistaken:
  * Weekly: the RSI crossing its own 14-week SMA (the scans compare the RSI with the SMA of the weekly close);
  * 2H Bearish: the SMA 20 cross (the scan checks the SMA 16 cross twice), and the 2H trend SMA 16 vs 50 both ways
    (the Bullish scan has 16 vs 60);
  * 2H / 4H Bullish and Bearish mirror each other (each had a cross the other side lacked).
Edit RULES here when a dashboard scan changes: the arrows do not follow Chartink by themselves.

Each strategy: a set of conditions on the candle (the trend) and any one of the triggers (a cross). Crosses
written "[-1]" on Chartink are a cross on the candle before; the arrow goes on the first candle where the rule
holds (it then often holds on the next one too, as on Chartink).

The candles need volume, which the chart's own candles don't keep: Dhan's hourly (2H / 4H) and daily ones
for an Options stock, Yahoo's daily ones (about 5 years, for the weekly SMA 200) for a CASH page stock.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import quote

import pandas as pd
import requests

import dhan_data

IST = dhan_data.IST

# timeframe: (trend SMAs (fast, slow), SMA of the RSI at least (bullish) / at most (bearish), the SMAs the close
# crosses on this candle, the SMAs it crossed on the candle before, the SMAs crossed vs their previous value,
# RSI crossing above (bullish) / below (bearish))
RULES = {
    "2H": dict(trend=(16, 50), rsi_sma=(45, 50), now=(16, 20, 50, 200), before=(16, 20, 60, 200),
               vs_prev=(60, 200), rsi=(60, 40)),
    "4H": dict(trend=(14, 50), rsi_sma=(45, 50), now=(16, 20, 50, 200), before=(16, 20, 60, 200),
               vs_prev=(60, 200), rsi=(60, 40)),
    "D": dict(trend=(16, 50), rsi_sma=(45, 50), now=(14,), before=(14, 20, 60, 200),
              vs_prev=(14, 20, 60, 200), rsi=(60, 40)),
}
NAMES = {"2H": "2H RSI", "4H": "4H RSI", "D": "Daily RSI", "W": "Weekly RSI"}
INTRADAY_DAYS = 240  # hourly candles: enough for the 4H SMA 200 and the chart's 100 candles
DAILY_DAYS = 1900    # daily candles: about 5 years, for the weekly SMA 200
CHUNK_DAYS = 85      # Dhan's intraday history: at most 90 days a request
YAHOO_RANGE = "5y"


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder's RSI (as Chartink's)."""
    diff = close.diff()
    up = diff.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    down = (-diff.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / down)


def crossed(a: pd.Series, b: pd.Series, above: bool) -> pd.Series:
    """`a` crossing `b` on this candle: above it now, at or below it on the candle before (or the other way)."""
    if above:
        return (a > b) & (a.shift(1) <= b.shift(1))
    return (a < b) & (a.shift(1) >= b.shift(1))


def strategy(frame: pd.DataFrame, tf: str, bullish: bool) -> pd.Series:
    """True on the candles where the `tf` strategy (RULES) holds. `frame`: o, h, l, c, v, oldest first."""
    r = RULES[tf]
    c, v = frame["c"], frame["v"]
    sma = {n: c.rolling(n).mean() for n in {200, *r["trend"], *r["now"], *r["before"], *r["vs_prev"]}}
    rs = rsi(c)
    rs_sma = rs.rolling(14).mean()
    fast, slow = sma[r["trend"][0]], sma[r["trend"][1]]
    if bullish:
        trend = (c > frame["o"]) & (c >= sma[200]) & (fast >= slow) & (rs_sma >= r["rsi_sma"][0])
    else:
        trend = (c < frame["o"]) & (c <= sma[200]) & (fast <= slow) & (rs_sma <= r["rsi_sma"][1])
    trend &= v > v.rolling(5).mean()
    trigger = pd.Series(False, index=frame.index)
    for n in r["now"]:
        trigger |= crossed(c, sma[n], bullish)
    for n in r["before"]:
        trigger |= crossed(c, sma[n], bullish).shift(1, fill_value=False)
    for n in r["vs_prev"]:  # the close vs the SMA a candle earlier, crossing it
        trigger |= crossed(c, sma[n].shift(1), bullish)
    trigger |= crossed(rs, pd.Series(r["rsi"][0 if bullish else 1], index=frame.index), bullish)
    return (trend & trigger).fillna(False)


def weekly_strategy(weeks: pd.DataFrame, bullish: bool) -> pd.Series:
    """True on the weeks where the Weekly RSI strategy holds (the RSI crossing its 14-week SMA, or 60 / 40, this
    week or the week before)."""
    c = weeks["c"]
    rs = rsi(c)
    rs_sma = rs.rolling(14).mean()
    if bullish:
        trend = (c >= c.rolling(200).mean()) & (c.rolling(12).mean() >= c.rolling(50).mean()) & \
                (rs_sma < 60) & (rs_sma >= 30)
    else:
        trend = (c <= c.rolling(200).mean()) & (c.rolling(12).mean() <= c.rolling(50).mean()) & (rs_sma < 50)
    level = pd.Series(60 if bullish else 40, index=weeks.index)
    trigger = crossed(rs, rs_sma, bullish) | crossed(rs, level, bullish)
    trigger |= trigger.shift(1, fill_value=False)
    return (trend & trigger).fillna(False)


def first_of_runs(hits: pd.Series) -> pd.Series:
    """Only the first candle of each run of True (one arrow per signal)."""
    return hits & ~hits.shift(1, fill_value=False)


def to_frame(bars: list) -> pd.DataFrame:
    frame = pd.DataFrame([b[:6] for b in bars], columns=["t", "o", "h", "l", "c", "v"])
    frame = frame.drop_duplicates("t").sort_values("t").reset_index(drop=True)
    frame[["o", "h", "l", "c", "v"]] = frame[["o", "h", "l", "c", "v"]].astype(float)
    return frame


def group(frame: pd.DataFrame, build: int) -> pd.DataFrame:
    """Hourly candles grouped into `build`-minute ones, each day from 9:15 (as the chart's: group_bars)."""
    t = pd.to_datetime(frame["t"], unit="s", utc=True).dt.tz_convert(IST)
    slot = ((t.dt.hour * 60 + t.dt.minute - 9 * 60 - 15) // build).astype(int)
    key = t.dt.date.astype(str) + "-" + slot.astype(str)
    return frame.groupby(key, sort=False).agg(t=("t", "first"), o=("o", "first"), h=("h", "max"),
                                              l=("l", "min"), c=("c", "last"), v=("v", "sum")).reset_index(drop=True)


def weekly(daily: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series]:
    """(weekly candles, each daily candle's week number in them)."""
    t = pd.to_datetime(daily["t"], unit="s", utc=True).dt.tz_convert(IST).dt.tz_localize(None)
    week = t.dt.to_period("W-SUN").astype(str)
    weeks = daily.groupby(week, sort=True).agg(t=("t", "last"), o=("o", "first"), h=("h", "max"),
                                               l=("l", "min"), c=("c", "last"), v=("v", "sum"))
    position = pd.Series(range(len(weeks)), index=weeks.index)
    return weeks.reset_index(drop=True), week.map(position)


def marks(tf: str, bars: list) -> list[dict]:
    """[{"t": candle start, "up": bullish, "name": strategy}] where the strategies of `tf` trigger on `bars`
    ((start, open, high, low, close, volume), oldest first; hourly ones for 2H / 4H, grouped here). On Daily the
    Weekly strategy too, on the last daily candle of its week ("weekly": True)."""
    if tf not in RULES or not bars:
        return []
    frame = to_frame(bars)
    if tf in ("2H", "4H"):
        frame = group(frame, 120 if tf == "2H" else 240)
    out = []
    for up in (True, False):
        for i in frame.index[first_of_runs(strategy(frame, tf, up)).to_numpy()]:
            out.append({"t": int(frame.at[i, "t"]), "up": up, "name": f"{NAMES[tf]} {'Bullish' if up else 'Bearish'}"})
    if tf == "D":
        weeks, of_day = weekly(frame)
        last_day = frame.groupby(of_day)["t"].max()
        for up in (True, False):
            for w in weeks.index[first_of_runs(weekly_strategy(weeks, up)).to_numpy()]:
                if w in last_day.index:
                    out.append({"t": int(last_day[w]), "up": up, "weekly": True,
                                "name": f"{NAMES['W']} {'Bullish' if up else 'Bearish'}"})
    return out


# --- Candles with volume ---------------------------------------------------------------------------------------

def dhan_hourly(sid: int, start: datetime | None = None) -> list[tuple]:
    """An Options stock's hourly candles with volume from `start`'s day 9:15 (default INTRADAY_DAYS back) up to
    now, in CHUNK_DAYS requests."""
    now = datetime.now(IST)
    out, start = [], start or now - timedelta(days=INTRADAY_DAYS)
    while start < now:
        end = min(start + timedelta(days=CHUNK_DAYS), now)
        try:
            data = dhan_data.post("/charts/intraday", {
                "securityId": str(sid), "exchangeSegment": "NSE_EQ", "instrument": "EQUITY", "interval": "60",
                "oi": False, "fromDate": start.strftime("%Y-%m-%d 09:15:00"),
                "toDate": end.strftime("%Y-%m-%d %H:%M:%S")})
            out += dhan_data._bars(data)
        except dhan_data.DhanError:
            if end >= now:  # the latest part is needed; an older one missing only shortens the history
                raise
        start = end
    return out


def dhan_daily(sid: int, hourly: list[tuple]) -> list[tuple]:
    """An Options stock's daily candles with volume, DAILY_DAYS back, today's built from `hourly` when Dhan's
    daily has none yet (it comes after the close)."""
    return with_today(list(dhan_data.daily_candles(sid, days=DAILY_DAYS)), hourly)


def with_today(bars: list[tuple], hourly: list[tuple]) -> list[tuple]:
    """Daily `bars` plus today's candle built from `hourly` when they have none for today yet."""
    bars = list(bars)
    today = datetime.now(IST).date()
    if hourly and (not bars or datetime.fromtimestamp(bars[-1][0], IST).date() < today):
        fine = [b for b in hourly if datetime.fromtimestamp(b[0], IST).date() == today]
        if fine:
            bars.append((fine[0][0], fine[0][1], max(b[2] for b in fine), min(b[3] for b in fine), fine[-1][4],
                         sum(b[5] or 0 for b in fine)))
    return bars


def yahoo_daily(symbol: str) -> list[tuple]:
    """A CASH page stock's daily candles with volume from Yahoo, YAHOO_RANGE back."""
    import volume_profile as vp
    reply = requests.get(vp.YAHOO_CHART_URL.format(quote(f"{symbol}.NS", safe="")),
                         params={"interval": "1d", "range": YAHOO_RANGE}, headers=vp.HEADERS, timeout=30)
    if reply.status_code == 404:
        return []
    reply.raise_for_status()
    result = (reply.json()["chart"]["result"] or [None])[0]
    if not result or not result.get("timestamp"):
        return []
    q = result["indicators"]["quote"][0]
    rows = zip(result["timestamp"], q["open"], q["high"], q["low"], q["close"], q["volume"])
    return [(int(t), o, h, l, c, v or 0) for t, o, h, l, c, v in rows if None not in (o, h, l, c)]
