"""
Pre open: F&O stocks whose opening price (set at 9:08 in NSE's pre-open) jumps across a daily SMA, and
whether it lifts the RSI (14) above 60 (or drops it below 40) on 2H, 4H and Daily.

Runs by itself every trading morning (.github/workflows/pre_open.yml, from 9:01 IST):
  1. Loads about a year of daily closes for every F&O stock (Dhan historical data, ids from
     strike_steps.json), and the 2H / 4H / Daily candles from Chartink (rsi_cross.fetch_candles).
  2. At 9:08:15 asks Dhan's quote API once for all stocks. A stock counts only if its last trade is
     from today (on a holiday the quote still shows the last session). If Dhan has no open yet, the
     pre-open price (last price) is used; with neither, it asks again at 9:15:30.
  3. For each SMA (5, 14, 20, 50, 200):
       CROSS UP    yesterday's close was below yesterday's SMA, and the open is above the
                   "live" SMA = (last N-1 closes + open) / N  (what the daily chart will show)
       CROSS DOWN  the opposite.
  4. RSI (14): the last finished candle's RSI vs the RSI with the open as the new candle's price.
  5. Saves every stock's row to pre-open/<date>.json on the auto-trader-data branch, which the Pre open
     page (pre_open_page.py) shows.

    python pre_open.py data          # data: the auto-trader-data worktree
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, time as dtime, timedelta
from typing import Callable

import dhan_data
import rsi_cross
from rsi_cross import rsi  # Wilder's RSI (14), matching Chartink's

HERE = os.path.dirname(os.path.abspath(__file__))
IDS_FILE = os.path.join(HERE, "strike_steps.json")
FOLDER = "pre-open"
SMAS = [5, 14, 20, 50, 200]
SMAS_15M = sorted(SMAS + [125, 375, 500, 1500])  # on 15m also the long ones (1500 candles: about 60 sessions)


def smas(tf: str) -> list[int]:
    """The SMAs worked out on a timeframe."""
    return SMAS_15M if tf == "15m" else SMAS
HISTORY_DAYS = 320  # calendar days: a little over 200 trading days
PRE_OPEN = dtime(9, 8, 15)  # NSE's pre-open sets the open at about 9:08
MARKET_OPEN = dtime(9, 15, 30)  # Dhan's ohlc.open is sure to be there by now
EARLIEST = dtime(8, 30)  # a run started before this stops at once (it would only sit waiting for 9:08)
GIVE_UP = dtime(9, 40)  # no stock traded today by then: a holiday


def stock_ids() -> dict[str, int]:
    """The stocks to check: the Option chain page's, the F&O stocks whose latest daily ATR (14) is above
    opt_ha_alert.MIN_ATR rupees or above MIN_ATR_STEPS strike intervals (opt_ha_alert.tradable; all F&O stocks
    if the ATRs can't be read)."""
    import sqlite3

    import requests

    import strike_steps
    from opt_ha_alert import strike_steps_saved, tradable

    with open(IDS_FILE, encoding="utf-8") as f:
        ids = {k: int(v) for k, v in json.load(f)["ids"].items()}
    try:
        atrs = {s.removesuffix(".NS"): a for s, a in strike_steps.db_rows(strike_steps.LATEST_ATR.format("symbol, atr_14"))}
    except (sqlite3.Error, OSError, requests.RequestException) as e:
        print(f"No ATRs ({e}): checking all {len(ids)} F&O stocks.")
        return ids
    steps = strike_steps_saved()
    return {s: i for s, i in ids.items() if tradable(atrs.get(s), steps.get(s))}


def now() -> datetime:
    return datetime.now(dhan_data.IST)


def today() -> str:
    return now().date().isoformat()


def load_history(ids: dict[str, int], progress: Callable[[int, str], None] | None = None,
                 warn: Callable[[str], None] = print) -> tuple[dict, list[str]]:
    """{symbol: {"D": Dhan daily closes (for the SMAs), "rsi": {"2H"|"4H"|"D": Chartink closes, "15m": Dhan's
    15-minute closes}}}, all up to yesterday, and the symbols that failed. `progress(i, symbol)` after each stock."""
    closes, failed = {}, []
    t = today()
    before_today = lambda start: datetime.fromtimestamp(start, dhan_data.IST).date().isoformat() < t
    try:
        frames = rsi_cross.fetch_candles()  # frame -> symbol -> (start, o, h, l, c)
    except Exception as e:
        frames = {}
        warn(f"2H / 4H / Daily candles failed, so no RSI columns: {e}")
    for i, (sym, sid) in enumerate(ids.items()):
        try:
            daily = [float(b[4]) for b in dhan_data.daily_candles(sid, days=HISTORY_DAYS) if before_today(b[0])]
            closes[sym] = {"D": daily, "rsi": {
                ("D" if frame == "Daily" else frame): [float(r[4]) for r in rows.get(sym, []) if before_today(r[0])]
                for frame, rows in frames.items()}}
            time.sleep(0.22)
            closes[sym]["rsi"]["15m"] = [float(b[4]) for b in intraday(sid) if before_today(b[0])]
        except dhan_data.DhanError as e:
            if "token" in str(e).lower() or "plan" in str(e).lower():
                raise
            failed.append(sym)
        except Exception:
            failed.append(sym)
        if progress:
            progress(i, sym)
        time.sleep(0.22)  # under Dhan's 5 data requests a second
    return closes, failed


def open_prices(ids: dict[str, int]) -> dict[str, float]:
    """{symbol: today's open} from one quote request, for the stocks whose last trade is from today:
    Dhan's open, else (in the pre-open, before 9:15) the last price, which is the pre-open price."""
    data = dhan_data.post("/marketfeed/quote", {"NSE_EQ": list(ids.values())})
    quotes = (data.get("data") or {}).get("NSE_EQ") or {}
    day = now().strftime("%d/%m/%Y")
    out = {}
    for sym, sid in ids.items():
        q = quotes.get(str(sid)) or {}
        if not str(q.get("last_trade_time") or "").startswith(day):
            continue  # nothing traded today yet (or a holiday: the quote is the last session's)
        price = float((q.get("ohlc") or {}).get("open") or 0) or float(q.get("last_price") or 0)
        if price:
            out[sym] = price
    return out


def rsi_flag(closes: list[float], op: float) -> tuple[str, str]:
    """(cell text, cross mark) for the RSI (14) of a timeframe: the last finished candle's RSI vs
    the live RSI with the open as the new candle's price. ▲ = crossed above 60, ▼ = below 40."""
    if len(closes) < 30:
        return "n/a", ""
    before, live = rsi(closes)[-1], rsi(closes + [op])[-1]
    if before is None or live is None:
        return "n/a", ""
    if before <= 60 < live:
        return f"▲60  {before:.0f}→{live:.0f}", "▲"
    if before >= 40 > live:
        return f"▼40  {before:.0f}→{live:.0f}", "▼"
    return f"{live:.0f}", ""


def rsi_level(closes: list[float], target: float) -> float | None:
    """The price of the next candle at which the RSI (14) of `closes` would be `target` (the RSI rises
    with that price, so above it the RSI is above `target`); None if it is not within ±50%."""
    def at(price):
        return rsi(closes + [price])[-1]
    lo, hi = closes[-1] * 0.5, closes[-1] * 1.5
    if at(lo) is None or not at(lo) <= target <= at(hi):
        return None
    for _ in range(40):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if at(mid) < target else (lo, mid)
    return round((lo + hi) / 2, 2)


TIMEFRAMES = ("15m", "2H", "4H", "D")  # 15m: Dhan's 15-minute candles for both the RSI and the SMAs;
# D: the SMAs on Dhan's daily closes (more history), the RSI on Chartink's
INTRADAY_DAYS = 100  # calendar days of 15-minute candles: about 65 sessions, 1600 candles, for the SMA 1500
INTRADAY_CHUNK = 60  # days per Dhan request (it gives at most 90 a time)


def intraday(sid: int, minutes: int = 15) -> list[tuple]:
    """A stock's `minutes` candles of the last INTRADAY_DAYS days from Dhan, oldest first, in INTRADAY_CHUNK
    day requests."""
    end, out = now(), []
    start = end - timedelta(days=INTRADAY_DAYS)
    while start < end:
        stop = min(start + timedelta(days=INTRADAY_CHUNK), end)
        data = dhan_data.post("/charts/intraday", {
            "securityId": str(sid), "exchangeSegment": "NSE_EQ", "instrument": "EQUITY",
            "interval": str(minutes), "oi": False,
            "fromDate": start.strftime("%Y-%m-%d 09:15:00"), "toDate": stop.strftime("%Y-%m-%d %H:%M:%S")})
        out += [b for b in dhan_data._bars(data) if not out or b[0] > out[-1][0]]
        start = stop
        time.sleep(0.22)  # under Dhan's 5 data requests a second
    return out


def sma_cross(closes: list[float], op: float, n: int) -> tuple[str, str, float | None]:
    """(cell, mark, live SMA) for the SMA `n` of a timeframe: the last close vs its SMA, and the open vs
    the live SMA with the open as the new candle's price."""
    if len(closes) < n:
        return "n/a", "", None
    prev, sma_y = closes[-1], sum(closes[-n:]) / n
    live = (sum(closes[-(n - 1):]) + op) / n if n > 1 else op
    if prev < sma_y and op > live:
        return "▲ CROSS UP", "▲", live
    if prev > sma_y and op < live:
        return "▼ CROSS DOWN", "▼", live
    return ("above" if op > live else "below"), "", live


def check(series: dict, op: float) -> dict:
    """A stock's row: per timeframe (2H, 4H, D) its SMA cells ("D SMA14" ...), its SMA crosses ("SMA cross D":
    "▲14 ▲20") and its RSI ("RSI D", crosses in "RSI cross": "▲D")."""
    prev = series["D"][-1]
    row = {"Prev close": prev, "Open": op, "Gap %": round((op / prev - 1) * 100, 2)}
    rsi_hits = []
    for tf in TIMEFRAMES:
        chartink = (series.get("rsi") or {}).get(tf) or []
        if chartink and abs(chartink[-1] / prev - 1) > 0.05:
            chartink = []  # Chartink's history not yet adjusted for a split / bonus (TECHM 30 Nov 2026): no values
        text, mark = rsi_flag(chartink, op)
        row[f"RSI {tf}"] = text
        # The last finished candle's RSI, and for one in the 50-60 zone (a bullish stock often jumps from there
        # straight over 60) the price at which the RSI would be 60: the page's RSI 50-60 tab.
        before = rsi(chartink)[-1] if len(chartink) >= 30 else None
        row[f"RSI prev {tf}"] = round(before, 1) if before is not None else None
        row[f"RSI 60 at {tf}"] = rsi_level(chartink, 60) if before is not None and 50 <= before < 60 else None
        # The levels the open crossed, [mark, price]: the SMAs' and the price where the RSI is 60 (40), for
        # the page's "still holding" checks.
        levels = []
        if mark:
            rsi_hits.append(f"{mark}{tf}")
            level = rsi_level(chartink, 60 if mark == "▲" else 40)
            if level:
                levels.append([mark, level])
        closes = series["D"] if tf == "D" else chartink
        crosses, lives = [], {}
        for n in smas(tf):
            cell, mark, lives[n] = sma_cross(closes, op, n)
            row[f"{tf} SMA{n}"] = cell
            if mark:
                crosses.append(f"{mark}{n}")
                levels.append([mark, round(lives[n], 2)])
        row[f"SMA cross {tf}"] = " ".join(crosses)
        row[f"Levels {tf}"] = levels
        # The trend at the open: the live SMA 20 above the SMA 50 is bullish, below bearish. On 15m the SMA 200
        # too: SMA 20 >= SMA 50 >= SMA 200 bullish, <= <= bearish, else none.
        if tf == "15m":
            s20, s50, s200 = lives[20], lives[50], lives[200]
            row[f"Trend {tf}"] = ("" if None in (s20, s50, s200) else "Bullish" if s20 >= s50 >= s200
                                  else "Bearish" if s20 <= s50 <= s200 else "")
        else:
            row[f"Trend {tf}"] = ("" if lives[20] is None or lives[50] is None else
                                  "Bullish" if lives[20] > lives[50] else "Bearish" if lives[20] < lives[50] else "")
    row["RSI cross"] = " ".join(rsi_hits)
    return row


def rows_of(closes: dict, opens: dict[str, float]) -> list[dict]:
    return [{"Stock": s, **check(closes[s], o)} for s, o in opens.items() if (closes.get(s) or {}).get("D")]


def wait_until(moment: dtime) -> None:
    target = datetime.combine(now().date(), moment, dhan_data.IST)
    if now() < target:
        time.sleep((target - now()).total_seconds())


def run(data_dir: str) -> int:
    path = os.path.join(data_dir, FOLDER, f"{today()}.json")
    if now().weekday() >= 5:
        print("Weekend: nothing to do.")
        return 0
    if os.path.exists(path):
        print(f"{path} is already saved (an earlier run): nothing to do.")
        return 0
    if now().time() < EARLIEST:
        print(f"Started at {now():%H:%M} IST, before {EARLIEST:%H:%M}: too early to wait for the 9:08 open.")
        return 0
    ids = stock_ids()
    started = time.time()
    closes, failed = load_history(ids)
    print(f"History: {len(closes)} of {len(ids)} stocks in {time.time() - started:.0f}s"
          + (f"; failed: {', '.join(failed)}" if failed else ""))
    # While waiting for 9:08: every stock's past candles, so the page reads one file instead of Dhan all day.
    try:
        import candle_store
        candle_store.save(data_dir, ids, today())
    except Exception as e:  # the page fetches them itself then
        print(f"Past candles not saved: {e}")

    wait_until(PRE_OPEN)
    opens, tries = {}, 0
    while True:
        tries += 1
        try:
            opens = open_prices(ids)
        except dhan_data.DhanError as e:
            print(f"Dhan quote failed: {e}")
            opens = {}
        print(f"{now():%H:%M:%S} try {tries}: {len(opens)} stocks have an open")
        if len(opens) >= len(ids) // 2:
            break
        if now().time() >= GIVE_UP:
            print("No open prices: a holiday, or Dhan is down. Nothing saved.")
            return 0
        if now().time() < MARKET_OPEN:
            wait_until(MARKET_OPEN)
        else:
            time.sleep(120)

    rows = rows_of(closes, opens)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"date": today(), "at": now().strftime("%H:%M:%S"), "stocks": len(ids),
                   "rows": rows, "no_history": failed}, f, ensure_ascii=False)
    hits = sum(bool(r["RSI cross"] or any(r[f"SMA cross {tf}"] for tf in TIMEFRAMES)) for r in rows)
    print(f"Saved {path}: {len(rows)} stocks, {hits} hits")
    alert(rows)
    return 0


