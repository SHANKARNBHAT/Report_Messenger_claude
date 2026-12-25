"""
What's going for it: a daily scan of the F&O stocks for what last year's big movers had in common (24-25 Dec 2026
study: the top 30 gainers vs the bottom 30 losers of the year):
  * big money adding: FII + DII holding up last quarter (73% of the gainers, 30% of the losers),
  * retail cutting: small investors' holding down last quarter (it rose in 93% of the losers),
  * profit growing: the latest quarter's profit per share 15%+ above the same quarter a year before,
  * beating its sector over 6 months, and the sector itself rising (90% of the gainers' sectors rose),
  * strong: the price within 15% of its 52-week high.
One point each (0-6). Picked: 5 or more and no warning (institutions selling while retail buys, or profit falling).
A pattern that went with last year's big moves, not a proven signal: the page keeps each pick's price on the day it was
first picked, to see how the picks do from here.

`python strength_scan.py data` (weekday evenings, .github/workflows/strength_scan.yml) writes into strength/ on the
auto-trader-data branch:
  holdings.json  {symbol: {quarter end: {FII, DII, MF, Promoter, Retail}}}   NSE shareholding filings (XBRL)
  results.json   {symbol: {quarter end: {eps, pat, rev, at}}}               NSE integrated filings (from Jun 2025)
  meta.json      {"checked": {symbol: date}, "sectors": {symbol: sector}, "sectors_at": date}
  days/YYYY-MM-DD.json  the day's rows;  latest.json  the same;  history.json {symbol: {"first": [date, price],
                 "days": [[date, score, picked]]}}
"""

from __future__ import annotations

import json
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

import dhan_data as dd

try:  # this PC's Python needs the Windows certificate store for NSE; GitHub's runners don't
    import truststore

    truststore.inject_into_ssl()
except ImportError:
    pass

