"""
Sellers' list: which F&O stocks' options are worth SELLING today (the Option sellers' list page, sell_candidates_page.py).
Made once a day by the sell_candidates GitHub job into sell-candidates/latest.json on the auto-trader-data branch.

For every F&O stock (strike_steps.fno_atr: close, ATR 14, strike interval, lot), at the nearest monthly expiry at least
MIN_DAYS away:
  * ATM IV: the average of the ATM CE's and PE's implied volatility (Dhan's option chain, one stock every 3 seconds).
  * RV 20: the stock's realized volatility, the standard deviation of its last 20 daily log returns x sqrt(252), in %.
  * IV / RV: above 1, the options price in a bigger move than the stock has been making: rich premium, the seller's
    edge; at or below 1 the premium is cheap.
  * RV 1Y: the same over the last year's daily returns (RV_YEAR_DAYS; split-sized jumps left out). IV / RV 1Y: the
    buyers' test. Squeeze: RV 20 / RV 1Y, below 1 the stock is quieter than usual. Tested on 15,578 F&O stock-months
    (23 Dec 2026): the most squeezed fifth moved about 32% more the next month than its last 20 days, so options
    priced off that quiet spell are cheaper than they look against RV 20. (A squeeze breakout gave no direction.)
  * ATR / strike: strikes moved on a normal day. Low suits a seller (a sold strike out of the money stays out of reach).
  * Premium / ATR: the ATM CE's and PE's average price over the ATR: how much premium a normal day's move is set against.
  * Spread %: the ATM CE's and PE's bid-ask spread over their price (the cost of getting in and out).
  * OI: the ATM CE's and PE's open interest, contracts.
  * Event: the next board meeting for results or a dividend (NSE's event calendar) on or before the expiry.
  * POC gap: the 1 year POC against the previous year's (cash_vp.py's "1Y POC" and "PY POC"), % of the price, and how
    near the price is to the nearer of them. Tested on 13,353 F&O stock-months (2021-2026, 23 Dec 2026): with the two
    POCs within 20% and the price near them ("calm zone") a stock moved 6-8% less the next month than like stocks; far
    from both, or the POCs 35%+ apart ("moving"), it moved more.
SELLERS: a stock passes (pass) with IV / RV >= IV_RV_MIN, ATR / strike <= RATIO_MAX, spread <= SPREAD_MAX and no event
before the expiry. BUYERS (buy_pass): IV / RV 1Y <= BUY_IV_RV_MAX (the premium cheap for the stock's usual movement) and
spread <= SPREAD_MAX; the zone is shown, not required. Rules of thumb, not yet proven on this app's trades.

  python sell_candidates.py OUT_DIR    (the data branch's folder; Dhan's secrets in the environment)
"""

from __future__ import annotations

import json
import math
import sys
import time
from datetime import date, datetime
from pathlib import Path

FILE = "sell-candidates/latest.json"
IV_RV_MIN = 1.2
RATIO_MAX = 2.5
SPREAD_MAX = 3.0  # %
BUY_IV_RV_MAX = 1.0
IV_SPREAD_MAX = 10.0  # % spread above which the option's IV is left out (no IV / RV)
CALM_GAP, CALM_NEAR = 20.0, 7.0  # POC gap and nearness (%) of a "calm zone"
MOVING_GAP, MOVING_FAR = 35.0, 15.0  # POCs this far apart, or the price this far from both: "moving"
EVENTS = ("Financial Results", "Dividend")  # board meeting purposes that move a stock's options
RV_DAYS = 20
RV_YEAR_DAYS = 250
RV_YEAR_MIN = 200  # fewer returns than this: no RV 1Y
JUMP = 0.25  # a daily log return this big is a split / bonus, not a move
MIN_DAYS = 7  # an expiry closer than this is passed over for the next one (near expiry the IV is noisy)


def realized_vol(closes: list[float]) -> float | None:
    """Annualised standard deviation of the daily log returns of `closes` (oldest first), in %."""
    if len(closes) < RV_DAYS + 1:
        return None
    last = closes[-(RV_DAYS + 1):]
    returns = [math.log(b / a) for a, b in zip(last, last[1:]) if a > 0 and b > 0]
    if len(returns) < RV_DAYS:
        return None
    mean = sum(returns) / len(returns)
    var = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    return round(math.sqrt(var) * math.sqrt(252) * 100, 2)


