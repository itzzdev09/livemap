"""Asks `livemap find` for real issues by their title, and checks it against the fixes.

    python -m eval.find            # every project in issues.json; needs git and uv
    python -m eval.find flask      # only some

Each project is recorded as it was before any of the fixes. An issue counts as found at
the place of the first function in the answer that its fix went on to change. The same
search is also done without what ran, to see how much that part is worth.
"""

from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from eval.run import PYTEST, RESULTS, prepare, sh
from livemap.model import Map
from livemap.search import Search

ISSUES = Path(__file__).parent / "issues.json"
# How much each part of the search counts was settled on these. The others weren't looked at.
SETTLED_ON = [
    "boltons", "click", "humanize", "jsonpickle", "lark", "marshmallow", "pydash", "rich",
    "tenacity",
]  # fmt: skip
TOPS = (1, 3, 5, 10, 20)
OLD = ["pytest<9", "setuptools<81"]  # what these projects could work with back then
LIMIT = 600  # seconds for one project's tests under livemap


def record(name: str, plan: dict[str, Any]) -> tuple[Map, Path]:
    root, python = prepare(name, plan | {"install": [*OLD, *plan.get("install", [])]})
    saved = root / "livemap-out/livemap.json"
    try:
        return Map.load(saved), root
    except (OSError, ValueError):
        pass
    sources = [arg for s in plan["source"] for arg in ("-s", s)]
    folder = next((t for t in ("tests", "test") if (root / t).is_dir()), plan["source"][0])
    command = [python, *PYTEST, "-o", "filterwarnings=", *plan.get("pytest", [folder])]
    livemap = [sys.executable, "-m", "livemap", "run"]
    out = sh(*livemap, *sources, "--", *command, cwd=root, limit=LIMIT)
    if not saved.exists():
        raise ValueError(out.strip()[-300:])
    return Map.load(saved), root


def measure(name: str, plan: dict[str, Any]) -> dict[str, Any]:
    try:
        m, root = record(name, plan)
    except subprocess.TimeoutExpired:
        return {"error": f"left out: tests take over {LIMIT} seconds with livemap"}
    except (RuntimeError, ValueError, OSError) as error:
        return {"error": str(error)}
    search = Search(m, root)
    number = {(m.files[f.file], f.name): i for i, f in enumerate(m.functions)}
    row: dict[str, Any] = {"functions": len(m.functions), "tests": len(m.tests), "issues": 0}
    row |= {"with": dict.fromkeys(map(str, TOPS), 0), "without": dict.fromkeys(map(str, TOPS), 0)}
    for issue in plan["issues"]:
        changed = {number[file, f] for file, f in issue["changed"] if (file, f) in number}
        if not changed:
            continue
        row["issues"] += 1
        for how in ("with", "without"):
            found = search(issue["title"], TOPS[-1], ran=how == "with")
            place = next((i for i, f in enumerate(found) if f.function in changed), TOPS[-1])
            for top in TOPS:
                row[how][str(top)] += place < top
    return row


def main() -> None:
    plans = json.loads(ISSUES.read_text(encoding="utf-8"))
    names = sys.argv[1:] or list(plans)
    path = RESULTS / "find.json"
    known = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    with ThreadPoolExecutor(4) as pool:
        for name, row in zip(names, pool.map(lambda n: measure(n, plans[n]), names), strict=True):
            known[name] = {"settled_on": name in SETTLED_ON, **row}
            print(name, json.dumps(known[name]), flush=True)
    text = json.dumps({n: known[n] for n in plans if n in known}, indent=1)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
