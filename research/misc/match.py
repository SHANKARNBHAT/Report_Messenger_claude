import csv, io, json, re, sys
from difflib import SequenceMatcher
import requests
sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import cash_vp
names = {}
r = cash_vp._get(cash_vp.LISTED)
for row in csv.DictReader(io.StringIO(r.text)):
    row = {k.strip(): v.strip() for k, v in row.items()}
    names[row["SYMBOL"]] = row["NAME OF COMPANY"]
lv = json.load(open("levels.json", encoding="utf-8"))["stocks"]
STOP = {"ltd", "limited", "india", "the", "and", "&", "co", "of", "inds", "industries", "ind", "corp", "corporation", "company", "pvt"}
def norm(s):
    s = s.lower().replace("&", " and ")
    return [w for w in re.split(r"[^a-z0-9]+", s) if w and w not in STOP]
def score(short, full, sym):
    a, b = norm(short), norm(full)
    if not a or not b:
        return 0
    # each short word should be a prefix of a full word, in order
    hits, j = 0, 0
    for w in a:
        for k in range(j, len(b)):
            if b[k].startswith(w.rstrip(".")) or w.startswith(b[k]):
                hits += 1; j = k + 1; break
    pre = hits / len(a)
    sq = SequenceMatcher(None, " ".join(a), " ".join(b)).ratio()
    joined = "".join(a)
    symb = 1.0 if joined[:6] and sym.lower().startswith(joined[:5]) else 0
    return max(pre * 0.7 + sq * 0.3, sq, 0.6 * symb + 0.4 * sq)
out = []
for r in csv.DictReader(open("screener_low_debt.csv", encoding="utf-8")):
    cmp_ = float(r["cmp"])
    best = []
    for sym, row in lv.items():
        c = row.get("close")
        if not c:
            continue
        gap = abs(c / cmp_ - 1)
        if gap > 0.15:
            continue
        s = score(r["company"], names.get(sym, sym), sym)
        best.append((s - gap, s, gap, sym))
    best.sort(reverse=True)
    top = best[0] if best else (0, 0, 1, "")
    second = best[1][1] if len(best) > 1 else 0
    out.append({**r, "symbol": top[3], "nse_name": names.get(top[3], ""), "name_score": round(top[1], 2),
                "price_gap": round(top[2] * 100, 1), "runner_up": best[1][3] if len(best) > 1 else "", "runner_score": round(second, 2)})
with open("matched.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(out[0]))
    w.writeheader(); w.writerows(out)
weak = [o for o in out if o["name_score"] < 0.6]
print(len(out), "rows;", len(weak), "weak")
for o in sorted(out, key=lambda o: o["name_score"])[:45]:
    print(f'{o["company"]:<28} -> {o["symbol"]:<12} {o["nse_name"][:38]:<38} s={o["name_score"]} gap={o["price_gap"]}% | {o["runner_up"]} {o["runner_score"]}')
