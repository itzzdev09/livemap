"""Answers questions about one test, two tests or one function."""

from __future__ import annotations

from dataclasses import dataclass, field

from livemap.model import Map, Test


@dataclass
class Step:
    """A function in a test's path, placed under whatever called it first."""

    function: int
    number: int  # the order in which it first ran, from 1
    count: int  # how many times the test called it
    via: str | None
    below: list[Step] = field(default_factory=list)


def tree(m: Map, test: Test) -> list[Step]:
    """The test's path, with each function once."""
    steps: dict[int, Step] = {}
    top: list[Step] = []
    for edge, count in test.calls:
        e = m.edges[edge]
        step = steps.get(e.callee)
        if step is not None:
            step.count += count
            continue
        step = steps[e.callee] = Step(e.callee, len(steps) + 1, count, e.via)
        above = steps.get(e.caller) if e.caller != e.callee else None
        (above.below if above else top).append(step)
    return top


@dataclass
class Split:
    """Where two tests stop doing the same thing."""

    shared: int  # how many first-time calls they make in the same order before that
    last: int | None  # the edge of the last call they share
    next_a: int | None  # the edge each takes next, or None if it makes no new calls
    next_b: int | None
    only_a: list[int]  # functions that only one of them runs, in order
    only_b: list[int]


def split(m: Map, a: Test, b: Test) -> Split:
    first = [e for e, _ in a.calls]
    second = [e for e, _ in b.calls]
    shared = 0
    for x, y in zip(first, second, strict=False):
        if x != y:
            break
        shared += 1
    in_a = list(dict.fromkeys(m.edges[e].callee for e in first))
    in_b = list(dict.fromkeys(m.edges[e].callee for e in second))
    return Split(
        shared=shared,
        last=first[shared - 1] if shared else None,
        next_a=first[shared] if shared < len(first) else None,
        next_b=second[shared] if shared < len(second) else None,
        only_a=[f for f in in_a if f not in set(in_b)],
        only_b=[f for f in in_b if f not in set(in_a)],
    )


def closest_passing(m: Map, test: Test) -> Test | None:
    """The passing test whose calls overlap most with this one's."""
    mine = {e for e, _ in test.calls}
    best: Test | None = None
    best_score = 0.0
    folder = test.id.partition("::")[0]
    for other in m.tests:
        if other.status != "passed" or other is test or not other.calls:
            continue
        theirs = {e for e, _ in other.calls}
        score = len(mine & theirs) / len(mine | theirs)
        # Of equally close tests, prefer one from the same file.
        score += 1e-6 * (other.id.partition("::")[0] == folder)
        if score > best_score:
            best, best_score = other, score
    return best if best_score > 1e-5 else None


def find_tests(m: Map, text: str) -> list[Test]:
    """Tests matching `text`: an exact id, else any id containing it."""
    exact = [t for t in m.tests if t.id == text]
    return exact or [t for t in m.tests if text.lower() in t.id.lower()]


def find_functions(m: Map, text: str) -> list[int]:
    """Functions matching `name`, `Class.name`, `file.py:name` or `file.py:line`."""
    file, _, name = text.rpartition(":")
    found: list[int] = []
    for i in m.real():
        f = m.functions[i]
        if file and not ("/" + m.files[f.file]).endswith("/" + file.replace("\\", "/")):
            continue
        if name.isdigit():
            if f.line <= int(name) <= f.end:
                found.append(i)
        elif f.name == name or f.name.endswith("." + name):
            found.append(i)
    if name.isdigit() and found:  # the innermost function around that line
        return [min(found, key=lambda i: m.functions[i].end - m.functions[i].line)]
    return found