def realized_vol_year(closes: list[float]) -> float | None:
    """realized_vol over the last RV_YEAR_DAYS returns, split-sized jumps left out, in %."""
    last = closes[-(RV_YEAR_DAYS + 1):]
    returns = [math.log(b / a) for a, b in zip(last, last[1:]) if a > 0 and b > 0]
    returns = [r for r in returns if abs(r) < JUMP]
    if len(returns) < RV_YEAR_MIN:
        return None
    mean = sum(returns) / len(returns)
    var = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    return round(math.sqrt(var) * math.sqrt(252) * 100, 2)


def closes_by_stock(symbols: list[str]) -> dict[str, list[float]]:
    """About a year of daily closes of each stock, oldest first (stock_market_data.db)."""
    import strike_steps

    rows = strike_steps.db_rows(
        "SELECT symbol, date, close FROM stock_ohlc_indicators WHERE date >= date((SELECT MAX(date) FROM "
        "stock_ohlc_indicators), '-400 days') ORDER BY date")
    out: dict[str, list[float]] = {}
    wanted = set(symbols)
    for symbol, _, close in rows:
        name = symbol.removesuffix(".NS")
        if name in wanted and close:
            out.setdefault(name, []).append(float(close))
    return out


def board_meetings() -> dict[str, list[dict]]:
    """{symbol: [{"date": ISO, "purpose"}]} of the coming board meetings for results or dividends (NSE)."""
    import filings

    try:
        rows = filings._get(filings.API + "event-calendar").json()
    except Exception as exc:  # no calendar: no event flags (noted in the file)
        print("No NSE event calendar:", exc)
        return {}
    out: dict[str, list[dict]] = {}
    for r in rows if isinstance(rows, list) else []:
        purpose = r.get("purpose") or ""
        if not any(e in purpose for e in EVENTS):
            continue
        try:
            when = datetime.strptime(r["date"], "%d-%b-%Y").date().isoformat()
        except (KeyError, ValueError):
            continue
        out.setdefault(r.get("symbol", ""), []).append({"date": when, "purpose": purpose})
    return out


def atm_row(rows: list[dict], spot: float, step: float) -> dict | None:
    if not rows or not spot:
        return None
    atm = round(spot / step) * step
    return min(rows, key=lambda r: abs(r["strike"] - atm))


def spread_pct(bid, ask) -> float | None:
    if not bid or not ask or ask <= 0 or bid <= 0:
        return None
    return 100 * (ask - bid) / ((ask + bid) / 2)


def mean(*values) -> float | None:
    got = [float(v) for v in values if v is not None and not (isinstance(v, float) and math.isnan(v)) and v > 0]
    return round(sum(got) / len(got), 2) if got else None


def poc_zone(price: float, levels: dict) -> dict:
    """{"poc_gap", "poc_near" (% of the price), "zone": "calm" / "moving" / ""} from the 1Y and previous year POCs."""
    one, prev = levels.get("1Y POC"), levels.get("PY POC")
    if not one or not prev or not price:
        return {"poc_gap": None, "poc_near": None, "zone": ""}
    gap = 100 * abs(one - prev) / price
    near = 100 * min(abs(price - one), abs(price - prev)) / price
    zone = "calm" if gap < CALM_GAP and near < CALM_NEAR else "moving" if gap >= MOVING_GAP or near >= MOVING_FAR else ""
    return {"poc_gap": round(gap, 1), "poc_near": round(near, 1), "zone": zone}


def judge_buy(row: dict) -> list[str]:
    """Why a stock's options are not cheap to buy (empty: they are)."""
    why = []
    if row["iv_rv1y"] is None:
        why.append("no RV 1Y" if not row.get("rv_year") else "no reliable IV")
    elif row["iv_rv1y"] > BUY_IV_RV_MAX:
        why.append(f"IV / RV 1Y over {BUY_IV_RV_MAX:g}")
    if row["spread"] is None or row["spread"] > SPREAD_MAX:
        why.append(f"spread over {SPREAD_MAX:g}%" if row["spread"] else "no bid / ask")
    return why


def judge(row: dict) -> list[str]:
    """Why a stock fails (empty: it passes)."""
    why = []
    if row["iv_rv"] is None:
        why.append("no reliable IV")
    elif row["iv_rv"] < IV_RV_MIN:
        why.append(f"IV / RV under {IV_RV_MIN:g}")
    if row["ratio"] > RATIO_MAX:
        why.append(f"ATR / strike over {RATIO_MAX:g}")
    if row["spread"] is None or row["spread"] > SPREAD_MAX:
        why.append(f"spread over {SPREAD_MAX:g}%" if row["spread"] else "no bid / ask")
    if row["event"]:
        why.append(f"{row['event']['purpose']} {row['event']['date']}")
    return why


