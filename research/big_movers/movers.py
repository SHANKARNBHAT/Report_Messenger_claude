"""Last year's big movers among F&O stocks (24 Dec 2025 -> 24 Dec 2026): what each had going for it.
Sector (its NSE sector index), FII / DII / MF / promoter / retail holdings (NSE shareholding filings, Dec 2025 vs
the latest), order and management announcements (NSE), profit growth and P/E (screener_stocks.csv)."""
import truststore; truststore.inject_into_ssl()
import csv, io, json, pickle, re, sys, time
from datetime import date, datetime
from pathlib import Path
import pandas as pd
import requests
sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import dhan_data as dd
import sector_trend

D = Path(__file__).parent
REPO = Path(r"C:\Users\shank\Report_Messenger_claude")
START, END = date(2025, 12, 24), date(2026, 12, 24)
N = 30
H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
     "Referer": "https://www.nseindia.com/", "Accept": "*/*"}
S = requests.Session(); S.headers.update(H)
cache = pickle.load(open(D / "cache.pkl", "rb")) if (D / "cache.pkl").exists() else {}
def keep(): pickle.dump(cache, open(D / "cache.pkl", "wb"))
def nse(url, **params):
    key = (url, tuple(sorted(params.items())))
    if key not in cache:
        for a in range(4):
            try:
                r = S.get(url, params=params or None, timeout=40)
                if r.status_code == 200:
                    cache[key] = r.json() if "/api/" in url else r.text; keep(); break
            except (requests.RequestException, ValueError):
                pass
            time.sleep(4 + 4 * a)
        time.sleep(0.5)
    return cache.get(key)

def close_on(bars, day):
    before = [b for b in bars if datetime.fromtimestamp(b[0], dd.IST).date() <= day]
    return before[-1][4] if before else None

# 1. one-year returns of the F&O stocks
steps = json.loads((REPO / "strike_steps.json").read_text(encoding="utf-8"))
if "px" not in cache:
    px = {}
    for sym, sid in steps["ids"].items():
        try:
            px[sym] = dd.daily_candles(int(sid), days=400)
        except dd.DhanError as e:
            print("no prices", sym, e)
        time.sleep(0.25)
    cache["px"] = px; keep()
rets = {}
for sym, bars in cache["px"].items():
    a, b = close_on(bars, START), close_on(bars, END)
    if a and b and datetime.fromtimestamp(bars[0][0], dd.IST).date() <= START:
        rets[sym] = b / a - 1
R = pd.Series(rets).sort_values()
print(f"{len(R)} F&O stocks with a full year: median {100*R.median():+.1f}%")

# 2. sectors: each stock's most specific NSE sector index, and that index's return
PRIORITY = ["PSU Bank", "Private Bank", "Bank", "Capital Markets", "Fin Services ex Bank", "IT", "Pharma", "Healthcare",
            "Auto", "EV & New Age Auto", "FMCG", "Consumer Durables", "Metal", "Oil & Gas", "Energy", "Realty", "Media",
            "Defence", "Tourism", "Transport & Logistics", "Housing", "Infra", "Manufacturing", "Commodities", "Services",
            "Consumption", "India Digital", "Financial Services", "CPSE", "PSE", "MNC", "Rural", "Mobility"]
if "members" not in cache:
    cache["members"] = {}
    for name in PRIORITY:
        try:
            cache["members"][name] = [s for s, _ in sector_trend.members(name)]
        except Exception as e:
            print("no members", name, e)
    keep()
sector_of = {}
for name in PRIORITY:
    for s in cache["members"].get(name, []):
        sector_of.setdefault(s, name)
ids = {n: i for i, n in sector_trend.SECTORS}
if "sector_px" not in cache:
    cache["sector_px"] = {n: dd.daily_candles(ids[n], days=400, instrument="INDEX", segment="IDX_I") for n in PRIORITY if n in ids}
    keep()
sector_ret = {n: (close_on(b, END) / close_on(b, START) - 1) for n, b in cache["sector_px"].items() if b and close_on(b, START)}
nifty = cache.setdefault("nifty", dd.daily_candles(13, days=400, instrument="INDEX", segment="IDX_I")); keep()
nifty_ret = close_on(nifty, END) / close_on(nifty, START) - 1
print(f"NIFTY 50 over the year: {100*nifty_ret:+.1f}%")

