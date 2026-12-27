"""Breaks real projects one line at a time, and checks what livemap says about it.

    python -m eval.bugs                # every project below; needs git and uv
    python -m eval.bugs packaging      # only some
    python -m eval.bugs --each 5       # bugs per project (default 20)

For each bug: change one operator, constant or return value inside a function that some
test runs, run all the tests under livemap, put the line back. Two things are measured:

- where the broken function comes in the list of suspects for the most common type of
  error, next to simply blaming the function that the error came from;
- whether the tests that livemap picks for that function include every test that fails.
"""

from __future__ import annotations

import argparse
import ast
import json
import random
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from eval.run import RESULTS, prepare, sh, tests_of
from livemap.changes import tests_behind
from livemap.model import Map
from livemap.suspects import FAILED, by_error, function_at, suspects

# The ranking was settled on bugs in ten other projects of repos.json, not on these. The
# tests of more-itertools and packaging take too long to run this often.
PROJECTS = ["boltons", "jsonpickle", "num2words", "pydash", "w3lib"]
# A first round of bugs, in these same projects, showed that functions with a cache around
# them were missed when picking tests, and that errors of different types blurred each
# other. Both were fixed, and this picks other bugs.
SEED = "second round"
LIVEMAP = [sys.executable, "-m", "livemap", "run", "--no-code"]
SWAPS: dict[type, str] = {
    ast.Eq: "!=", ast.NotEq: "==", ast.Lt: ">=", ast.GtE: "<", ast.Gt: "<=", ast.LtE: ">",
    ast.Is: "is not", ast.IsNot: "is", ast.In: "not in", ast.NotIn: "in",
    ast.Add: "-", ast.Sub: "+", ast.Mult: "+", ast.And: "or", ast.Or: "and",
}  # fmt: skip


def changes(text: str, first: int, last: int) -> list[tuple[int, int, int, str]]:
    """Every (line, start, end, new text) that would change one thing between two lines."""
    found = []

    def between(left: ast.expr, right: ast.expr, new: str) -> None:
        if left.end_lineno == right.lineno and left.end_lineno is not None:
            a, b = left.end_col_offset or 0, right.col_offset
            if not set(lines[left.end_lineno - 1][a:b]) & {ord("("), ord(")")}:
                found.append((left.end_lineno, a, b, f" {new} "))

    lines = [line.encode() for line in text.splitlines(keepends=True)]
    for node in ast.walk(ast.parse(text)):
        line = getattr(node, "lineno", 0)
        if not first < line <= last or getattr(node, "end_lineno", 0) != line:
            continue
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            between(node.left, node.comparators[0], SWAPS[type(node.ops[0])])
        elif isinstance(node, ast.BoolOp):
            between(node.values[0], node.values[1], SWAPS[type(node.op)])
        elif isinstance(node, ast.BinOp) and type(node.op) in SWAPS:
            between(node.left, node.right, SWAPS[type(node.op)])
        elif isinstance(node, ast.Constant) and type(node.value) in (int, bool):
            new = str(not node.value if type(node.value) is bool else node.value + 1)
            found.append((line, node.col_offset, node.end_col_offset or 0, new))
        elif isinstance(node, ast.Return) and node.value is not None:
            found.append((line, node.col_offset, node.end_col_offset or 0, "return None"))
    return found


def record(name: str, root: Path, python: Path) -> Map | None:
    saved = root / "livemap-out/livemap.json"
    saved.unlink(missing_ok=True)
    try:
        sh(*LIVEMAP, "--", *tests_of(name, root, python), cwd=root, limit=120)
    except subprocess.TimeoutExpired:
        return None
    return Map.load(saved) if saved.exists() else None


def rank(order: list[int], wanted: int) -> int | None:
    return order.index(wanted) + 1 if wanted in order else None