def cash_levels(data_dir: str | None) -> dict:
    """cash_vp.py's stocks ({symbol: {"1Y POC", "PY POC", ...}}): the data branch's folder, else GitHub's copy."""
    try:
        if data_dir and (Path(data_dir) / "cash-vp" / "levels.json").exists():
            return json.loads((Path(data_dir) / "cash-vp" / "levels.json").read_text(encoding="utf-8"))["stocks"]
        import futures_simulator as fs

        return fs.data_file("cash-vp/levels.json").json()["stocks"]
    except Exception as exc:
        print("No cash volume profile levels:", exc)
        return {}


def build(limit: int | None = None, data_dir: str | None = None) -> dict:
    import dhan_data as dd
    import strike_steps

    frame, atr_date, _ = strike_steps.fno_atr()
    frame = frame.dropna(subset=["dhan_id"])
    if limit:
        frame = frame.head(limit)
    closes = closes_by_stock(list(frame["symbol"]))
    meetings = board_meetings()
    cash = cash_levels(data_dir)
    expiry = None
    rows, missed = [], []
    for r in frame.itertuples():
        u = dd.stock(r.symbol, int(r.dhan_id), float(r.step))
        try:
            if expiry is None:  # stock options all expire together (monthly): asked once
                listed = dd.expiries(u)
                expiry = next((e for e in listed if (date.fromisoformat(e) - date.today()).days >= MIN_DAYS), listed[-1])
            time.sleep(3)  # Dhan allows one option chain request every 3 seconds
            spot, chain = dd.option_chain(expiry, u)
        except dd.DhanError as exc:
            missed.append(f"{r.symbol}: {exc}"[:120])
            continue
        a = atm_row(chain, spot, float(r.step))
        if not a:
            missed.append(f"{r.symbol}: no chain")
            continue
        iv = mean(a.get("ce_iv"), a.get("pe_iv"))
        rv = realized_vol(closes.get(r.symbol, []))
        rv_year = realized_vol_year(closes.get(r.symbol, []))
        premium = mean(a.get("ce_ltp"), a.get("pe_ltp"))
        spreads = [s for s in (spread_pct(a.get("ce_bid"), a.get("ce_ask")), spread_pct(a.get("pe_bid"), a.get("pe_ask")))
                   if s is not None]
        upcoming = sorted((m for m in meetings.get(r.symbol, []) if date.today().isoformat() <= m["date"] <= expiry),
                          key=lambda m: m["date"])
        row = {
            "symbol": r.symbol, "price": round(float(spot), 2), "atm": a["strike"], "lot": int(r.lot_size or 0),
            "atr": round(float(r.atr_14), 2), "step": float(r.step), "ratio": round(float(r.ratio), 2),
            "iv": iv, "rv": rv,
            # IV from a stale last price (a wide spread: the option hardly traded) is not trusted
            "iv_rv": round(iv / rv, 2) if iv and rv and spreads and max(spreads) <= IV_SPREAD_MAX else None,
            "rv_year": rv_year,
            "iv_rv1y": round(iv / rv_year, 2) if iv and rv_year and spreads and max(spreads) <= IV_SPREAD_MAX else None,
            "squeeze": round(rv / rv_year, 2) if rv and rv_year else None,
            "premium": premium, "premium_atr": round(premium / float(r.atr_14), 2) if premium and r.atr_14 else None,
            "spread": round(max(spreads), 2) if spreads else None,
            "oi": int((a.get("ce_oi") or 0) + (a.get("pe_oi") or 0)),
            "event": upcoming[0] if upcoming else None,
            **poc_zone(float(spot), cash.get(r.symbol, {})),
        }
        row["why_not"] = judge(row)
        row["pass"] = not row["why_not"]
        row["buy_why_not"] = judge_buy(row)
        row["buy_pass"] = not row["buy_why_not"]
        rows.append(row)
        print(f"{r.symbol}: IV {iv} RV {rv} ratio {row['ratio']} {'PASS' if row['pass'] else row['why_not']}", flush=True)
    return {"updated": datetime.now(dd.IST).isoformat(timespec="minutes"), "expiry": expiry, "atr_date": atr_date,
            "rules": {"iv_rv_min": IV_RV_MIN, "ratio_max": RATIO_MAX, "spread_max": SPREAD_MAX,
                      "buy_iv_rv_max": BUY_IV_RV_MAX},
            "events_read": bool(meetings), "stocks": rows, "missed": missed}


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else ".") / FILE
    data = build(int(sys.argv[2]) if len(sys.argv) > 2 else None, sys.argv[1] if len(sys.argv) > 1 else None)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=1), encoding="utf-8")
    print(f"{len(data['stocks'])} stocks, {sum(s['pass'] for s in data['stocks'])} pass; saved to {out}")
