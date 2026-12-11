"""
NIFTY and BANKNIFTY predictor: the day's likely range, upper and lower targets, bias and day type (trending or range), worked
out between 9:08 and 9:15 from:

  * India VIX: the 1-day expected move (VIX / sqrt(365) of the price; BANKNIFTY x VIX_SCALE), next to the 14-day ATR;
  * the volume profile of NIFTY itself (Weekly, Monthly, 3M levels: volume_profile_levels.json), of yesterday's
    session (a time profile of its 15-minute bars) and of the heavyweights: the NIFTY 50 stocks that make up
    COVER of the index by weight (NSE's monthly weightage file), each one's open against its own Weekly and
    Monthly value area, and the room to its next level up and down, weighted into NIFTY points;
  * the option chain (nearest expiry): put / call OI ratio near the money, the biggest call OI strike above
    (resistance) and put OI strike below (support). Before 9:15 the OI is yesterday's closing OI;
  * the daily SMA 5, 20, 200 and the 15-minute SMA 5, 25, 50, 200;
  * yesterday's CPR width and range (narrow CPR, inside day / NR7: a trending day is more likely).

NIFTY's open is estimated from the heavyweights' 9:08 pre-open prices (weighted by
index weight; Dhan's quote). Runs in .github/workflows/pre_open.yml right after the Pre open (python nifty_predictor.py data)
and saves pre-open/nifty/<date>.json and pre-open/banknifty/<date>.json on the auto-trader-data branch; the Pre
open page's NIFTY predictor tab
shows it and checks it against what the day did.
"""

from __future__ import annotations

import csv
import io
import json
import os
import sys
import zipfile
from datetime import date, datetime, timedelta

import numpy as np
import requests

import cpr
import dhan_data
from volume_profile import INDEX_MEMBERS

FOLDERS = {"NIFTY": "pre-open/nifty", "BANKNIFTY": "pre-open/banknifty"}
WEIGHTS_URL = ("https://www.niftyindices.com/Market_Capitalisation_Weightage_Beta_for_NIFTY_50_And_NIFTY_Next_50/"
               "mcwb_{}.zip")
COVER = 0.80                     # heavyweights: the biggest stocks until they make up this share of NIFTY
DAILY_SMAS = (5, 20, 200)
M15_SMAS = (5, 25, 50, 200)
VP_PERIODS = ("Weekly", "Monthly", "3M")
TPO_STEP = 0.0002               # bin of yesterday's time profile, share of the price (NIFTY about 5 points)
NEAR_STRIKES = 10                # strikes each side of the money for the OI read
CHAIN_STRIKES = 20               # strikes each side kept in the saved chain
CHAIN_FIELDS = ("strike", "ce_oi", "ce_oi_chg", "ce_ltp", "ce_iv", "pe_oi", "pe_oi_chg", "pe_ltp", "pe_iv")
MERGE_PCT = 0.08                 # levels closer than this (% of price) are one target
BIAS_CUT = 0.25                  # |score| above this: Bullish / Bearish
# Tuned by backtest_index_predictor.py (see its notes): the bias score's weights per part, the trend points per
# day-type sign (TREND_AT or more: trending, RANGE_AT or less: range), the range's width per day type and its lean.
PART_WEIGHTS = {"Daily SMA": 0.2, "15m SMA": 0.2, "Heavyweights VP": 0.2, "Index VP": 0.15, "Options OI": 0.15,
                "India VIX": 0.1, "Gap": 0.0}
TREND_POINTS = {"narrow CPR": 1, "wide CPR": -1, "inside / NR7 day": 1, "outside range": 2, "outside value": 1,
                "inside value": -1, "SMAs agree": 1, "VIX rising": 1, "OI walls close": -1, "big gap": 1}
