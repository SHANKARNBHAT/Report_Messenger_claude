"""
The daily AI prediction, saved to be checked later.

Twice every trading day. At 9:20 (`python predictions.py data early`): from the opening rules only (open vs
value and vs CPR, CPR width and relation), saved to pre-open/predictions-early/. At 10:20 (after the 9:45 and 10:15 half-hour candles, so acceptance / rejection and Dalton's 80%
rule can be read), the Pre open workflow runs `python predictions.py data`: it applies the volume profile and CPR
rules (vp_rules.py) to the morning's Pre open stocks, asks Claude for the best setups by those rules, and saves
pre-open/predictions/<date>.json on the auto-trader-data branch:
    date, at (the prices' time), model, usage (tokens), cost_usd, summary (the brief), setups (stock, direction,
    periods, rule, target, invalidation, price), avoid, rules (the VP RULES table as it was then).
The Pre open page's PREDICTIONS tab lists them and scores each setup on the candles that came after (score):
did price reach the target before the invalidation level, within FOLLOW_DAYS trading days.

Needs the ANTHROPIC_API_KEY secret (GitHub: Settings -> Secrets and variables -> Actions).
"""

from __future__ import annotations

import gzip
import json
import os
import sys
import time
from datetime import date, datetime
from datetime import time as dtime

import cpr
import dhan_data

FOLDER = "pre-open/predictions"
EARLY_FOLDER = "pre-open/predictions-early"
EARLY_AT = dtime(9, 20)
EARLY_NOTE = (" EARLY prediction: only the first minutes have traded and no 30-minute candle has closed, so acceptance,"
              " rejection and the 80% rule can't be judged yet: predict from the opening rules (where it opened vs"
              " each value area and CPR, CPR width and relation, virgin CPRs) and the price now.")
MODEL = "claude-haiku-5-5"
PRICES = {"claude-haiku-5-5": (0.10, 0.50)}  # $ per million tokens in / out (Anthropic's price list, Dec 2026)
PREDICT_AT, LATEST = dtime(10, 20), dtime(15, 0)
FOLLOW_DAYS = 5  # a setup is followed this many trading days (the day itself included)

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "setups": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "stock": {"type": "string"},
                "direction": {"type": "string", "enum": ["Bullish", "Bearish", "Range"]},
                "periods": {"type": "string"},
                "rule": {"type": "string"},
                "target": {"type": "number"},
                "invalidation": {"type": "number"},
            },
            "required": ["stock", "direction", "periods", "rule", "target", "invalidation"],
            "additionalProperties": False}},
        "avoid": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "setups", "avoid"],
    "additionalProperties": False,
}
FORMAT = """

Answer in JSON: `summary` is the brief described above (markdown); `setups` lists each best setup with `stock`
(its symbol exactly as in the table), `direction`, `periods`, `rule` (short), `target` and `invalidation` (prices;
for Range: target = the top of the range, invalidation = its bottom); `avoid` lists symbols to avoid."""


def cost(model: str, tokens_in: int, tokens_out: int) -> float:
    price_in, price_out = PRICES.get(model, (0.0, 0.0))
    return (tokens_in * price_in + tokens_out * price_out) / 1e6


def ask(table_csv: str, note: str) -> dict:
    """The prediction from Claude: {"summary", "setups", "avoid", "usage", "cost_usd"}."""
    import anthropic

    from vp_rules import rules_prompt

    reply = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"].strip()).messages.create(
        # Haiku 5.5 thinks first and the thinking counts within max_tokens: 4000 could run out before the JSON
        # (summary + up to 40 stocks' setups) was written, and nothing was saved.
        model=MODEL, max_tokens=16000, system=rules_prompt() + FORMAT,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": f"{note}\n\nTable (CSV):\n{table_csv}"}])
    if reply.stop_reason in ("refusal", "max_tokens"):
        raise RuntimeError(f"Claude stopped: {reply.stop_reason}")
    data = json.loads(next(b.text for b in reply.content if b.type == "text"))
    used = {"input": reply.usage.input_tokens, "output": reply.usage.output_tokens}
    return data | {"usage": used, "cost_usd": round(cost(MODEL, used["input"], used["output"]), 6)}


def quotes(ids: dict[str, int]) -> dict[str, float]:
    data = dhan_data.post("/marketfeed/quote", {"NSE_EQ": list(ids.values())})
    q = (data.get("data") or {}).get("NSE_EQ") or {}
    return {s: float(q[str(i)]["last_price"]) for s, i in ids.items() if (q.get(str(i)) or {}).get("last_price")}


