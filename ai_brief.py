"""
AI Market Brief: a short Claude-written summary of a report table, under the table.

    from ai_brief import render_ai_brief
    render_ai_brief(df, report_name="Chartink scan", key="unique-key")

Setup (one time): Streamlit Cloud -> your app -> Settings -> Secrets, add
    ANTHROPIC_API_KEY = "sk-ant-..."
(a key from https://console.anthropic.com). Without it the expander says so and nothing else changes.
"""

from __future__ import annotations

import hashlib
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

MODEL = "claude-haiku-5-5"   # fast and cheap; "claude-sonnet-5-5" for deeper analysis
IST = ZoneInfo("Asia/Kolkata")
MAX_ROWS = 40                # keeps the prompt small (cost + speed)
AUTO_KEEP = 30 * 60          # seconds an `auto` brief is reused by every browser and refresh (prices move, so the
                             # table changes each minute in market hours: without this each refresh was a new call)

SYSTEM_PROMPT = """You are a concise market analyst for an Indian stock/F&O trader (NSE).
You get one report table from the trader's own screener app.
Write a short brief that reads well on a phone:

1. **Top setups** - the 3-5 strongest names from the table and why (cite the actual column values).
2. **Common theme** - sector, direction, or pattern shared by many rows, if any.
3. **Watch out** - weak signals, conflicting data, or anything that looks off.

Rules:
- Use only the data in the table. Do not invent prices, news or fundamentals.
- If a column's meaning is unclear, say so instead of guessing.
- Bullet points, under 200 words total. No disclaimers beyond one short line at the end.
"""


def api_key() -> str:
    try:
        return str(st.secrets.get("ANTHROPIC_API_KEY", "")).strip() if st.secrets.load_if_toml_exists() else ""
    except Exception:
        return ""


@st.cache_data(ttl=900, show_spinner=False)  # the same table and note within 15 min: no new API call
def _generate_brief(table_csv: str, report_name: str, note: str, system: str = SYSTEM_PROMPT) -> str:
    import anthropic

    user_msg = f"Report: {report_name}\n"
    if note:
        user_msg += f"Context from the trader: {note}\n"
    user_msg += f"\nTable (CSV):\n{table_csv}"
    # Haiku 5.5 always thinks first, and the thinking counts within max_tokens: low effort keeps it short (and
    # cheap), but a long rule book (VP RULES) can still think past 2000 and leave no brief at all; 16000 gives
    # it room (only the tokens used are billed).
    resp = anthropic.Anthropic(api_key=api_key()).messages.create(
        model=MODEL, max_tokens=16000, output_config={"effort": "low"}, system=system,
        messages=[{"role": "user", "content": user_msg}])
    text = "".join(block.text for block in resp.content if block.type == "text").strip()
    if not text:  # raised, not returned: an empty brief isn't cached, so Predict tries again
        raise RuntimeError(f"no answer from {MODEL} (stopped: {resp.stop_reason}); press the button to try again")
    if resp.stop_reason == "max_tokens":
        text += "\n\n_(cut short)_"
    return text


@st.cache_resource
def _shared() -> dict:
    """(key, report name) -> the latest `auto` brief, for every session: (hash, text, HH:MM, epoch seconds)."""
    return {}


def link_names(text: str, names, link) -> str:
    """`text` with each of `names` (whole words: BAJAJ-AUTO and M&M too) as a markdown link to `link(name)`."""
    names = sorted({str(n) for n in names if str(n).strip()}, key=len, reverse=True)  # the longest first
    if not names:
        return text
    pattern = re.compile(r"(?<![\w&\-\[])(" + "|".join(map(re.escape, names)) + r")(?![\w&\-\]])")
    return pattern.sub(lambda m: f"[{m.group(1)}]({link(m.group(1))})", text)


def render_ai_brief(df: pd.DataFrame, report_name: str = "Report", key: str | None = None, extra_note: str = "",
                    system: str | None = None, label: str = "🤖 AI brief", button: str = "Generate brief",
                    auto: bool = False, link=None) -> None:
    """A "Generate brief" button in an expander; the brief stays shown (until the table changes) across reruns,
    e.g. when a row is tapped for its chart. `system`: the instructions instead of SYSTEM_PROMPT (e.g. a rule book
    the brief predicts by). `auto`: written by itself once, as the page opens (the expander open), and then kept
    shown, whatever the table does, until the button asks for a new one (with the question typed, if any).
    `link`: symbol -> URL; the table's Stock names in the brief become links to it."""
    system = system or SYSTEM_PROMPT
    if df is None or df.empty:
        return
    key = key or hashlib.md5(report_name.encode()).hexdigest()[:8]
    with st.expander(label, expanded=auto):
        if not api_key():
            st.caption("Add ANTHROPIC_API_KEY to the app's secrets (Streamlit → your app → Settings → Secrets) "
                       "to use the AI brief.")
            return
        note = st.text_input("Anything to focus on? (optional)", value=extra_note, key=f"ai-note-{key}",
                             placeholder="e.g. only bullish setups near POC")
        table_csv = df.head(MAX_ROWS).to_csv(index=False, float_format="%.2f")
        state = f"ai-brief-{key}"
        current = hashlib.md5((table_csv + note + system).encode()).hexdigest()
        # Once a session, as the page opens (a failed try isn't repeated each rerun: Predict tries again); and not
        # even then while another browser or an earlier visit wrote one in the last AUTO_KEEP seconds.
        first = auto and not st.session_state.get(f"{state}-tried")
        st.session_state[f"{state}-tried"] = True
        shared_key = (key, report_name)
        if first and (kept := _shared().get(shared_key)) and time.time() - kept[3] < AUTO_KEEP:
            st.session_state[state] = kept[:3]
            first = False
        if st.button(button, key=f"ai-btn-{key}", width="stretch") or first:
            with st.spinner("Reading the table..."):
                try:
                    st.session_state[state] = (current, _generate_brief(table_csv, report_name, note, system),
                                               datetime.now(IST).strftime("%H:%M"))
                    if auto:
                        _shared()[shared_key] = (*st.session_state[state], time.time())
                except ImportError:
                    st.error("The `anthropic` package is not installed (requirements.txt).")
                except Exception as e:  # network / API errors shouldn't break the page
                    st.error(f"AI brief failed: {e}")
        saved = st.session_state.get(state)
        if saved and (auto or saved[0] == current):
            text = saved[1]
            if link and "Stock" in df:
                text = link_names(text, df["Stock"], link)
            st.markdown(text)
            if len(df) > MAX_ROWS:
                st.caption(f"Based on the first {MAX_ROWS} of {len(df)} rows.")
            st.caption(f"Written by {MODEL} at {saved[2] if len(saved) > 2 else '–'} from the table as it was then"
                       f"{' (it has changed since; Predict for a new one)' if saved[0] != current else ''}; "
                       "check before trading.")