TREND_AT, RANGE_AT = 3, 1
# Backtest Mar-Dec 2026 (backtest_index_predictor.py, 192 sessions each): neither the bias nor the day type beat a coin
# toss (bias right on 46-57% of the days it called, predicted trending days trended 46-51%), so the range neither
# widens / narrows with the day type nor leans with the bias.
DAY_FACTOR = {"Trending": 1.0, "Range": 1.0, "Either": 1.0}
LEAN = 0.0
# The self-adjusting range: k = the RANGE_HOLD quantile, over the last AUTO_DAYS sessions, of the day's furthest move
# from its open in expected moves, so about RANGE_HOLD of days stay inside (K_DEFAULT without the history).
RANGE_HOLD, AUTO_DAYS, K_DEFAULT = 0.70, 60, 1.0
VIX_MOVE = 5.0                   # VIX up (down) this % from the last close: rising (falling)
HEADERS = {"User-Agent": "Mozilla/5.0"}
VIX_SCALE = {"BANKNIFTY": 1.25}  # India VIX is NIFTY's; BANKNIFTY usually moves about this much more


def ist_date(t: float) -> date:
    return datetime.fromtimestamp(t, dhan_data.IST).date()


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------

def weights(today: date, index: str = "NIFTY") -> tuple[str, dict[str, float]]:
    """(month, {symbol: weight %}) from NSE's newest monthly weightage file (the last three months tried). NIFTY: the
    file's weights. BANKNIFTY (not in the file): its member banks' index market caps (free float) from the NIFTY 50
    and Next 50 lists, as shares; the small banks in neither list are left out, so it's approximate."""
    first = today.replace(day=1)
    month = first
    for _ in range(3):
        month = month.replace(day=1) - timedelta(days=1)
        try:
            reply = requests.get(WEIGHTS_URL.format(month.strftime("%b%y").lower()), headers=HEADERS, timeout=20)
            if reply.status_code != 200 or not reply.content.startswith(b"PK"):
                continue
            with zipfile.ZipFile(io.BytesIO(reply.content)) as z:
                texts = [z.read(n).decode("utf-8", "replace") for n in ("nifty50_mcwb.csv", "niftynext50_mcwb.csv")]
        except (requests.RequestException, zipfile.BadZipFile, KeyError):
            continue
        weight, mcap = {}, {}
        for k, text in enumerate(texts):
            lines = text.splitlines()
            start = next((i for i, x in enumerate(lines) if x.startswith("Sr. No")), None)
            for row in csv.DictReader(lines[start:]) if start is not None else []:
                try:
                    sym = row["Security Symbol"].strip()
                    mcap[sym] = float(row["Index Market Capitalisation (Rs. Crores)"])
                    if k == 0:
                        weight[sym] = float(row["Weightage (%)"])
                except (KeyError, TypeError, ValueError, AttributeError):
                    pass
        if index == "NIFTY" and len(weight) >= 45:
            return month.strftime("%b %Y"), weight
        if index != "NIFTY":
            banks = {s: mcap[s] for s in INDEX_MEMBERS[index][1] if s in mcap}
            total = sum(banks.values())
            if len(banks) >= 5:
                return month.strftime("%b %Y") + " (approx.)", {s: 100 * v / total for s, v in banks.items()}
    raise LookupError("NSE's weightage file couldn't be read")


def heavyweights(w: dict[str, float]) -> dict[str, float]:
    """The biggest stocks until they hold COVER of the index: {symbol: weight %}."""
    out, total = {}, 0.0
    for s, x in sorted(w.items(), key=lambda kv: -kv[1]):
        out[s] = x
        total += x
        if total >= COVER * 100:
            break
    return out


def sma(values: list[float], n: int) -> float | None:
    return sum(values[-n:]) / n if len(values) >= n else None


def time_profile(bars: list[tuple], step: float) -> dict | None:
    """POC, VAH, VAL of one session's 15-minute bars, each bar counting once over its range (a TPO profile)."""
    if not bars:
        return None
    from volume_profile import profile, value_area
    high = np.array([b[2] for b in bars], float)
    low = np.array([b[3] for b in bars], float)
    edges, bins = profile(high, low, np.ones(len(bars)), max(round(step), 1))
    poc, bottom, top = value_area(bins)
    return {"POC": (edges[poc] + edges[poc + 1]) / 2, "VAH": edges[top + 1], "VAL": edges[bottom],
            "High": float(high.max()), "Low": float(low.min()), "Close": bars[-1][4]}


