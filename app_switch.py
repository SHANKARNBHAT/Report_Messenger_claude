"""
The app's on / off switch (in the menu bar of report_app.py).

Off: the Auto trader and Pre open workflows are disabled on GitHub, so they make no runs and use no Actions
minutes (the 9:01 cron-job.org call to Pre open is refused), and the website shows an "App is off" page.
On: both are enabled again. The switch's state is the workflows' own state on GitHub, so there is nothing
else to keep in step.

The website and the switch are unlocked with the APP_PASSWORD secret (Streamlit -> Settings -> Secrets).
Turning the workflows on and off needs the GITHUB_TOKEN secret to have Actions: Read and write (as "Run now"
on the Auto trader page does).
"""

from __future__ import annotations

import hmac

import requests
import streamlit as st

from futures_simulator import github_headers

REPO = "SHANKARNBHAT/Report_Messenger_Claude"
WORKFLOWS = ("auto_trader.yml", "pre_open.yml")  # the Market reports pipeline keeps running
URL = f"https://api.github.com/repos/{REPO}/actions/workflows/{{}}"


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
    """While the app is off, everyone but an unlocked session sees only the "App is off" page."""
    if is_on() is False and not unlocked():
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
            st.write("**Turn off**: the Auto trader and Pre open stop running (no Actions minutes), and visitors "
                     "see an \"App is off\" page. Open positions stay as they are until you turn it on again.")
            if st.button("⏸️ Turn the app OFF", type="primary", width="stretch", key="app-off"):
                error = turn(False)
                st.error(error) if error else st.rerun()
        else:
            st.write("**Turn on**: the Auto trader and the 9:01 Pre open run start again, and the website opens "
                     "for everyone.")
            if st.button("▶️ Turn the app ON", type="primary", width="stretch", key="app-on"):
                error = turn(True)
                st.error(error) if error else st.rerun()
        if st.button("Lock this browser", width="stretch", key="app-lock"):
            st.session_state["app_unlocked"] = False
            st.rerun()
