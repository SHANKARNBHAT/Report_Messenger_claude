"""
The volume profile and CPR rules the Pre open page's VP RULES / CPR tabs apply and the AI prediction follows, without
Streamlit: the page and the morning prediction run (predictions.py) share them.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pandas as pd

import cpr
import dhan_data

VP_NAMES = {"POC": "POC", "VAH": "VAH", "VAL": "VAL", "LV top": "High", "LV bottom": "Low"}


def nearest_level(row: dict, period: str, price: float, up: bool) -> tuple[str, float] | None:
    """(name, value) of the `period`'s nearest POC / VAH / VAL above `price` (below it if not `up`); past
    all three the period's high (low), the end of its low volume zone; ("above high" / "below low", nan) past
    that too; None without levels for the period."""
    if row.get(f"{period} POC") is None or pd.isna(row.get(f"{period} POC")):
        return None

    def past(lv):
        value = row.get(f"{period} {lv}")
        return value is not None and not pd.isna(value) and (value > price if up else value < price)
    found = ([(row[f"{period} {lv}"], VP_NAMES[lv]) for lv in ("POC", "VAH", "VAL") if past(lv)]
             or [(row[f"{period} {lv}"], VP_NAMES[lv]) for lv in (("LV top",) if up else ("LV bottom",)) if past(lv)])
    if not found:
        return ("above high" if up else "below low"), float("nan")
    value, name = min(found) if up else max(found)
    return name, value


TARGET_PERIODS = {"Weekly": "Weekly", "Monthly": "Monthly", "3M": "Quarterly", "1Y": "Yearly"}


# The rule book the VP RULES tab applies and its AI prediction follows (Steidlmayer's Market Profile, James
# Dalton's Mind Over Markets / Markets in Profile, Frank Ochoa's "Money Zone" in Secrets of a Pivot Boss).
VP_RULES = """You are a volume profile analyst for an Indian F&O stock trader (NSE). You get one row per stock:
its open today, the last price (Now, when the market is open), and for each volume profile period (Weekly = last
finished week, Monthly = last finished month, Quarterly and Yearly = rolling 3 months and 1 year) its POC, VAH,
VAL, High and Low, where the open and the last price sit against the value area (VA = VAL to VAH), and the
rule each period gives. Predict today's likely move for the best setups using ONLY these rules:

1. Value: the POC is the fairest price; the value area holds about 70% of the period's volume. The POC zone
   (POC zone bottom to top: the high volume node around the POC) is where price tends to react: coming down it
   often turns at the zone's top, coming up at its bottom, before reaching the POC itself; price through the
   whole zone means the POC failed. Use the zone's near edge as the target / entry, its far edge for the
   invalidation.
2. Open inside value -> balance: expect a range between VAL and VAH; fade the edges, POC is the magnet.
3. Open outside value and price stays outside (acceptance) -> new value is being built: trend in that
   direction; the next target is the period's High (above) / Low (below), then beyond.
4. Open outside value and price comes back inside (rejection) -> expect a move back through value toward the
   far edge (above VAH back in -> toward POC, then VAL; below VAL back in -> toward POC, then VAH).
5. 80% rule (Dalton): opened outside value and two 30-minute candles closed back inside -> high odds of
   crossing the whole value area to the other edge.
6. Beyond the High / Low (low volume): little trade there before, so price tends to move fast until it
   finds volume again.
7. Agreement: a setup is stronger when the periods agree (e.g. Weekly and Monthly both accepted above value);
   conflicting periods mean caution. Longer periods (Quarterly, Yearly) are bigger, slower levels.

Write, readable on a phone:
- **Best setups** (up to 6): Stock - Bullish / Bearish / Range - ⏱ timeframe - which rule and period(s) - target
  level - invalidation level (where the idea is wrong, e.g. back inside value or the far side of POC).
  ⏱ timeframe: how long the call holds, from the longest period that backs it: an 80% rule or open-only read
  with nothing longer agreeing: "Intraday (today)"; Weekly: "Today to this week"; Monthly: "A few days to 2 weeks";
  Quarterly / 6M: "2 to 6 weeks"; Yearly: "1 to 3 months". The target is that period's level.