def options_read(underlying: dict) -> dict | None:
    """The nearest expiry's OI near the money: PCR, call wall (above), put wall (below), yesterday's OI change, and
    the chain itself (CHAIN_STRIKES each side: OI, OI change, price, IV), kept with the prediction so the OI can be
    backtested later (before 9:15 it is the last session's closing OI)."""
    try:
        expiry = dhan_data.expiries(underlying)[0]
        spot, rows = dhan_data.option_chain(expiry, underlying)
    except Exception as e:  # noqa: BLE001 - the prediction goes on without it
        print(f"Option chain: {e}")
        return None
    if not rows or not spot:
        return None
    atm = dhan_data.atm_strike(spot, underlying)
    step = underlying["step"]
    near = [r for r in rows if abs(r["strike"] - atm) <= NEAR_STRIKES * step]
    ce = sum(r.get("ce_oi") or 0 for r in near)
    pe = sum(r.get("pe_oi") or 0 for r in near)
    above = [r for r in near if r["strike"] >= atm]
    below = [r for r in near if r["strike"] <= atm]
    call_wall = max(above, key=lambda r: r.get("ce_oi") or 0)["strike"] if above else None
    put_wall = max(below, key=lambda r: r.get("pe_oi") or 0)["strike"] if below else None
    return {"expiry": expiry, "spot": spot, "pcr": pe / ce if ce else None, "ce_oi": ce, "pe_oi": pe,
            "ce_chg": sum(r.get("ce_oi_chg") or 0 for r in near), "pe_chg": sum(r.get("pe_oi_chg") or 0 for r in near),
            "call_wall": call_wall, "put_wall": put_wall,
            "call_wall_oi": max((r.get("ce_oi") or 0 for r in above), default=0),
            "put_wall_oi": max((r.get("pe_oi") or 0 for r in below), default=0),
            "chain": [{k: r.get(k) for k in CHAIN_FIELDS} for r in rows
                      if abs(r["strike"] - atm) <= CHAIN_STRIKES * step]}


def vix_history() -> list[tuple[date, float]]:
    """India VIX daily closes, about two years (Yahoo)."""
    reply = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/%5EINDIAVIX",
                         params={"interval": "1d", "range": "2y"}, headers=HEADERS, timeout=20)
    result = reply.json()["chart"]["result"][0]
    closes = result["indicators"]["quote"][0]["close"]
    return [(ist_date(t), c) for t, c in zip(result["timestamp"], closes) if c is not None]


def vix_at(hist: list, day: date) -> dict | None:
    """The VIX as of the morning of `day`: yesterday's close, its change on the day and week, its percentile over a
    year. (Before 9:15 the VIX hasn't moved yet, so "today's change" is yesterday's.)"""
    closes = [c for d, c in hist if d < day][-250:]
    if len(closes) < 30:
        return None
    price = closes[-1]
    return {"price": price, "prev": closes[-2], "pct": 100 * (price / closes[-2] - 1),
            "week": 100 * (price / closes[-6] - 1), "rank": 100 * sum(c <= price for c in closes) / len(closes)}


def atr14(daily: list) -> float:
    trs = [max(h - l, abs(h - daily[i - 1][4]), abs(l - daily[i - 1][4])) for i, (_, _, h, l, _) in
           enumerate(daily) if i]
    return sum(trs[-14:]) / 14


def auto_k(daily: list, vix_hist: list, index: str) -> tuple[float, int, float, float]:
    """(k, days used, typical up, typical down): the RANGE_HOLD quantile of max(high - open, open - low) / the
    expected move, and the medians of (high - open) and (open - low) / the expected move, over the last AUTO_DAYS
    sessions in `daily` (each day's expected move from the VIX and ATR known that morning)."""
    vix = {d: c for d, c in vix_hist}
    vix_days = sorted(vix)
    ratios, ups, downs = [], [], []
    for i in range(max(30, len(daily) - AUTO_DAYS), len(daily)):
        t, o, h, l, c = daily[i]
        d = ist_date(t)
        before = [x for x in vix_days[-400:] if x < d]
        atr = atr14(daily[:i])
        move = o * vix[before[-1]] / 100 / 365 ** 0.5 * VIX_SCALE.get(index, 1) if before else None
        base = (move + atr / 2) / 2 if move else atr / 2
        if base > 0:
            ratios.append(max(h - o, o - l) / base)
            ups.append((h - o) / base)
            downs.append((o - l) / base)
    if len(ratios) < 20:
        return K_DEFAULT, len(ratios), K_DEFAULT / 2, K_DEFAULT / 2
    return (float(np.quantile(ratios, RANGE_HOLD)), len(ratios), float(np.median(ups)), float(np.median(downs)))


