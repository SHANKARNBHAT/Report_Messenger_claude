"""The selling desk's saved files: the paper positions and the watchlist, kept between visits.

Each is one JSON file on the trading app's data branch (dhan_data.SHARED_REPO / SHARED_BRANCH, the auto-trader-data
branch), read and written with the GitHub contents API like the Quick trade paper trades (option_paper.py). Without
the GITHUB_TOKEN secret they are kept in data/ on this PC."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import requests

import dhan_data as dd

DATA = Path(__file__).parent.parent / "data"
FILE = "options-desk/positions.json"
WATCHLIST = "options-desk/watchlist.json"


def _remote() -> bool:
    return bool(dd.secret("GITHUB_TOKEN"))


def _local(path: str) -> Path:
    return DATA / ("desk_" + path.split("/")[-1])


def where(path: str = FILE) -> str:
    return f"GitHub {dd.SHARED_REPO} ({dd.SHARED_BRANCH} branch, {path})" if _remote() else f"this PC ({_local(path)})"


def read(path: str, empty):
    """(the file's JSON, its version for write); `empty` when there is none yet."""
    if not _remote():
        local = _local(path)
        return (json.loads(local.read_text(encoding="utf-8")) if local.exists() else empty), None
    r = requests.get(f"https://api.github.com/repos/{dd.SHARED_REPO}/contents/{path}", params={"ref": dd.SHARED_BRANCH},
                     headers=dd._github_headers(), timeout=15)
    if r.status_code == 404:
        return empty, None
    r.raise_for_status()
    body = r.json()
    raw = base64.b64decode(body.get("content") or "")
    return (json.loads(raw) if raw else empty), body["sha"]


def write(path: str, data, version: str | None, message: str) -> str | None:
    """Write the file; the error text, or None when saved. A clash (saved elsewhere meanwhile) is an error."""
    text = json.dumps(data, indent=1, ensure_ascii=False)
    if not _remote():
        DATA.mkdir(exist_ok=True)
        _local(path).write_text(text, encoding="utf-8")
        return None
    body = {"message": f"Selling desk: {message}", "branch": dd.SHARED_BRANCH,
            "content": base64.b64encode(text.encode("utf-8")).decode()}
    if version:
        body["sha"] = version
    try:
        r = requests.put(f"https://api.github.com/repos/{dd.SHARED_REPO}/contents/{path}", json=body,
                         headers=dd._github_headers(), timeout=20)
    except requests.RequestException as e:
        return f"could not reach GitHub: {e}"
    if r.status_code in (409, 422):
        return "it changed elsewhere meanwhile: reload the page and try again"
    if not r.ok:
        return f"GitHub said {r.status_code}: {r.text[:200]}"
    return None


def load() -> tuple[list[dict], str | None]:
    """The paper positions, newest first, and the file's version for save."""
    return read(FILE, [])


def save(positions: list[dict], version: str | None, message: str) -> str | None:
    return write(FILE, positions, version, message)