FOLDER = "strength"
NSE = "https://www.nseindia.com/api/"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/131.0 Safari/537.36", "Accept": "*/*", "Referer": "https://www.nseindia.com/"}
RECHECK_DAYS = 3  # each stock's filings lists are read again after this many days (a third of the stocks a day)
PROFIT_GROWTH = 0.15
NEAR_HIGH = 0.15
INST_MIN = 0.25  # FII + DII up by at least this many points of the company's shares
PICK_SCORE = 5
SECTOR_ORDER = ["PSU Bank", "Private Bank", "Bank", "Capital Markets", "Fin Services ex Bank", "IT", "Pharma",
                "Healthcare", "Auto", "EV & New Age Auto", "FMCG", "Consumer Durables", "Metal", "Oil & Gas", "Energy",
                "Realty", "Media", "Defence", "Tourism", "Transport & Logistics", "Housing", "Infra", "Manufacturing",
                "Commodities", "Services", "Consumption", "India Digital", "Financial Services", "CPSE", "PSE", "MNC"]
CHECKS = {  # key: (short name, what it means)
    "inst_up": ("Big money adding", "FII + DII holding up last quarter"),
    "retail_down": ("Retail cutting", "small investors' holding down last quarter"),
    "profit_up": ("Profit growing", f"latest quarter's profit per share {PROFIT_GROWTH:.0%}+ above a year before"),
    "beats_sector": ("Beating its sector", "6-month return above its sector index's"),
    "sector_up": ("Sector rising", "its sector index up over 6 months"),
    "near_high": ("Strong", f"price within {NEAR_HIGH:.0%} of its 52-week high"),
}

_session = requests.Session()
_session.headers.update(HEADERS)


def nse(url: str, params: dict | None = None, text: bool = False):
    """An NSE API reply (JSON) or archive file (text); None when it can't be had."""
    for attempt in range(3):
        try:
            reply = _session.get(url, params=params, timeout=40)
            if reply.status_code == 200:
                time.sleep(0.4)
                return reply.text if text else reply.json()
        except (requests.RequestException, ValueError):
            pass
        time.sleep(4 + 4 * attempt)
    return None


def _day(text: str) -> str:
    return datetime.strptime(text.strip().title()[:11], "%d-%b-%Y").date().isoformat()


def read_holdings(symbol: str, known: dict) -> dict:
    """{quarter end: {FII, DII, MF, Promoter, Retail}} (% of the company's shares); new quarters added to `known`."""
    master = nse(NSE + "corporate-share-holdings-master", {"index": "equities", "symbol": symbol}) or []
    for row in master:
        if not row.get("xbrl") or not row.get("date"):
            continue
        q = _day(row["date"])
        if q in known or q < "2024-12-31":
            continue
        x = nse(row["xbrl"], text=True) or ""

        def pc(ctx: str) -> float | None:
            m = re.search(rf'ShareholdingAsAPercentageOfTotalNumberOfShares[^>]*contextRef="{ctx}"[^>]*>([^<]+)<', x)
            return round(100 * float(m.group(1)), 3) if m else None

        found = {"FII": pc("InstitutionsForeign_ContextI"), "DII": pc("InstitutionsDomestic_ContextI"),
                 "MF": pc("MutualFundsOrUTI_ContextI"), "Promoter": pc("ShareholdingOfPromoterAndPromoterGroup_ContextI"),
                 "Retail": pc("ResidentIndividualShareholdersHoldingNominalShareCapitalUpToRsTwoLakh_ContextI")}
        if any(v is not None for v in found.values()):
            known[q] = found
    return known


def read_results(symbol: str, known: dict) -> dict:
    """{quarter end: {eps, pat, rev, at}} from NSE's integrated filings (consolidated when filed, else standalone)."""
    reply = nse(NSE + "integrated-filing-results", {"index": "equities", "symbol": symbol}) or {}
    best: dict[str, dict] = {}
    for row in reply.get("data") or []:
        if not row.get("xbrl") or not row.get("qe_Date") or row.get("consolidated") not in ("Consolidated", "Standalone"):
            continue
        q = _day(row["qe_Date"])
        if q not in best or (row["consolidated"] == "Consolidated" and best[q]["consolidated"] != "Consolidated"):
            best[q] = row
    for q, row in best.items():
        if q in known and known[q].get("cons") == row["consolidated"] and (known[q].get("eps") is not None
                                                                          or known[q].get("pat") is not None):
            continue
        x = nse(row["xbrl"], text=True) or ""

        def num(tag: str) -> float | None:
            m = re.findall(rf'<[\w-]+:{tag}\b[^>]*contextRef="OneD"[^>]*>\s*([-\d.]+)\s*<', x)
            return float(m[0]) if m else None

        # Companies, banks (in-capmkt ...ExtraordinaryItems / ProfitLossForThePeriod) and insurers (no per-share figure).
        eps = next((v for v in map(num, ("BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
                                         "BasicEarningsLossPerShareFromContinuingOperations",
                                         "BasicEarningsPerShareAfterExtraordinaryItems",
                                         "BasicEarningsPerShareBeforeExtraordinaryItems",
                                         "BasicAndDilutedEPSAfterExtraordinaryItemsNetOfTaxExpenseForThePeriodNotToBeAnnualized"))
                    if v is not None), None)
        pat = next((v for v in map(num, ("ProfitLossForPeriod", "ProfitLossForThePeriod",
                                         "ProfitLossAfterTaxAndExtraordinaryItems", "ProfitLossAfterTax"))
                    if v is not None), None)
        known[q] = {"eps": eps, "pat": pat, "rev": num("RevenueFromOperations"),
                    "at": row.get("broadcast_Date"), "cons": row["consolidated"]}
    return known


def sector_map() -> dict[str, str]:
    """{symbol: its most specific NSE sector index} from niftyindices.com's member lists."""
    import sector_trend

    found: dict[str, str] = {}
    for name in SECTOR_ORDER:
        try:
            for symbol, _ in sector_trend.members(name):
                found.setdefault(symbol, name)
        except Exception:  # one list missing: the others still count
            continue
    return found


def close_on(bars: list[tuple], day: date) -> float | None:
    before = [b[4] for b in bars if datetime.fromtimestamp(b[0], dd.IST).date() <= day]
    return before[-1] if before else None


def change(series: dict, key: str) -> float | None:
    """The last quarter's change of a holding (the latest two quarters filed)."""
    qs = sorted(q for q, v in series.items() if v.get(key) is not None)
    return round(series[qs[-1]][key] - series[qs[-2]][key], 2) if len(qs) >= 2 else None


def profit_growth(results: dict) -> tuple[float | None, str | None]:
    """(latest quarter vs the same quarter a year before, that quarter) on profit per share, else profit."""
    qs = sorted(results)
    for q in reversed(qs):
        year_ago = (date.fromisoformat(q) - timedelta(days=365)).isoformat()
        before = next((p for p in qs if abs((date.fromisoformat(p) - date.fromisoformat(year_ago)).days) <= 5), None)
        if not before:
            continue
        now, then = results[q], results[before]
        eps = (now.get("eps"), then.get("eps"))
        pat = (now.get("pat"), then.get("pat"))
        # A split or bonus changes the share count: profit per share and profit then disagree a lot; use profit.
        if None not in eps + pat and min(eps + pat) > 0 and not 0.67 <= (eps[0] / eps[1]) / (pat[0] / pat[1]) <= 1.5:
            eps = (None, None)
        for a, b in (eps, pat):
            if a is not None and b:
                return round((a - b) / abs(b), 3), q
    return None, None


def score(row: dict) -> dict:
    """The six checks, the warnings, the score and whether it's picked."""
    inst = None if row["FII chg"] is None or row["DII chg"] is None else row["FII chg"] + row["DII chg"]
    checks = {
        "inst_up": inst is not None and inst >= INST_MIN,
        "retail_down": row["Retail chg"] is not None and row["Retail chg"] < 0,
        "profit_up": row["Profit growth"] is not None and row["Profit growth"] >= PROFIT_GROWTH,
        "beats_sector": row["6m"] is not None and row["Sector 6m"] is not None and row["6m"] > row["Sector 6m"],
        "sector_up": row["Sector 6m"] is not None and row["Sector 6m"] > 0,
        "near_high": row["From high"] is not None and row["From high"] >= -NEAR_HIGH,
    }
    warnings = []
    if inst is not None and inst < -INST_MIN and (row["Retail chg"] or 0) > 0:
        warnings.append("institutions selling while retail buys")
    if row["Profit growth"] is not None and row["Profit growth"] < 0:
        warnings.append("profit falling")
    total = sum(checks.values())
    return {"checks": checks, "warnings": warnings, "score": total, "picked": total >= PICK_SCORE and not warnings}


def pct(v: float | None, digits: int = 0) -> str:
    return "—" if v is None else f"{100 * v:+.{digits}f}%"


def write_up(row: dict) -> str:
    """Why it was picked (or not), in plain words, from its own numbers."""
    c, parts = row["checks"], []
    if c["inst_up"]:
        parts.append(f"big investors added to it last quarter (FII {row['FII chg']:+.2f}, DII {row['DII chg']:+.2f} "
                     "points of the company)")
    if c["retail_down"]:
        parts.append(f"small investors cut their holding ({row['Retail chg']:+.2f} points)")
    if c["profit_up"]:
        parts.append(f"profit was {pct(row['Profit growth'])} on a year before in the {row['Profit quarter']} quarter")
    if c["beats_sector"]:
        parts.append(f"it rose {pct(row['6m'])} in 6 months, ahead of its sector ({row['Sector'] or 'its index'} "
                     f"{pct(row['Sector 6m'])})")
    elif c["sector_up"]:
        parts.append(f"its sector ({row['Sector']}) is up {pct(row['Sector 6m'])} in 6 months")
    if c["near_high"]:
        parts.append(f"the price is {abs(100 * row['From high']):.0f}% below its 52-week high")
    missing = [CHECKS[k][0].lower() for k, ok in c.items() if not ok]
    text = (row["Symbol"] + ": " + "; ".join(parts) + ".") if parts else f"{row['Symbol']}: none of the checks passed."
    if row["warnings"]:
        text += " Warning: " + " and ".join(row["warnings"]) + "."
    if missing and row["picked"]:
        text += " Not yet: " + ", ".join(missing) + "."
    return text


def scan(folder: Path, today: date | None = None, only: list[str] | None = None, note=print) -> list[dict]:
    today = today or datetime.now(dd.IST).date()
    base = folder / FOLDER
    base.mkdir(parents=True, exist_ok=True)

    def load(name: str, default):
        path = base / name
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default

    holdings, results, meta, history = load("holdings.json", {}), load("results.json", {}), load("meta.json", {}), load("history.json", {})
    steps = json.loads((Path(__file__).parent / "strike_steps.json").read_text(encoding="utf-8"))
    symbols = sorted(only or steps["ids"])
    if not meta.get("sectors") or meta.get("sectors_at", "") < (today - timedelta(days=30)).isoformat():
        found = sector_map()
        if found:
            meta["sectors"], meta["sectors_at"] = found, today.isoformat()
    sectors = meta.get("sectors", {})
    import sector_trend

    index_ids = {name: sid for sid, name in sector_trend.SECTORS}
    sector_bars = {}
    for name in {sectors.get(s) for s in symbols} - {None}:
        try:
            sector_bars[name] = dd.daily_candles(index_ids[name], days=200, instrument="INDEX", segment="IDX_I")
        except (dd.DhanError, KeyError):
            continue
    checked = meta.setdefault("checked", {})
    rows = []
    for symbol in symbols:
        due = checked.get(symbol, "") <= (today - timedelta(days=RECHECK_DAYS)).isoformat()
        if due:
            holdings[symbol] = read_holdings(symbol, holdings.get(symbol, {}))
            results[symbol] = read_results(symbol, results.get(symbol, {}))
            checked[symbol] = today.isoformat()
        try:
            bars = dd.daily_candles(int(steps["ids"][symbol]), days=380)
        except dd.DhanError as exc:
            note(f"{symbol}: no prices ({exc})")
            continue
        if not bars:
            continue
        time.sleep(0.25)
        last = bars[-1][4]
        six = close_on(bars, today - timedelta(days=182))
        year_high = max(b[2] for b in bars if datetime.fromtimestamp(b[0], dd.IST).date() >= today - timedelta(days=365))
        sector = sectors.get(symbol)
        sb = sector_bars.get(sector) or []
        s_last, s_six = (sb[-1][4], close_on(sb, today - timedelta(days=182))) if sb else (None, None)
        h = holdings.get(symbol, {})
        growth, quarter = profit_growth(results.get(symbol, {}))
        latest_q = max(h) if h else None
        row = {"Symbol": symbol, "Price": last, "6m": round(last / six - 1, 4) if six else None,
               "From high": round(last / year_high - 1, 4) if year_high else None, "Sector": sector,
               "Sector 6m": round(s_last / s_six - 1, 4) if s_last and s_six else None,
               "FII chg": change(h, "FII"), "DII chg": change(h, "DII"), "MF chg": change(h, "MF"),
               "Retail chg": change(h, "Retail"), "Promoter chg": change(h, "Promoter"),
               "FII": (h.get(latest_q) or {}).get("FII"), "DII": (h.get(latest_q) or {}).get("DII"),
               "Holdings quarter": latest_q, "Profit growth": growth,
               "Profit quarter": datetime.fromisoformat(quarter).strftime("%b %Y") if quarter else None}
        row |= score(row)
        row["Why"] = write_up(row)
        rows.append(row)
        entry = history.setdefault(symbol, {"days": []})
        entry["days"] = [d for d in entry["days"] if d[0] != today.isoformat()] + [[today.isoformat(), row["score"], row["picked"]]]
        if row["picked"] and not entry.get("first"):
            entry["first"] = [today.isoformat(), last]
    rows.sort(key=lambda r: (-r["picked"], -r["score"], -(r["6m"] or -9)))
    day = {"date": today.isoformat(), "rows": rows}
    (base / "days").mkdir(exist_ok=True)
    for name, data in ((f"days/{today.isoformat()}.json", day), ("latest.json", day), ("holdings.json", holdings),
                       ("results.json", results), ("meta.json", meta), ("history.json", history)):
        (base / name).write_text(json.dumps(data, indent=None, ensure_ascii=False), encoding="utf-8")
    note(f"{len(rows)} stocks scanned, {sum(r['picked'] for r in rows)} picked")
    return rows


if __name__ == "__main__":
    args = sys.argv[1:]
    scan(Path(args[0] if args else "data"), only=args[1:] or None)