# 3. fundamentals snapshot
fund = pd.read_csv(REPO / "screener_stocks.csv").set_index("Symbol")

# 4. holdings and announcements for the top and bottom movers
def holdings(sym):
    master = nse("https://www.nseindia.com/api/corporate-share-holdings-master", index="equities", symbol=sym) or []
    out = {}
    for row in master:
        q = datetime.strptime(row["date"].title(), "%d-%b-%Y").date()
        if not row.get("xbrl"): continue
        out.setdefault(q, row["xbrl"])
    qs = sorted(out)
    start = max([q for q in qs if q <= START], default=None)
    last = qs[-1] if qs else None
    got = {}
    for tag, q in (("start", start), ("last", last)):
        if not q: continue
        x = nse(out[q]) or ""
        def pc(ctx):
            m = re.search(rf'ShareholdingAsAPercentageOfTotalNumberOfShares[^>]*contextRef="{ctx}"[^>]*>([^<]+)<', x)
            return 100 * float(m.group(1)) if m else None
        got[tag] = {"q": q, "FII": pc("InstitutionsForeign_ContextI"), "DII": pc("InstitutionsDomestic_ContextI"),
                    "MF": pc("MutualFundsOrUTI_ContextI"), "Promoter": pc("ShareholdingOfPromoterAndPromoterGroup_ContextI"),
                    "Retail": pc("ResidentIndividualShareholdersHoldingNominalShareCapitalUpToRsTwoLakh_ContextI")}
    return got

def announcements(sym):
    a = nse("https://www.nseindia.com/api/corporate-announcements", index="equities", symbol=sym,
            from_date=START.strftime("%d-%m-%Y"), to_date=END.strftime("%d-%m-%Y")) or []
    desc = [x.get("desc") or "" for x in a]
    return {"orders": sum("orders/contracts" in d.lower() for d in desc),
            "mgmt_changes": sum(any(k in d.lower() for k in ("change in management", "change in director", "cessation", "resignation")) for d in desc),
            "press": sum("press release" in d.lower() for d in desc),
            "acquisition": sum(any(k in d.lower() for k in ("acquisition", "amalgamation", "scheme of arrangement")) for d in desc),
            "fund_raise": sum(any(k in d.lower() for k in ("allotment", "qualified institutions", "qip", "preferential")) for d in desc)}

picked = list(R.index[-N:][::-1]) + list(R.index[:N])
rows = []
for i, sym in enumerate(picked):
    h = holdings(sym); a = announcements(sym)
    sec = sector_of.get(sym)
    f = fund.loc[sym] if sym in fund.index else None
    pat, prev = (f["PAT 12M cr"], f["PAT prev 12M cr"]) if f is not None else (None, None)
    def chg(k):
        s, l = (h.get("start") or {}).get(k), (h.get("last") or {}).get(k)
        return round(l - s, 2) if s is not None and l is not None else None
    rows.append({"group": "gainer" if i < N else "loser", "stock": sym, "1y %": round(100 * R[sym], 1), "sector": sec,
                 "sector 1y %": round(100 * sector_ret[sec], 1) if sec in sector_ret else None,
                 "beat sector by": round(100 * (R[sym] - sector_ret[sec]), 1) if sec in sector_ret else None,
                 "FII chg": chg("FII"), "DII chg": chg("DII"), "MF chg": chg("MF"), "Promoter chg": chg("Promoter"),
                 "Retail chg": chg("Retail"), "FII now": (h.get("last") or {}).get("FII"), "DII now": (h.get("last") or {}).get("DII"),
                 "holdings": f"{(h.get('start') or {}).get('q')} -> {(h.get('last') or {}).get('q')}",
                 "profit growth %": round(100 * (pat / prev - 1), 0) if pat and prev and prev > 0 else None,
                 "P/E": f["P/E"] if f is not None else None, **a})
    print(i + 1, sym, flush=True)
T = pd.DataFrame(rows)
T.to_csv(D / "movers.csv", index=False)
print("saved", len(T))