def alert(rows: list[dict]) -> None:
    """Telegram: the stocks whose open crossed the RSI 60 / 40 or the 14-day SMA (the ones the RSI backtests
    favour), RSI crosses first; the rest are on the page."""
    import telegram_alerts as tg
    from html import escape
    def sma14(r):  # the timeframes whose SMA 14 the open crossed: "▲D ▲2H"
        return " ".join(f"{r[f'SMA cross {tf}'][r[f'SMA cross {tf}'].index('14') - 1]}{tf}" for tf in ("2H", "4H", "D")
                        if "14" in r[f"SMA cross {tf}"].replace("▲", " ").replace("▼", " ").split())
    def rsi_x(r):  # the RSI crosses but the 15m ones (on the page only)
        return " ".join(x for x in r["RSI cross"].split() if x[1:] != "15m")
    # The RSI crosses, and the Daily SMA 14 crosses (the best Daily RSI signals in the 16-27 Nov 2026 trades);
    # 2H / 4H SMA crosses at the open are too many for a message: they are on the page.
    picked = [r for r in rows if rsi_x(r) or "D" in sma14(r)]
    picked.sort(key=lambda r: (-rsi_x(r).count("▲") - rsi_x(r).count("▼"), -abs(r["Gap %"])))
    head = (f"🌅 <b>Pre open {now():%d %b}</b> · {len(picked)} stocks whose open crossed the RSI 60/40 or the "
            f"Daily SMA 14 (2H / 4H / Daily tabs: {tg.APP.rsplit('/', 1)[0]}/pre-open)")
    lines = []
    for r in picked:
        both = rsi_x(r) + " " + sma14(r)
        mark = "🟢" if "▲" in both and "▼" not in both else "🔴" if "▼" in both and "▲" not in both else "⚪"
        smas = " · ".join(f"{'Daily' if tf == 'D' else tf} SMA {r[f'SMA cross {tf}']}"
                          for tf in ("D", "4H", "2H") if r[f"SMA cross {tf}"])
        what = " · ".join(x for x in (f"RSI {rsi_x(r).replace('D', 'Daily')}" if rsi_x(r) else "",
                                       smas) if x)
        lines.append(f"{mark} <b>{tg.chart(r['Stock'])}</b> {r['Open']:g} ({r['Gap %']:+.2f}%) · {escape(what)}")
    if lines:
        tg.send_lines(head, lines)


if __name__ == "__main__":
    sys.exit(run(sys.argv[1] if len(sys.argv) > 1 else "data"))
