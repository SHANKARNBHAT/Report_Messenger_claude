"""
Background warm-up: after the Today page has drawn, the data the other pages read first is fetched into Streamlit's
caches on a background thread, so opening those pages next is quick. The caches are the server's, shared by every
visitor; the warm-up runs at most once every EVERY seconds per server, and each step that fails is skipped.
Pages themselves still run only when opened, and their tabs only when picked (lazy_tabs.py).
"""

from __future__ import annotations

import threading
import time
from datetime import datetime

EVERY = 300  # seconds
_lock = threading.Lock()
_last = 0.0
_state = {"running": False, "done": [], "failed": [], "at": None}


def status() -> dict:
    return dict(_state)


def start() -> bool:
    """Start the warm-up on a background thread unless one ran in the last EVERY seconds; True if started."""
    global _last
    with _lock:
        if _state["running"] or time.time() - _last < EVERY:
            return False
        _last = time.time()
        _state.update(running=True, done=[], failed=[], at=datetime.now().strftime("%H:%M:%S"))
    threading.Thread(target=_run, name="warmup", daemon=True).start()
    return True


def _step(name: str, job) -> None:
    try:
        job()
        _state["done"].append(name)
    except Exception as exc:  # noqa: BLE001 (a warm-up step never matters enough to fail on)
        _state["failed"].append(f"{name}: {exc}"[:120])


def _branch_folder(folder: str) -> None:
    import auto_trader_page as atp

    for path, sha in atp.listing(folder):
        atp.branch_file(path, sha)


def _run() -> None:
    try:
        import dhan_data

        today = datetime.now(dhan_data.IST).date().isoformat()
        # Auto Options Buying / selling, Auto trader, Strategy scorecard: the trade files and the account
        _step("trades", lambda: _branch_folder("trades"))
        _step("account", lambda: __import__("auto_trader_page").load_account())
        _step("manual trades", lambda: _branch_folder("manual"))
        # Pre open: today's saved pre-open result, GIFT NIFTY, India VIX, global quotes
        _step("pre-open", lambda: __import__("pre_open_page").latest())
        _step("GIFT NIFTY", lambda: __import__("global_cues").gift())
        _step("India VIX", lambda: __import__("global_cues").india_vix())
        _step("global quotes", lambda: __import__("global_cues").quotes())
        # 🔥 Delivery and the Screener.in pages: NSE's delivery of the last trading day
        _step("delivery", lambda: __import__("nse_daily").delivery(today))
        _step("signals", lambda: _branch_folder("signals"))
    finally:
        _state["running"] = False