def stock_room(levels: dict, op: float) -> tuple[float | None, float | None, int]:
    """(% to the next volume profile level above the open, % to the next below, position: +1 above both the Weekly
    and Monthly value areas ... -1 below both) of one stock."""
    keys = [f"{p} {k}" for p in ("Weekly", "Monthly") for k in ("POC", "VAH", "VAL", "POC top", "POC bottom")]
    vals = [levels[k] for k in keys if levels.get(k)]
    up = [v for v in vals if v > op * 1.001]
    down = [v for v in vals if v < op * 0.999]
    pos = 0
    for p in ("Weekly", "Monthly"):
        vah, val = levels.get(f"{p} VAH"), levels.get(f"{p} VAL")
        if vah and val:
            pos += 1 if op > vah else -1 if op < val else 0
    return ((min(up) / op - 1) * 100 if up else None, (max(down) / op - 1) * 100 if down else None, pos)


# ---------------------------------------------------------------------------
# The prediction
# ---------------------------------------------------------------------------

def clip(x: float) -> float:
    return max(-1.0, min(1.0, x))


def predict(day: date, opens: dict[str, dict], profile: dict, daily: list[tuple], m15: list[tuple],
            w: dict[str, float], month: str, vix_hist: list, oi: dict | None, index: str = "NIFTY") -> dict:
    """The prediction. `opens`: {stock: {"Open", "Prev close"}} at 9:08; `profile`: volume_profile_levels.json;
    `daily`, `m15`: NIFTY's candles (start, open, high, low, close), today's left out here."""
    daily = [b[:5] for b in daily if ist_date(b[0]) < day]
    m15 = [b[:5] for b in m15 if ist_date(b[0]) < day]
    if len(daily) < 30 or not m15:
        raise LookupError("not enough NIFTY candles")
    prev = daily[-1]
    prev_close = prev[4]
    reasons: list[tuple[str, str]] = []  # (part, sentence)

    # Heavyweights: open, gap, VP position and room, weighted.
    heavy = heavyweights(w)
    rows, gap_w, gap_sum, pos_sum, up_sum, up_w, dn_sum, dn_w = [], 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    stocks = {r["Symbol"]: r for r in profile.get("stocks", [])}
    for s, wt in heavy.items():
        o = opens.get(s) or {}
        op, pc = o.get("Open"), o.get("Prev close")
        row = {"Stock": s, "Weight %": wt, "Open": op, "Gap %": round((op / pc - 1) * 100, 2) if op and pc else None}
        if op and pc:
            gap_sum += wt * (op / pc - 1)
            gap_w += wt
        lv = stocks.get(s)
        if op and lv:
            up, dn, pos = stock_room(lv, op)
            row |= {"VP position": {2: "Above W & M value", 1: "Above one value area", 0: "Inside value",
                                    -1: "Below one value area", -2: "Below W & M value"}[pos],
                    "Room up %": round(up, 2) if up is not None else None,
                    "Room down %": round(dn, 2) if dn is not None else None}
            pos_sum += wt * pos / 2
            if up is not None:
                up_sum, up_w = up_sum + wt * up, up_w + wt
            if dn is not None:
                dn_sum, dn_w = dn_sum + wt * dn, dn_w + wt
        rows.append(row)
    covered = sum(r["Weight %"] for r in rows if r.get("VP position"))
    gap = gap_sum / gap_w if gap_w else 0.0
    nifty_open = prev_close * (1 + gap)
    vp_heavy = pos_sum / covered if covered else 0.0
    room_up = up_sum / up_w if up_w else None
    room_dn = dn_sum / dn_w if dn_w else None
    reasons.append(("Heavyweights", f"{len(heavy)} stocks ({sum(heavy.values()):.0f}% of {index}) open "
                    f"{gap * 100:+.2f}% on average, so {index} ≈ {nifty_open:,.0f}. By their own volume profiles they're "
                    f"{'mostly above value (buyers in control)' if vp_heavy > 0.25 else 'mostly below value (sellers in control)' if vp_heavy < -0.25 else 'mostly inside value (balanced)'}."))

    # Volatility: VIX expected move and the ATR; the range's width self-adjusts (auto_k).
    atr = atr14(daily)
    vix = vix_at(vix_hist, day)
    vix_move = nifty_open * vix["price"] / 100 / 365 ** 0.5 * VIX_SCALE.get(index, 1) if vix else None
    base = (vix_move + atr / 2) / 2 if vix_move else atr / 2
    range_k, k_days, typ_up, typ_dn = auto_k(daily, vix_hist, index)
    vix_score = 0.0
    if vix:
        vix_score = -1.0 if vix["pct"] >= VIX_MOVE else 1.0 if vix["pct"] <= -VIX_MOVE else -clip(vix["pct"] / VIX_MOVE) / 2
        reasons.append(("India VIX", f"{vix['price']:.2f} at yesterday's close ({vix['pct']:+.1f}% on the day, "
                        f"{vix['week']:+.1f}% on the week, {vix['rank']:.0f}th percentile of the year): expected move "
                        f"±{vix_move:,.0f} pts; 14-day ATR {atr:,.0f} pts."))

    # SMAs.
    closes = [b[4] for b in daily]
    d_sma = {n: sma(closes, n) for n in DAILY_SMAS}
    c15 = [b[4] for b in m15]
    m_sma = {n: sma(c15, n) for n in M15_SMAS}

    def side(smas: dict) -> float:
        vals = [v for v in smas.values() if v]
        return sum(1 if nifty_open > v else -1 for v in vals) / len(vals) if vals else 0.0

    def stack(smas: dict) -> int:
        vals = [smas[n] for n in sorted(smas) if smas[n]]
        if len(vals) < 2:
            return 0
        return 1 if all(a > b for a, b in zip(vals, vals[1:])) else -1 if all(a < b for a, b in zip(vals, vals[1:])) else 0

    d_side, m_side, d_stack, m_stack = side(d_sma), side(m_sma), stack(d_sma), stack(m_sma)
    word = {1: "stacked up (bullish order)", -1: "stacked down (bearish order)", 0: "mixed"}
    reasons.append(("Daily SMA", "Open vs SMA " + ", ".join(f"{n}: {'above' if nifty_open > v else 'below'} "
                    f"({v:,.0f})" for n, v in d_sma.items() if v) + f"; {word[d_stack]}."))
    reasons.append(("15m SMA", "Open vs SMA " + ", ".join(f"{n}: {'above' if nifty_open > v else 'below'} "
                    f"({v:,.0f})" for n, v in m_sma.items() if v) + f"; {word[m_stack]}."))

    # The index's own volume profile and yesterday's session profile.
    idx = next((r for r in profile.get("indices", []) if r.get("Symbol") == index), {})
    vp_pos = []
    for p in VP_PERIODS:
        vah, val = idx.get(f"{p} VAH"), idx.get(f"{p} VAL")
        if vah and val:
            vp_pos.append(1 if nifty_open > vah else -1 if nifty_open < val else 0)
    vp_nifty = sum(vp_pos) / len(vp_pos) if vp_pos else 0.0
    yest = time_profile([b for b in m15 if ist_date(b[0]) == ist_date(prev[0])], prev_close * TPO_STEP)
    if yest:
        where = ("above yesterday's range" if nifty_open > yest["High"] else "below yesterday's range" if nifty_open < yest["Low"]
                 else "above yesterday's value" if nifty_open > yest["VAH"] else "below yesterday's value"
                 if nifty_open < yest["VAL"] else "inside yesterday's value")
        reasons.append(("Volume profile", f"Opens {where} (VAH {yest['VAH']:,.0f}, POC {yest['POC']:,.0f}, VAL "
                        f"{yest['VAL']:,.0f}); " + ", ".join(f"{p} value {'above' if s > 0 else 'below' if s < 0 else 'inside'}"
                                                             for p, s in zip(VP_PERIODS, vp_pos)) + "."))

    # Options OI.
    oi_score = 0.0
    if oi and oi.get("pcr"):
        oi_score = clip((oi["pcr"] - 1) / 0.4)
        reasons.append(("Options OI", f"PCR {oi['pcr']:.2f} near the money ({'put writers stronger: support below' if oi['pcr'] > 1.1 else 'call writers stronger: a lid above' if oi['pcr'] < 0.9 else 'balanced'}); "
                        f"call wall {oi['call_wall']:,.0f}, put wall {oi['put_wall']:,.0f} (expiry {oi['expiry']}, "
                        "OI as of yesterday's close before 9:15)."))

    # Bias.
    parts = {"Daily SMA": (d_side + d_stack) / 2, "15m SMA": (m_side + m_stack) / 2, "Heavyweights VP": vp_heavy,
             "Index VP": vp_nifty, "Options OI": oi_score, "India VIX": vix_score,
             "Gap": clip((nifty_open - prev_close) / base)}
    if PART_WEIGHTS.get("Gap"):
        reasons.append(("Gap", f"{nifty_open - prev_close:+,.0f} pts against an expected move of ±{base:,.0f}"
                        + (": gaps tend to fill" if PART_WEIGHTS["Gap"] < 0 else ": gaps tend to run") + "."))
    score = sum(parts[k] * PART_WEIGHTS.get(k, 0) for k in parts)
    bias = "Bullish" if score > BIAS_CUT else "Bearish" if score < -BIAS_CUT else "Neutral"

    # Day type: points for a trending day (TREND_POINTS, per sign).
    signs, why = [], []
    day_cpr = cpr.levels(prev[2], prev[3], prev[4])
    widths = [cpr.levels(b[2], b[3], b[4])["Width %"] for b in daily[-21:-1]]
    rank = sum(x < day_cpr["Width %"] for x in widths) / len(widths) if widths else 0.5
    if rank <= 0.3:
        signs.append("narrow CPR")
        why.append(f"narrow CPR ({day_cpr['Width %']:.2f}%, narrower than {100 - rank * 100:.0f}% of the last 20 days)")
    elif rank >= 0.7:
        signs.append("wide CPR")
        why.append(f"wide CPR ({day_cpr['Width %']:.2f}%)")
    ranges = [b[2] - b[3] for b in daily[-7:]]
    if prev[2] - prev[3] <= min(ranges) or (prev[2] <= daily[-2][2] and prev[3] >= daily[-2][3]):
        signs.append("inside / NR7 day")
        why.append("yesterday was an inside day / the narrowest of 7")
    if yest:
        if nifty_open > yest["High"] or nifty_open < yest["Low"]:
            signs.append("outside range")
            why.append("opens outside yesterday's range")
        elif nifty_open > yest["VAH"] or nifty_open < yest["VAL"]:
            signs.append("outside value")
            why.append("opens outside yesterday's value")
        else:
            signs.append("inside value")
            why.append("opens inside yesterday's value")
    if d_stack and d_stack == m_stack:
        signs.append("SMAs agree")
        why.append(f"daily and 15m SMAs both {word[d_stack].split(' (')[0]}")
    if vix and vix["pct"] >= VIX_MOVE:
        signs.append("VIX rising")
        why.append("VIX rising")
    if oi and oi.get("call_wall") and oi.get("put_wall") and oi["call_wall"] - oi["put_wall"] <= 2 * base:
        signs.append("OI walls close")
        why.append(f"call and put walls close together ({oi['put_wall']:,.0f}–{oi['call_wall']:,.0f})")
    if abs(nifty_open - prev_close) >= base / 2:
        signs.append("big gap")
        why.append("a big gap for today's expected move")
    why = [f"{w_} ({TREND_POINTS.get(s_, 0):+g})" for s_, w_ in zip(signs, why)]
    trend_pts = sum(TREND_POINTS.get(x, 0) for x in signs)
    kind = "Trending" if trend_pts >= TREND_AT else "Range" if trend_pts <= RANGE_AT else "Either"
    direction = bias if kind == "Trending" and bias != "Neutral" else ""

    # Range: k (self-adjusting) x the expected move, wider on a trending day, narrower on a range day, leaning
    # with the bias.
    half = range_k * base * DAY_FACTOR[kind]
    lean = clip(score) * LEAN
    low, high = nifty_open - half * (1 - lean), nifty_open + half * (1 + lean)

    # Targets: the levels above and below the open, nearest first.
    levels = []
    for p in VP_PERIODS:
        for k in ("POC", "VAH", "VAL"):
            if idx.get(f"{p} {k}"):
                levels.append((idx[f"{p} {k}"], f"{p} {k}"))
    if yest:
        levels += [(yest[k], f"Yesterday's {k}") for k in ("POC", "VAH", "VAL", "High", "Low")]
    levels += [(day_cpr["Top"], "CPR top"), (day_cpr["Bottom"], "CPR bottom"),
               (2 * day_cpr["Pivot"] - prev[3], "R1"), (2 * day_cpr["Pivot"] - prev[2], "S1")]
    levels += [(v, f"Daily SMA {n}") for n, v in d_sma.items() if v]
    levels += [(v, f"15m SMA {n}") for n, v in m_sma.items() if v]
    if oi:
        levels += [(oi["call_wall"], "Call OI wall"), (oi["put_wall"], "Put OI wall")]
    if room_up is not None:
        levels.append((nifty_open * (1 + room_up / 100), "Heavyweights' next VP level up"))
    if room_dn is not None:
        levels.append((nifty_open * (1 + room_dn / 100), "Heavyweights' next VP level down"))
    reach = 2 * half
    up = sorted((v, n) for v, n in levels if v and nifty_open < v <= nifty_open + reach)
    down = sorted(((v, n) for v, n in levels if v and nifty_open - reach <= v < nifty_open), reverse=True)

    def merge(found: list) -> list[dict]:
        out = []
        for v, n in found:
            if out and abs(v - out[-1]["level"]) <= nifty_open * MERGE_PCT / 100:
                out[-1]["why"] += f", {n}"
            else:
                out.append({"level": round(v, 1), "why": n})
        return out[:3]

    return {"index": index, "date": day.isoformat(), "at": datetime.now(dhan_data.IST).strftime("%H:%M:%S"), "weights": month,
            "prev_close": round(prev_close, 2), "open": round(nifty_open, 2), "gap %": round(gap * 100, 2),
            "bias": bias, "score": round(score, 2), "parts": {k: round(v, 2) for k, v in parts.items()},
            "day type": kind, "direction": direction, "trend points": trend_pts, "day type why": why, "signs": signs,
            "range": [round(low, 1), round(high, 1)], "expected move": round(vix_move, 1) if vix_move else None,
            "base": round(base, 1), "k": round(range_k, 2), "k days": k_days,
            "typical": [round(nifty_open - typ_dn * base, 1), round(nifty_open + typ_up * base, 1)],
            "atr": round(atr, 1), "up": merge(up), "down": merge(down),
            "vix": vix, "oi": oi, "daily sma": {str(n): round(v, 1) for n, v in d_sma.items() if v},
            "m15 sma": {str(n): round(v, 1) for n, v in m_sma.items() if v}, "yesterday": yest,
            "cpr": {k: round(day_cpr[k], 2) for k in ("Pivot", "Top", "Bottom", "Width %")},
            "heavyweights": rows, "covered %": round(covered, 1), "reasons": reasons}


