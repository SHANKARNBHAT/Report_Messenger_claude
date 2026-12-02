"""
The app's on / off switch (in the menu bar of report_app.py).

Off: the Auto trader and Pre open workflows are disabled on GitHub, so they make no runs and use no Actions
minutes (the 9:01 cron-job.org call to Pre open is refused). The website stays open (GATE_WEBSITE: an "App is
off" page for visitors, for when the app is shared). On: both are enabled again, and what was missed is
caught up (catch_up). The switch's state is the workflows' own state on GitHub, so cron-job.org can also turn
it on (8:50) and off (16:00) on weekdays by calling the same enable / disable.

The website and the switch are unlocked with the APP_PASSWORD secret (Streamlit -> Settings -> Secrets).
Turning the workflows on and off needs the GITHUB_TOKEN secret to have Actions: Read and write (as "Run now"
on the Auto trader page does).
"""

from __future__ import annotations

import hmac
from datetime import datetime, time

import requests
import streamlit as st

from futures_simulator import IST, data_file, github_headers

REPO = "SHANKARNBHAT/Report_Messenger_Claude"
WORKFLOWS = ("auto_trader.yml", "pre_open.yml")  # the Market reports pipeline keeps running
URL = f"https://api.github.com/repos/{REPO}/actions/workflows/{{}}"
GATE_WEBSITE = False  # True: while off, visitors see only the "App is off" page (not shared now: open)


@st.cache_data(ttl=60, show_spinner=False)
def is_on() -> bool | None:
    """True when the Auto trader workflow is enabled, False when disabled; None if GitHub can't be read."""
    try:
        reply = requests.get(URL.format(WORKFLOWS[0]), headers=github_headers(raw=False), timeout=10)
        reply.raise_for_status()
        return reply.json().get("state") == "active"
    except (requests.RequestException, ValueError):
        return None


def turn(on: bool) -> str | None:
    """Enables (disables) the workflows; an error message, or None when done."""
    for workflow in WORKFLOWS:
        try:
            reply = requests.put(URL.format(workflow) + ("/enable" if on else "/disable"),
                                 headers=github_headers(raw=False), timeout=15)
        except requests.RequestException as exc:
            return f"Could not reach GitHub: {exc}"
        if reply.status_code != 204:
            message = reply.json().get("message", reply.text) if reply.text else reply.reason
            if reply.status_code in (401, 403, 404):
                message += " The GITHUB_TOKEN secret needs Actions: Read and write."
            return f"{workflow}: GitHub answered {reply.status_code}: {message}"
    is_on.clear()
    return None


def start(workflow: str, inputs: dict | None = None) -> bool:
    """Starts a run of `workflow` now (workflow_dispatch)."""
    try:
        reply = requests.post(URL.format(workflow) + "/dispatches", json={"ref": "main", "inputs": inputs or {}},
                              headers=github_headers(raw=False), timeout=15)
        return reply.status_code == 204
    except requests.RequestException:
        return False


def catch_up() -> list[str]:
    """Right after turning on, what was missed while off: in market hours an Auto trader run now (positions,
    stops, signals); on a trading day with no Pre open result saved yet, the Pre open run (today's open
    prices). Returns what was started."""
    now = datetime.now(IST)
    started = []
    if now.weekday() >= 5:
        return started
    if time(9, 15) <= now.time() <= time(15, 35) and start(WORKFLOWS[0], {"action": "run", "position": ""}):
        started.append("an Auto trader run")
    if time(8, 30) <= now.time() <= time(15, 30):
        try:
            missing = data_file(f"pre-open/{now.date().isoformat()}.json").status_code == 404
        except requests.RequestException:
            missing = False
        if missing and start(WORKFLOWS[1]):
            started.append("today's Pre open run")
    return started


def password() -> str:
    try:
        return str(st.secrets.get("APP_PASSWORD", "")).strip() if st.secrets.load_if_toml_exists() else ""
    except Exception:
        return ""


def unlocked() -> bool:
    return bool(st.session_state.get("app_unlocked"))


def unlock_form(key: str) -> None:
    """The password box; a right password unlocks this browser session."""
    secret = password()
    if not secret:
        st.caption("Set APP_PASSWORD in the app's secrets (Streamlit → your app → Settings → Secrets) to use this.")
        return
    typed = st.text_input("Password", type="password", key=f"app-password-{key}")
    if typed:
        if hmac.compare_digest(typed, secret):
            st.session_state["app_unlocked"] = True
            st.rerun()
        else:
            st.error("Wrong password.")


def gate() -> None:
    """While the app is off (and GATE_WEBSITE), everyone but an unlocked session sees only the "App is off" page."""
    if GATE_WEBSITE and is_on() is False and not unlocked():
        st.title("⏸️ App is off")
        st.write("The app is switched off for now. Please check back later.")
        with st.expander("Owner"):
            unlock_form("gate")
        st.stop()


def control() -> None:
    """The switch: a small button in the menu bar opening the on / off controls."""
    on = is_on()
    label = {True: "🟢 App ON", False: "🔴 App OFF", None: "⚪ App"}[on]
    with st.popover(label, width="stretch"):
        if on is None:
            st.caption("Could not read the workflows' state from GitHub.")
        if not unlocked():
            unlock_form("menu")
            return
        if on is not False:
            st.write("**Turn off**: the Auto trader and Pre open stop running (no Actions minutes); the pages "
                     "still open. Open positions stay as they are until you turn it on again.")
            if st.button("⏸️ Turn the app OFF", type="primary", width="stretch", key="app-off"):
                error = turn(False)
                st.error(error) if error else st.rerun()
        else:
            st.write("**Turn on**: the Auto trader and the 9:01 Pre open run start again; in market hours an "
                     "Auto trader run starts at once, and today's Pre open run if it was missed.")
            if st.button("▶️ Turn the app ON", type="primary", width="stretch", key="app-on"):
                error = turn(True)
                if error:
                    st.error(error)
                else:
                    started = catch_up()
                    st.toast("App ON" + (f": started {' and '.join(started)} (about a minute; Pre open about 5)."
                                         if started else "."))
                    st.rerun()
        if st.button("Lock this browser", width="stretch", key="app-lock"):
            st.session_state["app_unlocked"] = False
            st.rerun()
