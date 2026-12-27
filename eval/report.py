"""Puts the measured numbers into README.md.

python -m eval.report          # rewrites the tables
python -m eval.report --check  # only says whether they are up to date
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
README = HERE.parent / "README.md"
Results = dict[str, dict[str, Any]]


def table(head: list[str], rows: list[list[str]]) -> str:
    align = ["---"] + ["---:"] * (len(head) - 1)
    return "\n".join(f"| {' | '.join(row)} |" for row in [head, align, *rows])


def share(part: int, whole: int) -> str:
    return f"{part / whole:.0%}"


def summary(projects: Results) -> str:
    done = [p for p in projects.values() if "error" not in p]
    known, missing = (sum(p[k] for p in done) for k in ("calls_known", "calls_missing"))
    same = sum(p["same_results"] for p in done)
    shares = sorted(p["calls_missing"] / (p["calls_known"] + p["calls_missing"]) for p in done)
    kinds = sum((Counter(p["missing_kinds"]) for p in done), Counter[str]())
    names = {
        "method": "methods",
        "special": "special methods such as `__init__` and `__eq__`",
        "property": "properties",
        "function": "functions",
    }
    what = ", ".join(f"{n:,} to {names[k]}" for k, n in kinds.most_common())
    return table(
        ["", "Measured"],
        [
            ["Projects", f"{len(done)}, with {sum(p['tests'] for p in done):,} tests"],
            ["Calls between functions that really happened", f"{known + missing:,}"],
            [
                "Not in graphify's graph",
                f"**{missing:,} ({share(missing, known + missing)})**, "
                f"from {shares[0]:.0%} to {shares[-1]:.0%} per project",
            ],
            ["What the missing calls go to", what],
            ["Test results the same with and without livemap", f"{same} of {len(done)} projects"],
        ],
    )


def per_project(projects: Results) -> str:
    rows = []
    for name, p in projects.items():
        if "error" in p:
            rows.append([name, p["error"].splitlines()[0], "", "", ""])
            continue
        real = p["calls_known"] + p["calls_missing"]
        rows.append(
            [
                name,
                f"{p['tests']:,}",
                f"{p['ran']:,} of {p['functions']:,}",
                f"{p['functions_per_test']:,}",
                f"{p['calls_missing']:,} of {real:,} ({share(p['calls_missing'], real)})",
            ]
        )
    head = ["Project", "Tests", "Functions that ran", "In a typical test"]
    return table([*head, "Real calls graphify misses"], rows)


def speed(results: Results) -> str:
    rows = [
        [
            name,
            f"{r['plain']:.1f} s",
            f"{r['recorded']:.1f} s",
            f"{r['recorded'] / r['plain'] - 1:.0%}",
        ]
        for name, r in results.items()
    ]
    return table(["Project", "Tests alone", "With livemap", "Slower by"], rows)


def bugs(results: dict[str, list[dict[str, Any]]]) -> str:
    """How often the broken function comes first, next to going by the error alone."""

    def row(name: str, found: list[dict[str, Any]]) -> list[str]:
        cells = [name, str(len(found))]
        for key, most in (("suspect", 1), ("suspect", 3), ("error", 1), ("error", 3)):
            hits = sum(r[key] is not None and r[key] <= most for r in found)
            cells.append(share(hits, len(found)))
        return cells

    noticed = {n: [r for r in rows if "suspect" in r] for n, rows in results.items()}
    everything = [r for rows in noticed.values() for r in rows]
    head = ["Project", "Bugs a test noticed", "livemap: first", "in the top 3"]
    head += ["By the error: first", "in the top 3"]
    rows = [row(n, found) for n, found in noticed.items()]
    total = [f"**{cell}**" for cell in row("All", everything)]
    return table(head, [*rows, total])


def picked(results: dict[str, list[dict[str, Any]]]) -> str:
    found = [r for rows in results.values() for r in rows if "suspect" in r]
    whole = sum(not r["missed"] for r in found)
    shares = sorted(r["picked"] / r["tests"] for r in found)
    middle = shares[len(shares) // 2]
    return (
        f"For {whole} of the {len(found)} bugs, `livemap affected` picked every test that fails. "
        f"In half of the cases that was under {middle:.0%} of the tests."
    )


def find(results: Results) -> str:
    fresh = [r for r in results.values() if "error" not in r and not r["settled_on"]]
    issues = sum(r["issues"] for r in fresh)
    rows = []
    for top, name in (("1", "First"), ("3", "In the top 3"), ("5", "In the top 5")):
        cells = [share(sum(r[how][top] for r in fresh), issues) for how in ("with", "without")]
        rows.append([name, *cells])
    head = [f"{issues} issues, {len(fresh)} projects", "livemap find", "Without what ran"]
    return table(head, rows)


def main() -> None:
    projects = json.loads((HERE / "results/projects.json").read_text())
    broken = json.loads((HERE / "results/bugs.json").read_text(encoding="utf-8"))
    tables = {
        "summary": summary(projects),
        "projects": per_project(projects),
        "speed": speed(json.loads((HERE / "results/speed.json").read_text())),
        "bugs": bugs(broken),
        "picked": picked(broken),
        "find": find(json.loads((HERE / "results/find.json").read_text(encoding="utf-8"))),
    }
    old = text = README.read_text(encoding="utf-8")
    for name, new in tables.items():
        block = f"<!-- table:{name} -->\n{new}\n<!-- /table -->"
        pattern = rf"<!-- table:{name} -->.*?<!-- /table -->"
        text, count = re.subn(pattern, lambda _, b=block: b, text, flags=re.DOTALL)
        assert count == 1, f"README.md has {count} places for the {name} table"
    if "--check" in sys.argv:
        sys.exit("README.md is out of date: python -m eval.report" if text != old else 0)
    README.write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