def equity_ids(symbols) -> dict[str, int]:
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "nse_equity_ids.json"), encoding="utf-8") as f:
        all_ids = json.load(f)
    return {s: int(all_ids[s]) for s in symbols if s in all_ids}


def throttled(fn, *args, **kwargs):
    """One Dhan data request, spaced (Dhan allows about 5 a second) and retried when it's refused for the rate."""
    import time
    for attempt in range(5):
        time.sleep(0.25 + attempt * 1.5)
        try:
            return fn(*args, **kwargs)
        except dhan_data.DhanError as e:
            if "429" not in str(e) or attempt == 4:
                raise


def prev_closes(symbols, day: date) -> dict[str, float]:
    """{stock: the last close before `day`} from Dhan's daily candles, one stock at a time (Dhan refuses
    parallel requests). The quote's "close" can't be used: after 3:30 it is the day's last price."""
    out = {}
    for s, sid in equity_ids(symbols).items():
        try:
            bars = [b for b in throttled(dhan_data.daily_candles, sid, days=10) if ist_date(b[0]) < day]
        except Exception as e:  # noqa: BLE001 - that stock is left out
            print(f"{s}: {e}")
            continue
        if bars:
            out[s] = bars[-1][4]
    return out


def stock_opens(closes: dict[str, float], day: date) -> dict[str, dict]:
    """{stock: {"Open", "Prev close"}} from one Dhan quote: the open, else (in the pre-open, before 9:15) the last
    price, which is the pre-open price; only stocks whose last trade is from `day`."""
    ids = equity_ids(closes)
    data = dhan_data.post("/marketfeed/quote", {"NSE_EQ": list(ids.values())})
    quotes = (data.get("data") or {}).get("NSE_EQ") or {}
    out = {}
    for s, sid in ids.items():
        q = quotes.get(str(sid)) or {}
        if not str(q.get("last_trade_time") or "").startswith(day.strftime("%d/%m/%Y")):
            continue  # nothing traded today yet (or a holiday: the quote is the last session's)
        op = float((q.get("ohlc") or {}).get("open") or 0) or float(q.get("last_price") or 0)
        if op:
            out[s] = {"Open": op, "Prev close": closes[s]}
    return out