def make(data_dir: str, early: bool = False) -> int:
    import candle_store as cs
    import pre_open as po
    from vp_rules import half_hours, rule_rows

    day = po.today()
    path = os.path.join(data_dir, EARLY_FOLDER if early else FOLDER, f"{day}.json")
    at_time = EARLY_AT if early else PREDICT_AT
    if po.now().weekday() >= 5 or os.path.exists(path):
        print("Weekend, or today's prediction is saved already: nothing to do.")
        return 0
    morning = os.path.join(data_dir, po.FOLDER, f"{day}.json")
    if not os.path.exists(morning):
        print(f"No Pre open result for {day} (a holiday?): no prediction.")
        return 0
    if po.now().time() < at_time:
        po.wait_until(at_time)
    if po.now().time() > LATEST:
        print(f"After {LATEST:%H:%M}: too late in the day to predict.")
        return 0
    result = json.load(open(morning, encoding="utf-8"))
    ids = po.stock_ids()
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "volume_profile_levels.json"), encoding="utf-8") as f:
        profile = {r["Symbol"]: r for r in json.load(f)["stocks"]}

    # Each stock's CPRs from the morning's saved daily candles (fetched here if that file is missing).
    candles = os.path.join(data_dir, cs.file_name(day))
    stored = json.loads(gzip.open(candles).read())["kinds"] if os.path.exists(candles) else {}
    cprs = {}
    for s, sid in ids.items():
        daily = (stored.get("D") or {}).get(s) or cs.past(sid, "D", day)
        cprs[s] = cpr.read([b for b in daily if cs.ist_date(b[0]) < day], date.fromisoformat(day))

    now = po.now()
    if early:
        closes30 = {}
    else:
        bars = cs.recent(list(ids.items()), day)
        closes30 = {s: half_hours([b for b in v if cs.ist_date(b[0]) == day], now) for s, v in bars.items()}
    prices = quotes(ids)
    rows = [r | {"_now": prices.get(r["Stock"])} for r in result["rows"] if r["Stock"] in ids]
    table, ai_rows = rule_rows(rows, profile, cprs, closes30, True)
    ai_rows.sort(key=lambda r: -abs(r["Agree"]))
    import csv
    import io
    out = io.StringIO()
    keys = list(dict.fromkeys(k for r in ai_rows for k in r))
    w = csv.DictWriter(out, keys)
    w.writeheader()
    for r in ai_rows[:40]:
        w.writerow({k: (f"{v:.2f}" if isinstance(v, float) else v) for k, v in r.items()})
    at = now.strftime("%H:%M")
    started = time.time()
    try:
        got = ask(out.getvalue(), f"Pre open VP RULES ({day}, prices at {at} IST, market open)." + (EARLY_NOTE if early else ""))
    except Exception as e:
        # Kept beside the predictions (errors/<day>.json), so the PREDICTIONS tab can say why there is none: the
        # workflow step goes on after a failure and shows green either way.
        failed = os.path.join(os.path.dirname(path), "errors", f"{day}.json")
        os.makedirs(os.path.dirname(failed), exist_ok=True)
        with open(failed, "w", encoding="utf-8") as f:
            json.dump({"date": day, "at": at, "model": MODEL, "error": f"{type(e).__name__}: {e}"[:1000]}, f)
        print(f"Prediction failed ({e}); saved {failed}")
        raise
    for s in got["setups"]:
        s["price"] = prices.get(s["stock"])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"date": day, "at": at, "model": MODEL, **got, "rules": table}, f, ensure_ascii=False)
    print(f"Saved {path}: {len(got['setups'])} setups, {got['usage']} tokens, ${got['cost_usd']:.4f} "
          f"({time.time() - started:.0f}s)")
    return 0


# --- Checking a prediction ----------------------------------------------------------------------------------
def score(setup: dict, day: str, at: str, bars: list) -> dict:
    """How a setup did on the 15-minute bars (start, open, high, low, close) after `at` on `day`, over FOLLOW_DAYS
    trading days: {"Result", "When", "Best %"}. Bullish / Bearish: the target reached before the invalidation
    level (both within one candle: unclear); Range: neither edge broken by the day's close."""
    start = datetime.fromisoformat(f"{day}T{at}").replace(tzinfo=dhan_data.IST).timestamp()
    after = [b for b in bars if b[0] >= start]
    days = sorted({datetime.fromtimestamp(b[0], dhan_data.IST).date() for b in after})[:FOLLOW_DAYS]
    after = [b for b in after if datetime.fromtimestamp(b[0], dhan_data.IST).date() in days]
    price = setup.get("price") or (after[0][1] if after else None)
    target, stop, way = setup["target"], setup["invalidation"], setup["direction"]
    if not after or not price:
        return {"Result": "⏳ Not yet", "When": "", "Best %": None}
    when = lambda b: (f"Day {days.index(datetime.fromtimestamp(b[0], dhan_data.IST).date()) + 1} "
                      f"{datetime.fromtimestamp(b[0], dhan_data.IST):%H:%M}")
    if way == "Range":
        lo, hi = min(target, stop), max(target, stop)
        first = [b for b in after if datetime.fromtimestamp(b[0], dhan_data.IST).date() == days[0]]
        for b in first:
            if b[2] > hi or b[3] < lo:
                return {"Result": "❌ Broke out", "When": when(b), "Best %": None}
        done = datetime.fromtimestamp(first[-1][0], dhan_data.IST).time() >= dtime(15, 15) or len(days) > 1
        return {"Result": "✅ Held the range" if done else "⏳ Holding so far", "When": "Day 1", "Best %": None}
    up = way == "Bullish"
    best = None
    for b in after:
        move = ((b[2] if up else b[3]) / price - 1) * 100 * (1 if up else -1)
        best = move if best is None else max(best, move)
        hit = b[2] >= target if up else b[3] <= target
        stopped = b[3] <= stop if up else b[2] >= stop
        if hit and stopped:
            return {"Result": "❔ Both in one candle", "When": when(b), "Best %": round(best, 2)}
        if hit:
            return {"Result": "✅ Target", "When": when(b), "Best %": round(best, 2)}
        if stopped:
            return {"Result": "❌ Invalidated", "When": when(b), "Best %": round(best, 2)}
    left = len(days) < FOLLOW_DAYS or datetime.fromtimestamp(after[-1][0], dhan_data.IST).time() < dtime(15, 15)
    return {"Result": "⏳ Open" if left else "➖ Neither", "When": "", "Best %": round(best, 2) if best is not None else None}


if __name__ == "__main__":
    sys.exit(make(sys.argv[1] if len(sys.argv) > 1 else "data", early="early" in sys.argv[2:]))
