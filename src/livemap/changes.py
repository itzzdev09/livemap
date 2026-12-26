"""What a change to the code did: to the functions, the calls, the values and the tests."""

from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

from livemap import source
from livemap.build import Places, test_code
from livemap.model import Edge, Example, Fixture, Function, Map, Test
from livemap.search import test_name
from livemap.source import HASHED_BY

Key = tuple[str, str, int]  # file, name, and which one if the file has several
Call = tuple[Key | int, Key]


def keys(files: list[str], functions: list[Function]) -> list[Key]:
    """A name for each function that stays the same when lines move."""
    seen: Counter[tuple[str, str]] = Counter()
    found = []
    for f in functions:
        place = (files[f.file], f.name)
        found.append((*place, seen[place]))
        seen[place] += 1
    return found


@dataclass
class Altered:
    """One function whose code differs."""

    how: str  # "changed", "added" or "removed"
    before: int | None  # its number in each map
    after: int | None


@dataclass
class Shift:
    """The same call in the same test, which now goes differently."""

    function: int  # in the map after the change
    before: Example
    after: Example
    tests: list[str]
    given: bool  # it is given something else, rather than giving something else back


@dataclass
class Diff:
    functions: list[Altered] = field(default_factory=list)
    started: list[int] = field(default_factory=list)  # edges of `after` that are new
    stopped: list[int] = field(default_factory=list)  # edges of `before` that are gone
    shifts: list[Shift] = field(default_factory=list)
    rerouted: list[str] = field(default_factory=list)  # tests that make different calls
    results: list[tuple[str, str, str]] = field(default_factory=list)  # test, before, after
    new_tests: list[str] = field(default_factory=list)  # they only run on the new version
    untested: list[int] = field(default_factory=list)  # altered, and no test runs it


def diff(before: Map, after: Map) -> Diff:
    """Compares the same tests on two versions of the code."""
    old, new = keys(before.files, before.functions), keys(after.files, after.functions)
    old = _follow_moves(before, after, old, new)
    old_number = {k: i for i, k in enumerate(old)}
    new_number = {k: i for i, k in enumerate(new)}
    d = Diff()
    for k, i in new_number.items():
        j = old_number.get(k)
        if j is None:
            if after.functions[i].kind != "module":
                d.functions.append(Altered("added", None, i))
        elif before.functions[j].hash != after.functions[i].hash:
            d.functions.append(Altered("changed", j, i))
    for k, j in old_number.items():
        if k not in new_number and before.functions[j].kind != "module":
            d.functions.append(Altered("removed", j, None))

    tests_before = {t.id: t for t in before.tests}
    same: list[tuple[Test, Test]] = []
    for test in after.tests:
        earlier = tests_before.get(test.id)
        if earlier is None:
            d.new_tests.append(test.id)
            continue
        if test.status != earlier.status:
            d.results.append((test.id, earlier.status or "?", test.status or "?"))
        if _own_hash(before, test.id) == _own_hash(after, test.id):
            same.append((earlier, test))

    def call(m: Map, names: list[Key], edge: int) -> Call:
        e = m.edges[edge]
        return (names[e.caller] if e.caller >= 0 else e.caller, names[e.callee])

    calls_before = [call(before, old, i) for i in range(len(before.edges))]
    calls_after = [call(after, new, i) for i in range(len(after.edges))]
    used_before = {calls_before[e] for t, _ in same for e, _ in t.calls}
    used_after = {calls_after[e] for _, t in same for e, _ in t.calls}
    d.started = [i for i, c in enumerate(calls_after) if c in used_after - used_before]
    d.stopped = [i for i, c in enumerate(calls_before) if c in used_before - used_after]

    altered = {new[a.after] for a in d.functions if a.after is not None}
    above = _callers(altered, {*calls_before, *calls_after})
    shifts: dict[tuple[int, int, bool], Shift] = {}

    def shifted(edge: int, y: int, x: int, given: bool, test: Test) -> None:
        function = after.edges[edge].callee
        new_shift = Shift(function, before.examples[y], after.examples[x], [], given)
        shifts.setdefault((y, x, given), new_shift).tests.append(test.id)

    for earlier, test in same:
        if [calls_before[e] for e, _ in earlier.calls] != [calls_after[e] for e, _ in test.calls]:
            d.rerouted.append(test.id)
        was = {calls_before[e]: x for e, x in earlier.examples.items()}
        for e, x in test.examples.items():
            y = was.get(calls_after[e])
            if y is None:
                continue
            one, two = before.examples[y], after.examples[x]
            gives = (one.outcome, one.result) != (two.outcome, two.result)
            same_given = _given(one) == _given(two)
            caller, callee = calls_after[e]
            # A result can only depend on the change if the change is in or below it. The
            # rest is noise, such as the time of day.
            if (same_given and gives and callee in above) or (not same_given and caller in altered):
                shifted(e, y, x, not same_given, test)
        # Its own later calls count as the same if they were given the same.
        earlier_calls = {
            (calls_before[e], *_given(before.examples[y])): y for e, y in earlier.again
        }
        for e, x in test.again:
            two = after.examples[x]
            y = earlier_calls.get((calls_after[e], *_given(two)))
            if y is None or calls_after[e][1] not in above:
                continue
            one = before.examples[y]
            if (one.outcome, one.result) != (two.outcome, two.result):
                shifted(e, y, x, False, test)
    d.shifts = sorted(shifts.values(), key=lambda s: (s.given, new[s.function] not in altered))
    ran = after.ran()
    d.untested = [
        a.after
        for a in d.functions
        if a.after is not None and a.after not in ran and after.functions[a.after].kind != "module"
    ]
    return d


