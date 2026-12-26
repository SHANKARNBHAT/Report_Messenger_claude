import csv, io, json, re, sys
from difflib import SequenceMatcher
sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import cash_vp
names = {}
r = cash_vp._get(cash_vp.LISTED)
for row in csv.DictReader(io.StringIO(r.text)):
    row = {k.strip(): v.strip() for k, v in row.items()}
    names[row["SYMBOL"]] = row["NAME OF COMPANY"]
lv = json.load(open("levels.json", encoding="utf-8"))["stocks"]
STOP = {"ltd", "limited", "india", "the", "and", "co", "of", "inds", "industries", "ind", "corp", "corporation",
        "company", "pvt", "private"}
def norm(s):
    s = re.sub(r"(?<=\b[a-z]) (?=[a-z]\b)", "", s.lower())  # "c p c l" -> "cpcl"
    return [w for w in re.split(r"[^a-z0-9]+", s.replace("&", " ")) if w and w not in STOP]
def score(short, full, sym):
    a, b = norm(short), norm(full)
    if not a or not b:
        return 0.0
    hits, j = 0, 0
    for w in a:
        for k in range(j, len(b)):
            if b[k].startswith(w) or (len(b[k]) >= 3 and w.startswith(b[k])):
                hits += 1; j = k + 1; break
    pre = hits / len(a)
    first = 1.0 if b[0].startswith(a[0]) or a[0].startswith(b[0]) else 0.0
    sq = SequenceMatcher(None, " ".join(a), " ".join(b)).ratio()
    initials = "".join(w[0] for w in b)
    acr = 1.0 if len(a) == 1 and len(a[0]) >= 3 and (a[0] == sym.lower() or a[0] == initials) else 0.0
    return max(0.5 * pre + 0.3 * first + 0.2 * sq, acr)
ALIAS = {"C P C L": "CHENNPETRO", "N S D L": "NSDL", "C D S L": "CDSL", "Cams Services": "CAMS",
         "I R C T C": "IRCTC", "I T D C": "ITDC", "A B B": "ABB",
         "Central Mine Pla": "CMPDI", "LTM": "LTM", "Hind. Unilever": "HINDUNILVR", "Hind.Aeronautics": "HAL",
         "Bharat Electron": "BEL", "Natl. Aluminium": "NATIONALUM", "Multi Comm. Exc.": "MCX",
         "Indian Energy Ex": "IEX", "Hawkins Cookers": "HAWKINCOOK", "Avenue Super.": "DMART",
         "Sun Pharma.Inds.": "SUNPHARMA", "GE Shipping Co": "GESHIP", "Guj Pipavav Port": "GPPL",
         "Glaxosmi. Pharma": "GLAXO", "P & G Hygiene": "PGHH", "P & G Health Ltd": "PGHL", "Kirl. Brothers": "KIRLOSBROS",
         "Volt.Transform.": "VOLTAMP", "Garden Reach Sh.": "GRSE", "Mazagon Dock": "MAZDOCK", "Coal India": "COALINDIA", "ICICI AMC": "ICICIAMC", "D B Corp": "DBCORP", "Goldiam Intl.": "GOLDIAM"}
out = []
for r in csv.DictReader(open("screener_low_debt.csv", encoding="utf-8")):
    cmp_ = float(r["cmp"])
    if r["company"] in ALIAS:
        sym, s = ALIAS[r["company"]], 1.0
    else:
        cands = sorted(((score(r["company"], n, sy), sy) for sy, n in names.items()), reverse=True)[:5]
        # among near-best names, the closest price
        def gap(sy):
            c = (lv.get(sy) or {}).get("close")
            return abs(c / cmp_ - 1) if c else 0.5
        top = [c for c in cands if c[0] >= cands[0][0] - 0.05]
        s, sym = min(top, key=lambda c: gap(c[1]))
    c = (lv.get(sym) or {}).get("close")
    g = abs(c / cmp_ - 1) * 100 if c else None
    ok = (s >= 0.75 and (g is None or g < 20)) or (s >= 0.6 and g is not None and g < 3)
    out.append({**r, "symbol": sym if ok else "", "guess": sym, "nse_name": names.get(sym, ""), "name_score": round(s, 2),
                "price_gap": None if g is None else round(g, 1), "in_levels": sym in lv})
with open("matched.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
print(sum(1 for o in out if o["symbol"]), "matched of", len(out))
for o in sorted(out, key=lambda o: o["name_score"]):
    if o["name_score"] < 0.9 or (o["price_gap"] or 0) > 8:
        print(f'{"OK " if o["symbol"] else "-- "}{o["company"]:<26} -> {o["guess"]:<12} {o["nse_name"][:36]:<36} s={o["name_score"]} gap={o["price_gap"]} lv={o["in_levels"]}')
