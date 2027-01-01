"""Counts the README's tables again from the maps themselves: python3 results/tables.py"""
from __future__ import annotations

import collections
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAPS = {
    "Doom": HERE.parent / "web/data/map.json",
    "Doom, second map": HERE / "doom-second-map.json",
    "Bank": HERE.parent / "web/bank/map.json",
    "Bank, second map": HERE / "bank-second-map.json",
    "Bank with the change": HERE.parent / "web/fixed/map.json",
    "Bank with the change, second map": HERE / "fixed-second-map.json",
}


def outcome(row: dict) -> str:
    if row["outcome"] in ("game", "noticed"):
        return "told" if row.get("said") else "died"
    return row["outcome"]


def count(rows: list[dict]) -> str:
    seen = collections.Counter(map(outcome, rows))
    return ", ".join(f"{name} {seen[name]:,}" for name in ("same", "wrong", "told", "died", "linux", "machine", "picture") if seen[name])


guard = json.loads((HERE / "guard-pages.json").read_text())["pages"]
for which in ("without", "with"):
    print(f"Doom, {which} the guard: {len(guard):,} copies\n  all: " + ", ".join(f"{name} {count:,}" for name, count in collections.Counter(page[which] for page in guard).most_common()))

for name, path in MAPS.items():
    data = json.loads(path.read_text())
    rows = data.get("blocks") or data["rows"]
    print(f"{name}: {len(rows):,} copies\n  all: {count(rows)}")
    if log := [row for row in rows if "database's log" in row.get("held", "")]:
        print(f"  hits on the database's log: {count(log)}")