def _given(example: Example) -> list[tuple[str, str]]:
    return [(name, value) for name, value in example.given if name != "self"]


def _follow_moves(before: Map, after: Map, old: list[Key], new: list[Key]) -> list[Key]:
    """Gives a function that went to another file, unchanged, the key it has there."""
    gone = set(old) - set(new)
    arrived: dict[tuple[str, str], list[Key]] = {}
    for k, f in zip(new, after.functions, strict=True):
        if k not in set(old) and f.kind != "module":
            arrived.setdefault((f.name, f.hash), []).append(k)
    found = []
    for k, f in zip(old, before.functions, strict=True):
        there = arrived.get((f.name, f.hash)) if k in gone else None
        found.append(there.pop() if there else k)
    return found


def _callers(of: set[Key], calls: set[Call]) -> set[Key]:
    """These functions and everything that calls them, however indirectly."""
    by_callee: dict[Key, list[Key]] = {}
    for caller, callee in calls:
        if not isinstance(caller, int):
            by_callee.setdefault(callee, []).append(caller)
    found, pending = set(of), list(of)
    while pending:
        for caller in by_callee.get(pending.pop(), []):
            if caller not in found:
                found.add(caller)
                pending.append(caller)
    return found


def _own_hash(m: Map, test: str) -> str | None:
    """Without its decorators: one more set of parameters doesn't change the others."""
    file, name = test_name(test)
    known = m.test_code.get(file, {}).get(name)
    return known and known[: source.BODY]


@dataclass
class Affected:
    functions: list[Altered]
    tests: list[str]  # ids in the map
    new: list[str]  # tests the map doesn't have, without their parameters
    names: list[str]  # what the altered functions are called


def affected(m: Map, root: Path) -> Affected:
    """The tests to run again, given how the code has changed since the map was made."""
    if m.hashed_by != HASHED_BY:
        raise ValueError(f"the map was made with Python {m.hashed_by}. Run `livemap run` again.")
    places = Places(root, [root / s for s in m.sources])
    old, new = keys(m.files, m.functions), keys(places.files, places.functions)
    now = {k: places.functions[i].hash for i, k in enumerate(new)}
    known = {k: i for i, k in enumerate(old)}
    altered = [
        Altered("removed" if k not in now else "changed", i, None)
        for k, i in known.items()
        if now.get(k) != m.functions[i].hash
    ]
    numbers = {a.before for a in altered if a.before is not None}
    # Top-level code can matter to anything in its file, and in the files that import it.
    files = {m.functions[i].file for i in numbers if m.functions[i].kind == "module"}
    files |= {i for file in files for i in _importers(m, root, m.files[file])}
    numbers |= {i for i, f in enumerate(m.functions) if f.file in files and f.kind != "module"}
    names = [m.label(a.before) for a in altered if a.before is not None]
    altered += [Altered("added", None, i) for i, k in enumerate(new) if k not in known]
    names += [k[1] for k in new if k not in known]

    found = tests_behind(m, numbers)
    fresh = test_code(root, [t.id for t in m.tests], beside=True)
    brand_new: list[str] = []
    for file, hashes in fresh.items():
        was = m.test_code.get(file, {})
        differing = {n for n, h in hashes.items() if was.get(n) != h}
        differing |= set(was) - set(hashes)
        if not differing:
            continue
        folder = file.removesuffix("conftest.py") if file.endswith("conftest.py") else None
        for test in m.tests:
            where, name = test_name(test.id)
            if folder is not None:
                hit = where.startswith(folder)
            else:  # a helper or fixture can matter to any test in the file
                hit = where == file and (name in differing or bool(_helpers(differing)))
            deleted = name in m.test_code.get(where, {}) and name not in fresh.get(where, {})
            if hit and not deleted:
                found.add(test.id)
        have = {test_name(t.id)[1] for t in m.tests if test_name(t.id)[0] == file}
        brand_new += [
            f"{file}::{n.replace('.', '::')}"
            for n in hashes
            if n not in have and n in differing and n.rpartition(".")[2].startswith("test")
        ]
    order = [t.id for t in m.tests if t.id in found]
    return Affected(altered, order, brand_new, names)


