"""Writes the map as one HTML file that needs no network."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from livemap import changes, paths, search, source
from livemap.model import Example, Map
from livemap.suspects import FAILED, KINDS, by_error, suspects
from livemap.tour import tour

WEB = Path(__file__).parent / "web"
SCRIPTS = ("model.js", "questions.js", "web.js", "app.js", "start.js")
MAX_FILE = 400_000  # characters; longer files are usually generated
MAX_EXAMPLES = 1_500_000  # characters; the rest stays in livemap.json
MAX_TESTS = 1_500_000  # characters of the tests' own code
PER_FUNCTION = 12


def render(
    m: Map,
    root: Path | None,
    changed: tuple[Map, changes.Diff, str] | None = None,
    live: bool = False,
) -> str:
    """`root` is where to read the source from, or None to leave out code and values.

    `changed` is an earlier map, how it differs from this one, and what to call it.
    """
    policy = ["default-src 'none'", "style-src 'unsafe-inline'", "script-src 'unsafe-inline'"]
    policy += ["img-src data:"] + ["connect-src 'self'"] * live
    scripts = [*SCRIPTS[:-1], "live.js", SCRIPTS[-1]] if live else SCRIPTS
    parts = {
        "POLICY": "; ".join(policy),
        "STYLE": _read("style.css"),
        "SCRIPT": "".join(_read(name) for name in scripts),
        "DATA": pack(m, root, changed),
    }
    page = _read("index.html")
    for name, text in parts.items():  # the data goes last, so nothing in it is replaced
        page = page.replace(f"__{name}__", text, 1)
    return page


def _read(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def pack(m: Map, root: Path | None, changed: tuple[Map, changes.Diff, str] | None = None) -> str:
    """The page's data as JSON that is safe inside a script tag."""
    code: dict[int, str] = {}
    tests: dict[str, dict[str, str]] = {}
    if root is not None:
        for number, file in enumerate(m.files):
            text = source.read(root / file)
            if text is not None and len(text) <= MAX_FILE:
                code[number] = text
        room = MAX_TESTS
        for test, text in search.tests_code(m, root).items():
            file, name = search.test_name(test)
            if name not in tests.setdefault(file, {}) and (room := room - len(text)) > 0:
                tests[file][name] = text
    guide = tour(m)
    failing = [t for t in m.tests if t.status in FAILED]
    index = {t.id: i for i, t in enumerate(m.tests)}
    texts = _Texts()
    kept = _choose(m, [s.test for s in guide]) if root is not None else {}
    examples = [texts.example(m.examples[x]) for x in kept]
    diff = None
    if changed is not None:
        before, d, since = changed
        diff = _diff(before, m, d, since, examples, texts, show=root is not None)
    data = {
        "project": m.project,
        "command": m.command,
        "tested": m.tested,
        "url": m.url,
        "notes": m.notes,
        "files": m.files,
        "code": code,
        "testCode": tests,
        # Short rows: a big project has tens of thousands of these.
        "functions": [
            [f.file, f.name, f.line, f.end, f.kind, f.doc, int(f.lazy)] for f in m.functions
        ],
        "edges": [[e.caller, e.callee, e.count, e.via] for e in m.edges],
        "examples": examples,
        "texts": texts.all,
        "tests": [
            [
                t.id,
                t.status,
                [
                    n
                    for e, count in t.calls
                    for n in (e, count, kept.get(t.examples.get(e, -1), -1))
                ],
                [t.failure.type, t.failure.message, t.failure.at] if t.failure else None,
            ]
            for t in m.tests
        ],
        # What each test's own calls did, where there's more than the first of each.
        "again": {
            i: [kept[x] for _, x in t.again if x in kept] for i, t in enumerate(m.tests) if t.again
        },
        "tour": [[s.test, s.new, s.seen] for s in guide],
        # For each type of error: its tests, and what they point to.
        "suspects": [
            [
                [index[t.id] for t in group],
                [
                    [s.function, round(s.score, 3), s.failing, s.passing, int(s.blamed)]
                    for s in suspects(m, group)[:8]
                ],
            ]
            for group in by_error(failing)[:KINDS]
        ],
        "diff": diff,
        "search": {"skip": sorted(search.SKIPPED), "ran": search.RAN, "tests": search.TESTS},
    }
    # "<" can't appear in the page's data, so no string in it can close the script tag.
    packed = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    return packed.replace("<", "\\u003c")


class _Texts:
    """Every text once. Values such as None and 'red' come back thousands of times."""

    def __init__(self) -> None:
        self.all: list[str] = []
        self._number: dict[str, int] = {}

    def add(self, text: str) -> int:
        number = self._number.setdefault(text, len(self.all))
        if number == len(self.all):
            self.all.append(text)
        return number

    def example(self, x: Example, function: int | None = None) -> list[Any]:
        given = [self.add(text) for pair in x.given for text in pair]
        function = x.function if function is None else function
        return [function, given, self.add(x.outcome), self.add(x.result)]


def _choose(m: Map, guide: list[int]) -> dict[int, int]:
    """The examples worth their space, and their number in the page.

    First what the failing tests did, the tests closest to those, and the tour. Then some
    of each function, and then test by test for as long as there is room.
    """
    failing = [i for i, t in enumerate(m.tests) if t.status in FAILED][:20]
    first = [*failing]
    for i in failing:
        closest = paths.closest_passing(m, m.tests[i])
        if closest is not None:
            first.append(m.tests.index(closest))
    first += guide
    usual: dict[int, Counter[int]] = {}
    for test in m.tests:
        for x in (*test.examples.values(), *(x for _, x in test.again)):
            usual.setdefault(m.examples[x].function, Counter())[x] += 1

    def wanted() -> Iterable[int]:
        for i in first:
            yield from (*m.tests[i].examples.values(), *m.own(m.tests[i]))
        for uses in usual.values():
            yield from (x for x, _ in uses.most_common(PER_FUNCTION))
        for test in m.tests:
            yield from test.examples.values()

    kept: dict[int, int] = {}
    seen: set[str] = set()
    room = MAX_EXAMPLES
    for x in wanted():
        if x in kept:
            continue
        example = m.examples[x]
        texts = {t for pair in example.given for t in pair} | {example.result}
        room -= sum(len(t) + 3 for t in texts - seen) + 5 * len(texts)
        if room < 0:
            break
        seen |= texts
        kept[x] = len(kept)
    return kept


def _diff(
    before: Map,
    after: Map,
    d: changes.Diff,
    since: str,
    examples: list[list[Any]],
    texts: _Texts,
    show: bool,
) -> dict[str, Any]:
    functions = []
    for a in d.functions:
        m, i = (after, a.after) if a.after is not None else (before, a.before)
        assert i is not None
        number = -1 if a.after is None else a.after
        functions.append([a.how, number, m.label(i), m.place(i)])
    shifts = []
    for s in d.shifts[:60] if show else []:
        examples.append(texts.example(s.before, s.function))
        examples.append(texts.example(s.after, s.function))
        shifts.append([len(examples) - 2, len(examples) - 1, s.tests[:20]])
    gone = [before.edges[e] for e in d.stopped]
    return {
        "since": since,
        "functions": functions,
        "started": d.started,
        "stopped": [[before.label(e.caller), before.label(e.callee)] for e in gone],
        "shifts": shifts,
        "results": d.results,
        "untested": d.untested,
    }
