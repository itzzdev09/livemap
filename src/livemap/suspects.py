"""Ranks the functions most likely to hold the bug behind failing tests."""

from __future__ import annotations

import math
from dataclasses import dataclass

from livemap.model import Map, Test

FAILED = ("failed", "error")
KINDS = 4  # of errors that get suspects of their own


@dataclass
class Suspect:
    function: int
    score: float
    failing: int  # how many of the failing tests run it
    passing: int  # how many passing tests run it too
    blamed: bool  # the error came up through it


def by_error(failing: list[Test]) -> list[list[Test]]:
    """Failing tests by the type of their error, the largest group first.

    Errors of different types often come from different bugs, which would blur each other.
    """
    groups: dict[str, list[Test]] = {}
    for test in failing:
        groups.setdefault(test.failure.type if test.failure else "", []).append(test)
    return sorted(groups.values(), key=len, reverse=True)


def suspects(m: Map, failing: list[Test]) -> list[Suspect]:
    """Functions that failing tests run and passing tests mostly don't, most likely first.

    The score averages two known ones: Ochiai's, and the share of failing tests that run a
    function less the share of passing ones. Being in the traceback adds a little. This was
    settled on bugs put into ten projects, and then measured on others: see eval/bugs.py.
    """
    failing = [t for t in failing if t.calls or t.fixtures]
    failed: dict[int, int] = {}
    passed: dict[int, int] = {}
    blamed: dict[int, int] = {}
    near: dict[int, float] = {}  # to where the errors came from
    names = {t.id for t in failing}
    for test in m.tests:
        into = failed if test.id in names else passed if test.status == "passed" else None
        if into is None:
            continue
        for f in m.reach(test):
            into[f] = into.get(f, 0) + 1
    for test in failing:
        places = [function_at(m, *p) for p in reversed(test.failure.at)] if test.failure else []
        for away, came_by in enumerate(dict.fromkeys(f for f in places if f is not None), 1):
            blamed[came_by] = blamed.get(came_by, 0) + 1
            near[came_by] = near.get(came_by, 0) + 1 / away
    below: dict[int, set[int]] = {}
    for edge in m.edges:
        below.setdefault(edge.caller, set()).add(edge.callee)
    good = sum(t.status == "passed" for t in m.tests) + 1
    found = []
    for f, n in failed.items():
        others = passed.get(f, 0)
        share = n / len(failing)
        score = (share - others / good + share / math.sqrt(share * (n + others))) / 2
        # Between equals: nearer to the error, and not handing over to another of them.
        alike = sum(
            failed.get(g) == n and passed.get(g, 0) == others for g in below.get(f, set()) - {f}
        )
        score += blamed.get(f, 0) / len(failing) / 10
        score += near.get(f, 0) / len(failing) / 1e5 - alike / 1e6
        found.append(Suspect(f, score, n, others, f in blamed))
    found.sort(key=lambda s: (-s.score, s.function))
    return found


def function_at(m: Map, file: int, line: int) -> int | None:
    """The innermost function around a line."""
    around = [
        i for i in m.real() if m.functions[i].file == file
        and m.functions[i].line <= line <= m.functions[i].end
    ]  # fmt: skip
    return min(around, key=lambda i: m.functions[i].end - m.functions[i].line, default=None)
