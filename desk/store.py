"""The selling desk's paper positions, kept between visits.

One JSON file on the trading app's data branch (dhan_data.SHARED_REPO / SHARED_BRANCH, the auto-trader-data branch),
read and written with the GitHub contents API like the Quick trade paper trades (option_paper.py). Without the
GITHUB_TOKEN secret they are kept in data/desk_positions.json on this PC."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import requests

import dhan_data as dd

LOCAL = Path(__file__).parent.parent / "data" / "desk_positions.json"
FILE = "options-desk/positions.json"


def _url() -> str:
    return f"https://api.github.com/repos/{dd.SHARED_REPO}/contents/{FILE}"


def _remote() -> bool:
    return bool(dd.secret("GITHUB_TOKEN"))


def where() -> str:
    return f"GitHub {dd.SHARED_REPO} ({dd.SHARED_BRANCH} branch, {FILE})" if _remote() else f"this PC ({LOCAL})"


def load() -> tuple[list[dict], str | None]:
    """(positions, the file's version for save) — newest first."""
    if not _remote():
        if not LOCAL.exists():
            return [], None
        return json.loads(LOCAL.read_text(encoding="utf-8")), None
    r = requests.get(_url(), params={"ref": dd.SHARED_BRANCH}, headers=dd._github_headers(), timeout=15)
    if r.status_code == 404:
        return [], None
    r.raise_for_status()
    body = r.json()
    return json.loads(base64.b64decode(body.get("content") or "") or b"[]"), body["sha"]


def save(positions: list[dict], version: str | None, message: str) -> str | None:
    """Write all positions; the error text, or None when saved. A clash (saved elsewhere meanwhile) is an error."""
    text = json.dumps(positions, indent=1, ensure_ascii=False)
    if not _remote():
        LOCAL.parent.mkdir(exist_ok=True)
        LOCAL.write_text(text, encoding="utf-8")
        return None
    body = {"message": f"Selling desk: {message}", "branch": dd.SHARED_BRANCH,
            "content": base64.b64encode(text.encode("utf-8")).decode()}
    if version:
        body["sha"] = version
    try:
        r = requests.put(_url(), json=body, headers=dd._github_headers(), timeout=20)
    except requests.RequestException as e:
        return f"could not reach GitHub: {e}"
    if r.status_code in (409, 422):
        return "the positions changed elsewhere meanwhile: reload the page and try again"
    if not r.ok:
        return f"GitHub said {r.status_code}: {r.text[:200]}"
    return None
