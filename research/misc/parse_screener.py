import json, re, sys, csv
rows = {}
pat = re.compile(r"^(\d+)\.\t(.+)$")
for line in open(sys.argv[1], encoding="utf-8"):
    try:
        rec = json.loads(line)
    except ValueError:
        continue
    if rec.get("type") != "user":
        continue
    content = rec.get("message", {}).get("content")
    texts = [content] if isinstance(content, str) else [c.get("text", "") for c in content or [] if isinstance(c, dict)]
    for t in texts:
        if "Debt / Eq" not in t:
            continue
        for l in t.splitlines():
            m = pat.match(l)
            if not m:
                continue
            f = l.split("\t")
            if len(f) < 20:
                continue
            rows[int(m.group(1))] = f
cols = ["no", "company", "cmp", "pe", "mcap", "prom", "prom_chg", "fii", "dii", "pat", "pat_prev", "ann", "rsi",
        "macd", "macd_sig", "macd_sig_prev", "macd_prev", "de", "roce", "intcov"]
with open("screener_low_debt.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(cols)
    for n in sorted(rows):
        f = rows[n]
        w.writerow([n, f[1].strip()] + [x.strip().replace(",", "").replace("%", "") for x in f[2:20]])
print(len(rows), "rows", min(rows), max(rows), [n for n in range(1, 321) if n not in rows][:20])
