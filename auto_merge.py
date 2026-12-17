"""Merge one Auto trader run's saved files into the auto-trader-data branch as another run left it.

The workflow runs two parts at the same time (auto_trader.py --part index / --part stocks), and both save
to the same branch. When a run's push is refused because the other part saved first, the workflow calls

    python auto_merge.py BASE MINE THEIRS

BASE: the files as this run read them, MINE: as this run wrote them, THEIRS: the branch now (a checkout,
written in place). Only what this run changed (MINE against BASE) goes onto THEIRS:
- auto_trades.json: positions by id (added, changed, closed), the other keys one by one; the log gets this
  run's new lines on top; seq, updated, page_run and peak_margin keep the larger value.
- lists (trades/, alerts/): this run's new rows added (a trade once per position id), its removed rows removed.
- other JSON objects (signals/ ...): key by key.
- anything else: this run's file.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ACCOUNT = "auto_trades.json"
LOG_LINES = 300  # auto_trader.py keeps this many log lines
LARGER = ("seq", "updated", "page_run", "peak_margin")


def load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    except ValueError:
        return None


def dump(path: Path, name: str, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # The same layout as auto_trader.Files.save.
    path.write_text(json.dumps(data, indent=None if name.startswith(("signals/", "alerts/")) else 1),
                    encoding="utf-8")


def merge_dict(base: dict, mine: dict, theirs: dict) -> dict:
    out = dict(theirs)
    for key in set(base) | set(mine):
        if key not in mine:
            out.pop(key, None)  # removed by this run
        elif key not in base or mine[key] != base[key]:
            out[key] = mine[key]
    return out


def key_of(row) -> str:
    return json.dumps(row, sort_keys=True)


def merge_list(base: list, mine: list, theirs: list, by_id: bool = False) -> list:
    base_keys = {key_of(r) for r in base}
    mine_keys = {key_of(r) for r in mine}
    removed = base_keys - mine_keys
    out = [r for r in theirs if key_of(r) not in removed]
    have = {key_of(r) for r in out}
    ids = {r.get("id") for r in out if isinstance(r, dict)} if by_id else set()
    for row in mine:
        k = key_of(row)
        if k in base_keys or k in have:
            continue
        if by_id and isinstance(row, dict) and row.get("id") in ids:
            continue  # this position's trade is there already (closed by the other part too)
        out.append(row)
        have.add(k)
    return out


def merge_positions(base: list, mine: list, theirs: list) -> list:
    base_by = {p["id"]: p for p in base}
    mine_by = {p["id"]: p for p in mine}
    out = []
    for p in theirs:
        if p["id"] in base_by and p["id"] not in mine_by:
            continue  # closed by this run
        out.append(mine_by[p["id"]] if p["id"] in mine_by and mine_by[p["id"]] != base_by.get(p["id"]) else p)
    there = {p["id"] for p in theirs}
    out += [p for p in mine if p["id"] not in base_by and p["id"] not in there]  # opened by this run
    return out


def merge_account(base: dict, mine: dict, theirs: dict) -> dict:
    out = merge_dict({k: v for k, v in base.items() if k not in ("positions", "log", *LARGER)},
                     {k: v for k, v in mine.items() if k not in ("positions", "log", *LARGER)},
                     theirs)
    out["positions"] = merge_positions(base.get("positions", []), mine.get("positions", []),
                                       theirs.get("positions", []))
    old = set(base.get("log", []))
    new = [line for line in mine.get("log", []) if line not in old]
    out["log"] = (new + theirs.get("log", []))[:LOG_LINES]
    for key in LARGER:
        values = [d[key] for d in (mine, theirs) if isinstance(d.get(key), (int, float))]
        if values:
            out[key] = max(values)
    return out


def merge(base, mine, theirs, name: str):
    if theirs is None:
        return mine
    if name == ACCOUNT and isinstance(mine, dict) and isinstance(theirs, dict):
        return merge_account(base or {}, mine, theirs)
    if isinstance(mine, list) and isinstance(theirs, list):
        return merge_list(base if isinstance(base, list) else [], mine, theirs, by_id=name.startswith("trades/"))
    if isinstance(mine, dict) and isinstance(theirs, dict):
        return merge_dict(base if isinstance(base, dict) else {}, mine, theirs)
    return mine


def files_of(folder: Path) -> set[str]:
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(folder).parts and p.name != ".git"}


def main(base_dir: str, mine_dir: str, theirs_dir: str) -> None:
    base_dir, mine_dir, theirs_dir = Path(base_dir), Path(mine_dir), Path(theirs_dir)
    base_files, mine_files = files_of(base_dir), files_of(mine_dir)
    for name in sorted(base_files - mine_files):  # deleted by this run
        (theirs_dir / name).unlink(missing_ok=True)
    for name in sorted(mine_files):
        b, m, t = base_dir / name, mine_dir / name, theirs_dir / name
        if b.exists() and b.read_bytes() == m.read_bytes():
            continue  # not changed by this run: the branch's copy stays
        if name.endswith(".json"):
            mine = load(m)
            if mine is not None:
                dump(t, name, merge(load(b), mine, load(t), name))
                print(f"merged {name}")
                continue
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_bytes(m.read_bytes())
        print(f"took {name}")


if __name__ == "__main__":
    main(*sys.argv[1:4])
