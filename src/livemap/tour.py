"""Picks a few tests that, followed in order, show most of what the project does."""

from __future__ import annotations

from dataclasses import dataclass

from livemap.model import Map
from livemap.search import words

STOPS = 12
ENOUGH = 14  # new functions that fit in one stop before it gets to be a lot


@dataclass
class Stop:
    test: int
    new: list[int]  # functions no earlier stop ran, in the order they first run
    seen: int  # how many functions the tour has shown by the end of this stop


def tour(m: Map, stops: int = STOPS) -> list[Stop]:
    """Each stop is the test that adds the most without being too much to take in.

    A function is worth more the more tests run it, because those are the ones the rest of
    the project is built on. What a stop asks of the reader is every function it adds.
    """
    if not m.tested:
        return []
    runs = [
        list(dict.fromkeys(m.edges[e].callee for e, _ in t.calls)) if t.status == "passed" else []
        for t in m.tests
    ]
    reach: dict[int, int] = {}
    for functions in runs:
        for f in functions:
            reach[f] = reach.get(f, 0) + 1
    worth = {f: n**0.5 for f, n in reach.items()}
    says = {f: set(words(m.functions[f].name)) for f in reach}
    about = []  # what each test's own name says it is about, and how plain that name is
    for test in m.tests:
        name, _, parameters = test.id.partition("::")[2].partition("[")
        about.append((set(words(name)) - {"test"}, 1 + len(parameters) / 60))
    seen: set[int] = set()
    found: list[Stop] = []
    left = [i for i, functions in enumerate(runs) if functions]
    while left and len(found) < stops:
        best, best_score = -1, 0.0
        for i in left:
            new = [f for f in runs[i] if f not in seen]
            if not new:
                continue
            crowded = 1 + (len(new) / ENOUGH) ** 2
            topic, clutter = about[i]
            told = sum(any(w in says[f] for f in new) for w in topic) / max(1, len(topic))
            # Easier to follow: a test named after what it runs, that runs little besides.
            score = sum(worth[f] for f in new) / crowded / (1 + len(runs[i]) / 400)
            score *= (1 + told) / clutter
            if score > best_score:
                best, best_score = i, score
        if best < 0:
            break
        new = [f for f in runs[best] if f not in seen]
        seen.update(new)
        found.append(Stop(best, new, len(seen)))
        left = [i for i in left if i != best and any(f not in seen for f in runs[i])]
    return found