def by_traceback(m: Map, failing: list[Any]) -> list[int]:
    """The functions that errors came from, the most common first, then their callers."""
    votes: Counter[int] = Counter()
    for test in failing:
        came = [function_at(m, *p) for p in reversed(test.failure.at)] if test.failure else []
        for depth, f in enumerate(dict.fromkeys(f for f in came if f is not None)):
            votes[f] += 1000 if depth == 0 else 1
    return [f for f, _ in votes.most_common()]


def measure(
    name: str, each: int, seed: str = SEED, keep: Callable[..., None] | None = None
) -> list[dict[str, Any]]:
    root, python = prepare(name)
    sh("git", "checkout", "-q", "--", ".", cwd=root)
    whole = record(name, root, python)
    if whole is None or not any(t.status == "passed" for t in whole.tests):
        raise RuntimeError(f"{name}: no test passes under livemap, so there is nothing to break")
    already = {t.id for t in whole.tests if t.status in FAILED}
    dice = random.Random(name + seed)
    functions = sorted(whole.ran())
    dice.shuffle(functions)
    rows: list[dict[str, Any]] = []
    for f in functions:
        if len(rows) == each:
            break
        target = whole.functions[f]
        path = root / whole.files[target.file]
        original = path.read_bytes()
        options = changes(original.decode(), target.line, target.end)
        # Not what a function nested inside it does.
        options = [o for o in options if function_at(whole, target.file, o[0]) == f]
        # Returning nothing is easy to notice, so most bugs should be something else.
        subtle = [o for o in options if o[3] != "return None"]
        if not subtle and dice.random() < 0.75:
            continue
        if not options:
            continue
        line, start, end, new = dice.choice(subtle or options)
        lines = original.splitlines(keepends=True)
        old = lines[line - 1]
        lines[line - 1] = old[:start] + new.encode() + old[end:]
        try:
            path.write_bytes(b"".join(lines))
            m = record(name, root, python)
        finally:
            path.write_bytes(original)
        row = {
            "function": f"{whole.files[target.file]}:{target.name}",
            "was": old.decode().strip(),
            "now": lines[line - 1].decode().strip(),
        }
        failing = [t for t in m.tests if t.status in FAILED and t.id not in already] if m else []
        if m is None or not failing:
            row["result"] = "no test ran or it never ended" if m is None else "no test failed"
            rows.append(row)
            continue
        # The edit keeps every line where it was, so functions have the same numbers.
        if keep:
            keep(name, m, failing, f)
        # What `livemap why` shows first: the suspects for the most common type of error.
        order = [s.function for s in suspects(m, by_error(failing)[0])]
        picked = tests_behind(whole, {f})
        row |= {
            "failing": len(failing),
            "ran": len(order),
            "suspect": rank(order, f),
            "error": rank(by_traceback(m, failing), f),
            "picked": len(picked),
            "tests": len(whole.tests),
            "missed": sorted({t.id for t in failing} - picked)[:5],
        }
        rows.append(row)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("names", nargs="*")
    parser.add_argument("--each", type=int, default=20)
    args = parser.parse_args()
    names = args.names or PROJECTS
    with ThreadPoolExecutor(5) as pool:
        done = dict(zip(names, pool.map(lambda n: measure(n, args.each), names), strict=True))
    path = RESULTS / "bugs.json"
    known = json.loads(path.read_text(encoding="utf-8")) if path.exists() and args.names else {}
    path.write_text(json.dumps(known | done, indent=1) + "\n", encoding="utf-8")
    for name, rows in done.items():
        caught = [r for r in rows if "suspect" in r]
        line = [f"{name}: {len(rows)} bugs, {len(caught)} noticed by a test"]
        for key in ("suspect", "error"):
            top = [sum((r[key] or 1e9) <= k for r in caught) for k in (1, 3, 5)]
            line.append(f"{key} top 1/3/5: {top}")
        line.append(f"missed: {sum(bool(r['missed']) for r in caught)}")
        print("; ".join(line))


if __name__ == "__main__":
    main()