- **Avoid**: stocks whose periods conflict, one line.
Use only the numbers in the table, no news. Under 250 words. End with one line: rules-based, not advice."""


def half_hours(bars: list, now: datetime) -> list[float]:
    """The closes of today's finished 30-minute candles (from 9:15) out of 15-minute bars."""
    out = {}
    for t, o, h, l, c in bars:
        start = datetime.fromtimestamp(t, dhan_data.IST)
        k = (start.hour * 60 + start.minute - 9 * 60 - 15) // 30
        end = start.replace(hour=9, minute=15, second=0) + timedelta(minutes=30 * (k + 1))
        if end <= now:
            out[k] = c
    return [out[k] for k in sorted(out)]


def vp_rule(row: dict, period: str, op: float, now: float | None, closes30: list[float]) -> dict | None:
    """What the volume profile rules (VP_RULES) say for one stock and period: {"Read", "Bias", "Target", ...}."""
    poc, vah, val = (row.get(f"{period} {lv}") for lv in ("POC", "VAH", "VAL"))
    if any(v is None or pd.isna(v) for v in (poc, vah, val)):
        return None
    side = lambda p: "above" if p > vah else "below" if p < val else "inside"
    opened, price = side(op), now if now is not None and not pd.isna(now) else op
    where = side(price)
    out = {"Open vs VA": opened, "Now vs VA": where if now is not None else "", "80% rule": ""}
    rejected = False
    # read: the long wording (for the AI), short: the table's
    if opened == "inside":
        if where == "inside":
            read, short, bias = "Opened inside value: range", "Inside VA: range", "Range"
        else:
            read, short = f"Opened inside value, broke {where} it", f"Broke {where} VA"
            bias = "Bullish" if where == "above" else "Bearish"
    elif where == opened:
        read, short = f"Opened {opened} value, holding (acceptance)", f"{opened.capitalize()} VA, holding"
        bias = "Bullish" if opened == "above" else "Bearish"
    elif where == "inside":
        rejected = True
        two = any(val <= a <= vah and val <= b <= vah for a, b in zip(closes30, closes30[1:]))
        out["80% rule"] = "✅" if two else ""
        read = f"Opened {opened} value, back inside (rejection)" + (" · 80% rule: two 30m closes inside" if two else "")
        short = f"Back in from {opened}" + (" · 80%" if two else "")
        bias = "Bearish" if opened == "above" else "Bullish"
    else:  # went right through value to the other side
        read, short = f"Opened {opened} value, now {where} it", f"{opened.capitalize()} → {where} VA"
        bias = "Bullish" if where == "above" else "Bearish"
    up = bias == "Bullish" if bias != "Range" else None
    if up is None:
        target = f"{val:.0f}–{vah:.0f}"
    elif rejected:
        target = f"{'VAL' if opened == 'above' else 'VAH'} {val if opened == 'above' else vah:.0f}"
    else:
        got = nearest_level(row, period, price, up)
        target = "" if not got else got[0] if pd.isna(got[1]) else f"{got[0]} {got[1]:.0f}"
    return out | {"Read": read, "Short": short, "Bias": bias, "Target": target}


BIAS_MARK = {"Bullish": "🟢", "Bearish": "🔴", "Range": "⚪"}


CPR_RULES = """

CPR rules (Frank Ochoa, Secrets of a Pivot Boss), per period: the Central Pivot Range from the previous period's
high, low and close (Pivot, TC, BC; Top / Bottom: the higher / lower of TC and BC):
8. Price above the CPR is bullish, below it bearish; the CPR then acts as support (resistance). Inside it:
   undecided.
9. A Narrow CPR (narrow for this stock and period) points to a trending period, a Wide one to a range.
10. Relationship to the last period's CPR: Higher value / Overlapping higher = bullish bias; Lower value /
    Overlapping lower = bearish; Inside = a breakout is coming; Outside / Unchanged = sideways.
11. A virgin CPR (never traded through in its period) is a magnet: price often comes back to it.
12. Strongest when the CPR and the volume profile agree, e.g. above value AND above a narrow, higher CPR; a CPR
    level close to a POC / VAH / VAL makes a strong zone."""