def gather(day: date, profile: dict, wait=None, index: str = "NIFTY") -> dict:
    """Fetch the inputs (NSE, Dhan, Yahoo) and predict `index`; `wait` (if given) is called once the history is in,
    before the morning's prices are read (the 9:08 pre-open)."""
    underlying = dhan_data.INDICES[index]
    month, w = weights(day, index)
    heavy = heavyweights(w)
    closes = prev_closes(heavy, day)
    daily = throttled(dhan_data.daily_candles, underlying["id"], days=420, instrument="INDEX", segment="IDX_I")
    m15 = throttled(dhan_data.underlying_candles, underlying, 15, days=20)
    vix = vix_history()
    if wait:
        wait()
    opens = stock_opens(closes, day)
    if len(opens) < len(heavy) / 2:
        raise LookupError(f"only {len(opens)} of {len(heavy)} heavyweights have traded today (a holiday, or before 9:08)")
    return predict(day, opens, profile, daily, m15, w, month, vix, options_read(underlying), index)


def telegram(p: dict) -> None:
    import telegram_alerts as ta
    arrow = {"Bullish": "🟢", "Bearish": "🔴"}.get(p["bias"], "⚪")
    kind = f"{p['day type']} day" + (f" ({p['direction']})" if p["direction"] else "")
    lines = [f"🎯 <b>{p.get('index', 'NIFTY')} predictor</b> {datetime.fromisoformat(p['date']):%a %d %b}",
             f"Open ≈ {p['open']:,.0f} ({p['gap %']:+.2f}%) · {arrow} {p['bias']} ({p['score']:+.2f}) · {kind}",
             f"Range {p['range'][0]:,.0f} – {p['range'][1]:,.0f}",
             "Up: " + (" → ".join(f"{t['level']:,.0f}" for t in p["up"]) or "—"),
             "Down: " + (" → ".join(f"{t['level']:,.0f}" for t in p["down"]) or "—")]
    ta.send("\n".join(lines))


def run(data_dir: str) -> int:
    now = datetime.now(dhan_data.IST)
    day = now.date()
    if now.weekday() >= 5:
        print("Weekend: nothing to do.")
        return 0
    import pre_open
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "volume_profile_levels.json"), encoding="utf-8") as f:
        profile = json.load(f)
    for index, folder in FOLDERS.items():
        path = os.path.join(data_dir, folder, f"{day}.json")
        if os.path.exists(path):
            print(f"{path} is already saved.")
            continue
        try:
            p = gather(day, profile, lambda: pre_open.wait_until(pre_open.PRE_OPEN), index)
        except LookupError as e:
            print(f"No {index} prediction: {e}")
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(p, f, ensure_ascii=False, default=float)
        print(f"Saved {path}: {p['bias']} {p['day type']}, range {p['range']}")
        telegram(p)
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1] if len(sys.argv) > 1 else "data"))
