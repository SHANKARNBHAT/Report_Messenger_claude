"""Results drift data: NSE quarterly result filings (date + EPS from XBRL) and Dhan daily prices, cached."""
import truststore; truststore.inject_into_ssl()
import json, pickle, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
import requests
sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import dhan_data as dd
D = Path(__file__).parent
H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
     "Referer": "https://www.nseindia.com/", "Accept": "*/*"}
steps = json.loads(Path(r"C:\Users\shank\Report_Messenger_claude\strike_steps.json").read_text(encoding="utf-8"))
syms = sorted(steps["ids"])
print(len(syms), "stocks", flush=True)
S = requests.Session(); S.headers.update(H)
def get(url, **kw):
    for a in range(4):
        try:
            r = S.get(url, timeout=40, **kw)
            if r.status_code == 200: return r
        except requests.RequestException: pass
        time.sleep(3 + 5 * a)
    return None
filings = json.loads((D / "filings.json").read_text()) if (D / "filings.json").exists() else {}
eps = json.loads((D / "eps.json").read_text()) if (D / "eps.json").exists() else {}
def num(tag, text):
    m = re.findall(rf"<[\w-]+:{tag}\b[^>]*contextRef=\"OneD\"[^>]*>\s*([-\d.]+)\s*<", text)
    return float(m[0]) if m else None
for i, sym in enumerate(syms):
    if sym not in filings:
        r = get("https://www.nseindia.com/api/corporates-financial-results", params={"index": "equities", "period": "Quarterly", "symbol": sym})
        filings[sym] = r.json() if r is not None else []
        (D / "filings.json").write_text(json.dumps(filings)); time.sleep(0.4)
    by_q = {}
    for f in filings[sym]:
        if f.get("cumulative") != "Non-cumulative" or not f.get("xbrl") or not f.get("broadCastDate"): continue
        q = f["toDate"]
        if datetime.strptime(q, "%d-%b-%Y").year < 2018: continue
        if q not in by_q or (f["consolidated"] == "Consolidated" and by_q[q]["consolidated"] != "Consolidated"):
            by_q[q] = f
    todo = [(q, f) for q, f in by_q.items() if f"{sym}|{q}" not in eps]
    def one(item):
        q, f = item
        r = get(f["xbrl"])
        e = p = None
        if r is not None:
            t = r.text
            e = num("BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations", t) or num("BasicEarningsLossPerShareFromContinuingOperations", t)
            p = num("ProfitLossForPeriod", t)
        return f"{sym}|{q}", {"sym": sym, "q": q, "at": f["broadCastDate"], "cons": f["consolidated"], "eps": e, "pat": p}
    with ThreadPoolExecutor(5) as pool:
        for key, val in pool.map(one, todo):
            eps[key] = val
    (D / "eps.json").write_text(json.dumps(eps))
    print(i + 1, sym, len(by_q), "quarters", flush=True)
# prices
prices = pickle.load(open(D / "prices.pkl", "rb")) if (D / "prices.pkl").exists() else {}
for sym in syms:
    if sym in prices: continue
    try:
        prices[sym] = dd.daily_candles(int(steps["ids"][sym]), days=2650)
    except Exception as e:
        print("price fail", sym, e); prices[sym] = []
    pickle.dump(prices, open(D / "prices.pkl", "wb")); time.sleep(0.3)
print("done", len(eps), "results,", sum(1 for v in prices.values() if v), "price series", flush=True)