def rules_prompt() -> str:
    """The rule book: the volume profile rules with the CPR rules before the output instructions."""
    return VP_RULES.replace("\n\nWrite, readable on a phone:", CPR_RULES + "\n\nWrite, readable on a phone:")


# The periods of the VP RULES table's View and Agree (6M too; the per-period detail and the AI: TARGET_PERIODS).
VIEW_PERIODS = {"Weekly": "Weekly", "Monthly": "Monthly", "3M": "3M", "6M": "6M", "1Y": "Yearly"}


def view(biases: dict[str, list[str]], score: int) -> str:
    """One sentence: on which periods the stock is bullish, bearish and in a range, the side with more first,
    e.g. "🔴 Bearish on Weekly, Monthly · ⚪ Range on 3M, 6M, Yearly"."""
    if not biases:
        return ""
    order = ["Bullish", "Bearish"] if score >= 0 else ["Bearish", "Bullish"]
    parts = []
    for bias in order + ["Range"]:
        periods = biases.get(bias)
        if periods:
            on = "all periods" if len(periods) == len(VIEW_PERIODS) else ", ".join(periods)
            parts.append(f"{BIAS_MARK[bias]} {bias} on {on}")
    return " · ".join(parts)


def rule_rows(rows: list[dict], profile: dict, cprs: dict, closes30: dict, today: bool) -> tuple[list, list]:
    """(the VP RULES table's rows, the AI's rows) of the Pre open rows (Stock, Open, Gap %, and _now: the last
    price, read when `today`): each period's volume profile rule (vp_rule) and CPR, and Agree."""
    out, ai_rows = [], []
    for r in rows:
        stock, op = r["Stock"], r["Open"]
        cur = r.get("_now") if today else None
        if cur is not None and pd.isna(cur):
            cur = None
        levels = profile.get(stock) or {}
        row = {"Stock": stock, "Open": op}
        if today:
            row["Now"] = cur
        row["Gap %"] = r["Gap %"]
        ai = dict(row)
        for period, label in TARGET_PERIODS.items():
            got = vp_rule(levels, period, op, cur, closes30.get(stock, []))
            if not got:
                row[label] = ""
                continue
            row[label] = f"{BIAS_MARK[got['Bias']]} {got['Short']}" + (f" → {got['Target']}" if got["Target"] else "")
            ai |= {f"{label} {lv}": levels.get(f"{period} {k}") for lv, k in
                   (("POC", "POC"), ("VAH", "VAH"), ("VAL", "VAL"), ("High", "LV top"), ("Low", "LV bottom"),
                    ("POC zone bottom", "POC bottom"), ("POC zone top", "POC top"))}
            ai |= {f"{label} open vs VA": got["Open vs VA"], f"{label} now vs VA": got["Now vs VA"],
                   f"{label} 80% rule": got["80% rule"], f"{label} rule": got["Read"], f"{label} target": got["Target"]}
        for period, label in TARGET_PERIODS.items():
            c = (cprs.get(stock) or {}).get(period)
            if c:
                price = cur if cur is not None else op
                ai |= {f"{label} CPR top": round(c["Top"], 2), f"{label} CPR pivot": round(c["Pivot"], 2),
                       f"{label} CPR bottom": round(c["Bottom"], 2), f"{label} CPR width": c["Size"] or "",
                       f"{label} open vs CPR": cpr.where(op, c), f"{label} now vs CPR": cpr.where(price, c) if today else "",
                       f"{label} CPR relation": c["Relation"],
                       f"{label} virgin CPR": round(c["Virgin"], 2) if c["Virgin"] else ""}
        biases = {}
        for period, label in VIEW_PERIODS.items():
            got = vp_rule(levels, period, op, cur, closes30.get(stock, []))
            if got:
                biases.setdefault(got["Bias"], []).append(label)
        score = len(biases.get("Bullish", [])) - len(biases.get("Bearish", []))
        row = {"Stock": stock, "View": view(biases, score)} | row
        row["Agree"] = score
        # Each period's bias, for the tab's period filters (they recount Agree over the ticked periods).
        row["_biases"] = {label: bias for bias, labels in biases.items() for label in labels}
        ai["Agree"] = score
        out.append(row)
        ai_rows.append(ai)
    return out, ai_rows
