"""Finds the code behind a few words, such as "wrap long words".

Two sources are combined. One is what the code says: names, docstrings and bodies. The
other is what ran: when the words match some tests, the functions that run in those tests
and in few others are probably where it happens, whatever they are called.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from livemap import source
from livemap.model import Map

# Chosen on nine projects and then measured on ten others: see eval/find.py.
RAN = 0.3  # how much what ran counts, next to what the code says
TESTS = 60  # matching tests to learn from

_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
_COMMON = """
a an and are as at be but by can cannot do does doesn for from has have how if in into is isn it
its no not of on or should so than that the their then there this to use using was we when where
which while will with without would you your self cls def return none true false import class test
assert
"""
SKIPPED = frozenset(_COMMON.split())


def words(text: str) -> list[str]:
    """Lowercase words, with camelCase and snake_case taken apart and endings removed."""
    found = (w.lower() for w in _WORD.findall(text))
    return [_stem(w) for w in found if len(w) > 1 and w not in SKIPPED]


def _stem(word: str) -> str:
    """So that "wraps", "wrapped" and "wrapping" are all "wrap". Rough, but the same each time."""
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    for ending in ("ing", "ed"):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            word = word[: -len(ending)]
            if word[-1] == word[-2] and word[-1] not in "sl":
                word = word[:-1]
            break
    return word[:-1] if len(word) > 3 and word.endswith("e") else word


class Index:
    """BM25, the usual way to rank texts by words."""

    def __init__(self, texts: Iterable[list[str]]) -> None:
        self.counts = [Counter(t) for t in texts]
        self.sizes = [sum(c.values()) for c in self.counts]
        self.average = sum(self.sizes) / max(1, len(self.sizes)) or 1
        self.having: Counter[str] = Counter()
        for count in self.counts:
            self.having.update(count.keys())

    def scores(self, query: Iterable[str]) -> list[float]:
        total = [0.0] * len(self.counts)
        for word in set(query):
            having = self.having[word]
            if not having:
                continue
            rare = math.log(1 + (len(self.counts) - having + 0.5) / (having + 0.5))
            for i, count in enumerate(self.counts):
                n = count[word]
                if n:
                    room = 0.3 + 0.9 * self.sizes[i] / self.average
                    total[i] += rare * n * 2.2 / (n + room)
        return total


@dataclass
class Found:
    function: int
    score: float
    tests: list[int]  # the matching tests that led to it, best first


class Search:
    """Everything needed to answer several searches of one map."""

    def __init__(self, m: Map, root: Path) -> None:
        self.m = m
        self.functions = list(m.real())
        lines = [(source.read(root / file) or "").splitlines() for file in m.files]
        self._code = Index(self._function(i, lines[m.functions[i].file]) for i in self.functions)
        # Only the names of tests. Adding what they contain found nothing more.
        self._tests = Index(words(t.id) for t in m.tests)
        self._runs = [{m.edges[e].callee for e, _ in t.calls} for t in m.tests]
        self._reach = Counter(f for runs in self._runs for f in runs)

    def _function(self, number: int, lines: list[str]) -> list[str]:
        """A function's words. Its name says the most, so it counts more than once."""
        f = self.m.functions[number]
        home, _, name = f.name.rpartition(".")
        body = "\n".join(lines[f.line - 1 : f.end])
        return [
            *(words(name) * 8),
            *(words(home) * 4),
            *(words(self.m.files[f.file]) * 2),
            *words(body),
        ]

    def __call__(self, text: str, most: int = 10, ran: bool = True) -> list[Found]:
        """The best matches first. `ran=False` goes by the code alone."""
        query = words(text)
        score = dict(zip(self.functions, _to_one(self._code.scores(query)), strict=True))
        led: dict[int, list[int]] = {}
        if ran:
            matching = self._tests.scores(query)
            best = sorted((t for t, x in enumerate(matching) if x), key=lambda t: -matching[t])
            seen = dict.fromkeys(self.functions, 0.0)
            for t in best[:TESTS]:
                for f in self._runs[t]:
                    # What nearly every test runs says little about any of them.
                    seen[f] += matching[t] / math.sqrt(self._reach[f] + 3)
                    led.setdefault(f, []).append(t)
            for f, x in zip(seen, _to_one(seen.values()), strict=True):
                score[f] += RAN * x
        order = sorted((f for f, x in score.items() if x), key=lambda f: (-score[f], f))
        return [Found(f, score[f], led.get(f, [])) for f in order[:most]]


def _to_one(scores: Iterable[float]) -> list[float]:
    scores = list(scores)
    most = max(scores, default=0) or 1
    return [x / most for x in scores]


def test_name(test: str) -> tuple[str, str]:
    """The file and the function of a test: "a.py::T::test_x[1]" is ("a.py", "T.test_x")."""
    file, _, name = test.partition("::")
    return file, name.partition("[")[0].replace("::", ".")


def tests_code(m: Map, root: Path) -> dict[str, str]:
    """The source of each test that can be found."""
    known: dict[str, dict[str, str]] = {}
    found = {}
    for test in m.tests:
        file, name = test_name(test.id)
        if file not in known:
            text = source.read(root / file) if (root / file).is_file() else None
            functions = source.functions_in(text, 0) if text is not None else None
            lines = (text or "").splitlines()
            known[file] = {
                f.name: "\n".join(lines[f.line - 1 : f.end])
                for f in functions or []
                if f.kind != "module"
            }
        if name in known[file]:
            found[test.id] = known[file][name]
    return found