def tests_behind(m: Map, functions: set[int]) -> set[str]:
    """The tests that can notice a change to any of these functions."""
    # A cache answers without running the function it is around, so then its callers tell.
    known = set(functions)
    pending = [f for f in functions if m.functions[f].cached]
    files = set()  # where tests call one themselves
    while pending:
        cached = pending.pop()
        for i, edge in enumerate(m.edges):
            if edge.callee != cached:
                continue
            if edge.caller < 0:
                files |= {test_name(t.id)[0] for t in m.tests if any(e == i for e, _ in t.calls)}
            elif edge.caller not in known:
                known.add(edge.caller)
                if m.functions[edge.caller].cached:
                    pending.append(edge.caller)
    if known & set(m.loose):
        return {t.id for t in m.tests}  # it runs on import, so it can matter to all of them
    return {t.id for t in m.tests if m.reach(t) & known or test_name(t.id)[0] in files}


def _importers(m: Map, root: Path, file: str) -> list[int]:
    path = PurePosixPath(file)
    name = path.parent.name if path.stem == "__init__" else path.stem
    found = []
    for number, other in enumerate(m.files):
        try:
            tree = ast.parse(source.read(root / other) or "") if other != file else None
        except (OSError, SyntaxError, ValueError):
            continue
        for node in ast.walk(tree) if tree else ():
            if isinstance(node, ast.Import):
                names = [part for a in node.names for part in a.name.split(".")]
            elif isinstance(node, ast.ImportFrom):
                names = [*(node.module or "").split("."), *(a.name for a in node.names)]
            else:
                continue
            if name in names:
                found.append(number)
                break
    return found


def merge(old: Map, part: Map) -> Map:
    """A whole map from an earlier one and a run of only some tests, with today's functions."""
    number = {k: i for i, k in enumerate(keys(part.files, part.functions))}
    places = [number.get(k) for k in keys(old.files, old.functions)]
    again = {t.id for t in part.tests}
    edges = [Edge(e.caller, e.callee, e.count, e.via) for e in part.edges]
    known = {(e.caller, e.callee): i for i, e in enumerate(edges)}
    examples = list(part.examples)
    tests = list(part.tests)
    fixtures = list(part.fixtures)
    fixture = {f.name: i for i, f in enumerate(fixtures)}
    loose = {n for n in (places[i] for i in old.loose) if n is not None}
    code = {**old.test_code, **part.test_code}

    def copied(number: int, function: int) -> int:
        x = old.examples[number]
        examples.append(Example(function, x.given, x.outcome, x.result))
        return len(examples) - 1

    for test in old.tests:
        file, name = test_name(test.id)
        was = old.test_code.get(file, {})
        if test.id in again or (name in was and name not in code.get(file, {})):
            continue
        kept = Test(test.id, test.status, [], test.failure)
        for e, count in test.calls:
            edge = old.edges[e]
            caller = edge.caller if edge.caller < 0 else places[edge.caller]
            callee = places[edge.callee]
            if caller is None or callee is None:
                continue
            i = known.setdefault((caller, callee), len(edges))
            if i == len(edges):
                edges.append(Edge(caller, callee, 0, edge.via))
            edges[i].count += count
            kept.calls.append((i, count))
            for n in [test.examples[e]] if e in test.examples else []:
                kept.examples[i] = copied(n, callee)
            kept.again += [(i, copied(n, callee)) for other, n in test.again if other == e]
        for f in test.fixtures:
            i = fixture.setdefault(old.fixtures[f].name, len(fixtures))
            if i == len(fixtures):
                ran = [places[n] for n in old.fixtures[f].functions]
                fixtures.append(Fixture(old.fixtures[f].name, [n for n in ran if n is not None]))
            kept.fixtures.append(i)
        tests.append(kept)
    # Calls that no test made itself, such as those of a fixture that didn't run again.
    made = {e for t in old.tests for e, _ in t.calls}
    for e, edge in enumerate(old.edges):
        caller = edge.caller if edge.caller < 0 else places[edge.caller]
        callee = places[edge.callee]
        if e in made or caller is None or callee is None or (caller, callee) in known:
            continue
        if caller < 0 or old.functions[edge.caller].hash == part.functions[caller].hash:
            known[caller, callee] = len(edges)
            edges.append(Edge(caller, callee, edge.count, edge.via))
    # The same example is often shared by many tests.
    first: dict[tuple[object, ...], int] = {}
    where = [
        first.setdefault((x.function, tuple(x.given), x.outcome, x.result), len(first))
        for x in examples
    ]
    for test in tests:
        test.examples = {e: where[x] for e, x in test.examples.items()}
        test.again = [(e, where[x]) for e, x in test.again]
    unique = dict(zip(where, examples, strict=True))
    return replace(
        part,
        command=old.command,
        edges=edges,
        tests=sorted(tests, key=lambda t: t.id),
        examples=[unique[i] for i in range(len(unique))],
        fixtures=fixtures,
        loose=sorted(loose | set(part.loose)),
        test_code=code,
    )


def _helpers(names: set[str]) -> list[str]:
    return [n for n in names if not n.rpartition(".")[2].startswith("test")]
