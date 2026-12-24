"""Small helpers both pages use."""

from __future__ import annotations


def rs(v, sign: bool = False) -> str:
    """Rupees, no paise; None = "Unlimited" (a max loss / profit with no cap)."""
    if v is None:
        return "Unlimited"
    return ("+" if sign and v > 0 else "−" if v < 0 else "") + f"₹{abs(v):,.0f}"


def live_price(row: dict, kind: str, side: str) -> float | None:
    """What a trade would likely get now: the bid when selling, the ask when buying, else the last price."""
    k = kind.lower()
    bid, ask, ltp = row.get(f"{k}_bid"), row.get(f"{k}_ask"), row.get(f"{k}_ltp")
    got = (bid if side == "SELL" else ask) if bid and ask else ltp
    return float(got) if got else None
